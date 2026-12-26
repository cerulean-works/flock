//! `flock-s3-proxy [admin] [--host H] [--port P]`, configured by `FLOCK_*` variables: the proxy, or
//! its private admin API (047, D306). `flock-s3-proxy healthcheck [--admin]` checks /healthz.

use std::process::ExitCode;

use anyhow::Result;
use flock_s3_proxy::config::{AdminSettings, Settings};
use flock_s3_proxy::{logs, metrics, server, telemetry, traces};

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn main() -> ExitCode {
    // Empty is unset, which the OpenTelemetry crates don't always take it for.
    for (name, _) in std::env::vars_os()
        .filter(|(name, value)| value.is_empty() && name.to_str().is_some_and(|name| name.starts_with("OTEL_")))
    {
        // SAFETY: there is no other thread yet.
        unsafe { std::env::remove_var(name) };
    }
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("healthcheck") => server::healthcheck(&args[1..]),
        Some("admin") => match AdminSettings::load(&args[1..]) {
            Ok(settings) => {
                logs::init(&settings.log_level, settings.log_format);
                run("flock-s3-admin", Some(2), server::serve_admin(settings))
            }
            Err(e) => refuse(e),
        },
        _ => match Settings::load(&args) {
            Ok(settings) => {
                logs::init(&settings.log_level, settings.log_format);
                run("flock-s3", settings.workers, server::serve(settings))
            }
            Err(e) => refuse(e),
        },
    }
}

fn refuse(e: anyhow::Error) -> ExitCode {
    eprintln!("flock-s3-proxy: {e:#}");
    ExitCode::from(2)
}

fn run(service: &'static str, workers: Option<usize>, serve: impl Future<Output = Result<()>>) -> ExitCode {
    // Before any thread starts, so every one sees the raised limit.
    match telemetry::raise_fd_limit() {
        Some((before, fd_limit, hard)) if fd_limit < 65536 => tracing::warn!(
            fd_limit,
            before,
            hard,
            "few files may be open: raise the container's nofile ulimit, or busy proxies will refuse connections"
        ),
        Some((before, fd_limit, hard)) => tracing::info!(fd_limit, before, hard, "the open-file limit"),
        None => tracing::warn!("could not read the open-file limit"),
    }
    let mut runtime = tokio::runtime::Builder::new_multi_thread();
    if let Some(workers) = workers {
        runtime.worker_threads(workers.max(1));
    }
    let runtime = runtime.enable_all().thread_name("flock-s3").build().expect("a tokio runtime");
    let spans = traces::start(service, runtime.handle());
    let measures = metrics::start(service, runtime.handle());
    let served = runtime.block_on(serve);
    // On threads that aren't waited for past the deadline: the exporters try a collector that is
    // down again, whatever timeout they're given.
    let (done, sent) = std::sync::mpsc::channel();
    let also_done = done.clone();
    std::thread::spawn(move || {
        traces::stop(spans);
        let _ = done.send(());
    });
    std::thread::spawn(move || {
        metrics::stop(measures);
        let _ = also_done.send(());
    });
    let deadline = std::time::Instant::now() + traces::FLUSH;
    for _ in 0..2 {
        let _ = sent.recv_timeout(deadline.saturating_duration_since(std::time::Instant::now()));
    }
    match served {
        Ok(()) => {
            tracing::info!("stopped");
            ExitCode::SUCCESS
        }
        Err(e) => {
            tracing::error!(error = format!("{e:#}"), "failed");
            ExitCode::FAILURE
        }
    }
}
