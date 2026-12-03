//! Serving: start up as the Python proxy does (database pool, instance row, directory, bus),
//! accept connections, and on SIGTERM drain (fail /healthz while still serving), stop taking
//! connections and let open ones finish.

use std::convert::Infallible;
use std::str::FromStr;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use anyhow::Context;
use deadpool_postgres::{Manager, ManagerConfig, Pool, RecyclingMethod, Runtime};
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper_util::rt::{TokioIo, TokioTimer};
use hyper_util::server::graceful::GracefulShutdown;
use tokio::net::TcpListener;
use tokio::signal::unix::{SignalKind, signal};

use crate::bus::Bus;
use crate::config::Settings;
use crate::directory::Directory;
use crate::instance::Instance;
use crate::proxy::Proxy;
use crate::upstream::Upstream;

fn pool(url: &str, size: usize) -> anyhow::Result<Pool> {
    let config = tokio_postgres::Config::from_str(url).context("FLOCK_DATABASE_URL")?;
    let manager =
        Manager::from_config(config, tokio_postgres::NoTls, ManagerConfig { recycling_method: RecyclingMethod::Fast });
    Ok(Pool::builder(manager).max_size(size).runtime(Runtime::Tokio1).build()?)
}

pub async fn serve(settings: Settings) -> anyhow::Result<()> {
    let pool = pool(&settings.database_url, settings.pool_size)?;
    drop(pool.get().await.context("connecting to the database")?);
    // The proxy says which release it runs, which contract migrations wait for (D147).
    let instance = Arc::new(Instance::new(pool.clone()));
    instance.register().await.context("registering in flock_instances")?;
    let heartbeat = tokio::spawn({
        let instance = instance.clone();
        async move { instance.heartbeat().await }
    });
    let directory = Arc::new(Directory::start(pool.clone()).await?);
    let listen_url = settings.listen_database_url.clone().unwrap_or_else(|| settings.database_url.clone());
    let bus = Bus::new(listen_url, directory.clone(), settings.test_hooks);
    // Serve as soon as the bus listens (or failed to; the directory is uncached until then).
    let listening = bus.start().await;
    let proxy = Arc::new(Proxy {
        directory: directory.clone(),
        upstream: Upstream::new(&settings)?,
        public_url: settings.public_url.clone(),
        web_origin: settings.web_origin(),
        draining: AtomicBool::new(false),
        drain_marker: settings.drain_marker.clone(),
        access_log: settings.access_log,
        bus: settings.test_hooks.then(|| bus.clone()),
    });

    let listener = TcpListener::bind((settings.host.as_str(), settings.port))
        .await
        .with_context(|| format!("binding {}:{}", settings.host, settings.port))?;
    tracing::info!(
        "serving on {}:{} with {} threads (release knows migrations up to {:04})",
        settings.host,
        settings.port,
        settings.workers.map_or_else(|| "all".to_string(), |w| w.to_string()),
        crate::instance::LAST_MIGRATION
    );
    let graceful = GracefulShutdown::new();
    let mut sigterm = signal(SignalKind::terminate())?;
    let mut sigint = signal(SignalKind::interrupt())?;
    let mut drained: Option<std::pin::Pin<Box<tokio::time::Sleep>>> = None;
    loop {
        tokio::select! {
            accepted = listener.accept() => {
                let (stream, _) = match accepted {
                    Ok(accepted) => accepted,
                    Err(e) => {
                        // Out of file descriptors, say: wait a moment rather than spin.
                        tracing::warn!("accept failed: {e}");
                        tokio::time::sleep(Duration::from_millis(50)).await;
                        continue;
                    }
                };
                let _ = stream.set_nodelay(true);
                let proxy = proxy.clone();
                let service = service_fn(move |request| {
                    let proxy = proxy.clone();
                    async move { Ok::<_, Infallible>(proxy.handle(request).await) }
                });
                let connection = http1::Builder::new()
                    .timer(TokioTimer::new())
                    .keep_alive(true)
                    .serve_connection(TokioIo::new(stream), service);
                let connection = graceful.watch(connection);
                tokio::spawn(async move {
                    if let Err(e) = connection.await {
                        tracing::debug!("connection ended: {e}");
                    }
                });
            }
            _ = sigterm.recv(), if drained.is_none() => {
                // Fail /healthz while still serving, so a load balancer polling it stops sending
                // requests; only then stop taking connections (drain.py's protocol).
                proxy.draining.store(true, Ordering::SeqCst);
                tracing::info!("draining for {}s before stopping", settings.drain_seconds);
                drained = Some(Box::pin(tokio::time::sleep(Duration::from_secs_f64(settings.drain_seconds))));
            }
            _ = async { drained.as_mut().unwrap().await }, if drained.is_some() => break,
            _ = sigint.recv() => break,
        }
    }
    drop(listener);
    tracing::info!("stopped taking connections; waiting for open ones");
    graceful.shutdown().await;
    heartbeat.abort();
    listening.abort();
    directory.tasks.close();
    directory.tasks.wait().await;
    instance.close().await;
    Ok(())
}

/// GET http://127.0.0.1:$FLOCK_S3_PORT/healthz, for the container's health check.
pub fn healthcheck() -> std::process::ExitCode {
    use std::io::{Read, Write};
    let port = std::env::var("FLOCK_S3_PORT").ok().filter(|p| !p.is_empty()).unwrap_or_else(|| "8090".into());
    let check = || -> std::io::Result<bool> {
        let mut stream = std::net::TcpStream::connect(("127.0.0.1", port.parse::<u16>().unwrap_or(8090)))?;
        stream.set_read_timeout(Some(Duration::from_secs(2)))?;
        stream.write_all(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")?;
        let mut answer = Vec::new();
        stream.read_to_end(&mut answer)?;
        Ok(answer.starts_with(b"HTTP/1.1 200"))
    };
    match check() {
        Ok(true) => std::process::ExitCode::SUCCESS,
        _ => std::process::ExitCode::FAILURE,
    }
}
