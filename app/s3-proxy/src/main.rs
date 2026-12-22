//! `flock-s3-proxy [admin] [--host H] [--port P]`, configured by `FLOCK_*` variables: the proxy, or
//! its private admin API (047, D306). `flock-s3-proxy healthcheck [--admin]` checks /healthz.

use std::process::ExitCode;

use anyhow::Result;
use flock_s3_proxy::config::{AdminSettings, Settings};
use flock_s3_proxy::{server, telemetry};

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("healthcheck") => server::healthcheck(&args[1..]),
        Some("admin") => match AdminSettings::load(&args[1..]) {
            Ok(settings) => {
                let level = settings.log_level.clone();
                run(&level, Some(2), server::serve_admin(settings))
            }
            Err(e) => refuse(e),
        },
        _ => match Settings::load(&args) {
            Ok(settings) => {
                let (level, workers) = (settings.log_level.clone(), settings.workers);
                run(&level, workers, server::serve(settings))
            }
            Err(e) => refuse(e),
        },
    }
}

fn refuse(e: anyhow::Error) -> ExitCode {
    eprintln!("flock-s3-proxy: {e:#}");
    ExitCode::from(2)
}

fn run(level: &str, workers: Option<usize>, serve: impl Future<Output = Result<()>>) -> ExitCode {
    // Before any thread starts, so every one sees the raised limit.
    let fd_limit = telemetry::raise_fd_limit();
    let filter = tracing_subscriber::EnvFilter::try_from_env("RUST_LOG").unwrap_or_else(|_| {
        let level = match level {
            "warning" => "warn",
            "critical" => "error",
            other => other,
        };
        tracing_subscriber::EnvFilter::new(format!("flock_s3_proxy={level},warn"))
    });
    // Colours only on a terminal: `docker logs` would show their escape codes.
    let ansi = std::io::IsTerminal::is_terminal(&std::io::stdout());
    tracing_subscriber::fmt().with_env_filter(filter).with_target(false).with_ansi(ansi).init();
    match fd_limit {
        Some((before, after, hard)) if after < 65536 => tracing::warn!(
            "open files are limited to {after} (from {before}; hard limit {hard}): raise the container's nofile \
             ulimit, or busy proxies will refuse connections"
        ),
        Some((before, after, hard)) => tracing::info!("open files: limit {after} (from {before}; hard limit {hard})"),
        None => tracing::warn!("could not read the open-file limit"),
    }
    let mut runtime = tokio::runtime::Builder::new_multi_thread();
    if let Some(workers) = workers {
        runtime.worker_threads(workers.max(1));
    }
    let runtime = runtime.enable_all().thread_name("flock-s3").build().expect("a tokio runtime");
    match runtime.block_on(serve) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            tracing::error!("flock-s3-proxy failed: {e:#}");
            ExitCode::FAILURE
        }
    }
}
