//! `flock-s3-proxy [--host H] [--port P] [--workers N] [--drain SECONDS]`, configured by the
//! same `FLOCK_*` variables as the Python proxy; `flock-s3-proxy healthcheck` checks /healthz.

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn main() -> std::process::ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("healthcheck") {
        return flock_s3_proxy::server::healthcheck();
    }
    // Before any thread starts, so every one sees the raised limit.
    let fd_limit = flock_s3_proxy::telemetry::raise_fd_limit();
    let settings = match flock_s3_proxy::config::Settings::load(&args) {
        Ok(settings) => settings,
        Err(e) => {
            eprintln!("flock-s3-proxy: {e:#}");
            return std::process::ExitCode::from(2);
        }
    };
    let filter = tracing_subscriber::EnvFilter::try_from_env("RUST_LOG").unwrap_or_else(|_| {
        let level = match settings.log_level.as_str() {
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
    if let Some(workers) = settings.workers {
        runtime.worker_threads(workers.max(1));
    }
    let runtime = runtime.enable_all().thread_name("flock-s3").build().expect("a tokio runtime");
    match runtime.block_on(flock_s3_proxy::server::serve(settings)) {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            tracing::error!("flock-s3-proxy failed: {e:#}");
            std::process::ExitCode::FAILURE
        }
    }
}
