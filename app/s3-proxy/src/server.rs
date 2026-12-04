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
use crate::proxy::{Peer, Proxy};
use crate::telemetry::{self, STATS};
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
        log: telemetry::Policy {
            access_log: settings.access_log,
            slow: Duration::from_secs_f64(settings.slow_seconds.max(0.0)),
        },
        bus: settings.test_hooks.then(|| bus.clone()),
    });
    let stats = (settings.stats_seconds > 0.0).then(|| {
        let (pool, directory, proxy) = (pool.clone(), directory.clone(), proxy.clone());
        let every = Duration::from_secs_f64(settings.stats_seconds);
        tokio::spawn(async move {
            let mut last = telemetry::Snapshot::take();
            let mut tick = tokio::time::interval(every);
            tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
            tick.tick().await;
            loop {
                tick.tick().await;
                let status = pool.status();
                last = telemetry::stats_line(
                    last,
                    telemetry::Gauges {
                        pool_size: status.size,
                        pool_max: status.max_size,
                        pool_available: status.available,
                        pool_waiting: status.waiting,
                        listening: directory.listening.load(Ordering::SeqCst),
                        cached: directory.cached_entries(),
                        invalidations: directory.invalidations.load(Ordering::Relaxed),
                        draining: proxy.draining.load(Ordering::Relaxed),
                    },
                );
            }
        })
    });

    let listener = TcpListener::bind((settings.host.as_str(), settings.port))
        .await
        .with_context(|| format!("binding {}:{}", settings.host, settings.port))?;
    tracing::info!(
        version = crate::VERSION,
        pool = settings.pool_size,
        drain_seconds = settings.drain_seconds,
        access_log = settings.access_log,
        stats_seconds = settings.stats_seconds,
        slow_seconds = settings.slow_seconds,
        fds = telemetry::open_fds(),
        fd_limit = STATS.fd_limit.load(Ordering::Relaxed),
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
    // Accept failures since the last one logged, logged at most once a second.
    let (mut failed, mut failed_logged) = (0u64, std::time::Instant::now() - Duration::from_secs(1));
    loop {
        tokio::select! {
            accepted = listener.accept() => {
                let (stream, peer) = match accepted {
                    Ok(accepted) => accepted,
                    Err(e) => {
                        // Out of file descriptors, say: wait a moment rather than spin.
                        STATS.accept_errors.fetch_add(1, Ordering::Relaxed);
                        failed += 1;
                        if failed_logged.elapsed() >= Duration::from_secs(1) {
                            tracing::warn!(
                                failures = failed,
                                fds = telemetry::open_fds(),
                                fd_limit = STATS.fd_limit.load(Ordering::Relaxed),
                                connections = STATS.connections_open.load(Ordering::Relaxed),
                                "accepting a connection failed: {e}"
                            );
                            (failed, failed_logged) = (0, std::time::Instant::now());
                        }
                        tokio::time::sleep(Duration::from_millis(50)).await;
                        continue;
                    }
                };
                STATS.connections_accepted.fetch_add(1, Ordering::Relaxed);
                STATS.connections_open.fetch_add(1, Ordering::Relaxed);
                let _ = stream.set_nodelay(true);
                let proxy = proxy.clone();
                let service = service_fn(move |mut request: http::Request<hyper::body::Incoming>| {
                    request.extensions_mut().insert(Peer(peer));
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
                        tracing::debug!(%peer, "connection ended: {}", telemetry::causes(&e));
                    }
                    STATS.connections_open.fetch_sub(1, Ordering::Relaxed);
                });
            }
            _ = sigterm.recv(), if drained.is_none() => {
                // Fail /healthz while still serving, so a load balancer polling it stops sending
                // requests; only then stop taking connections (drain.py's protocol).
                proxy.draining.store(true, Ordering::SeqCst);
                tracing::info!(
                    connections = STATS.connections_open.load(Ordering::Relaxed),
                    active = STATS.requests_active.load(Ordering::Relaxed),
                    fds = telemetry::open_fds(),
                    "SIGTERM: draining for {}s before stopping",
                    settings.drain_seconds
                );
                drained = Some(Box::pin(tokio::time::sleep(Duration::from_secs_f64(settings.drain_seconds))));
            }
            _ = async { drained.as_mut().unwrap().await }, if drained.is_some() => break,
            _ = sigint.recv() => {
                tracing::info!("SIGINT: stopping");
                break;
            }
        }
    }
    drop(listener);
    let stopping = std::time::Instant::now();
    tracing::info!(
        connections = STATS.connections_open.load(Ordering::Relaxed),
        active = STATS.requests_active.load(Ordering::Relaxed),
        "stopped taking connections; waiting for open ones"
    );
    graceful.shutdown().await;
    tracing::info!("every connection closed after {:.1}s", stopping.elapsed().as_secs_f64());
    if let Some(stats) = stats {
        stats.abort();
    }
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
