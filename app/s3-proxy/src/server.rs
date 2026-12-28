//! Serving the proxy, and the admin API: accept connections, and on SIGTERM drain (fail /healthz
//! while still serving), stop taking connections and let open ones finish.

use std::convert::Infallible;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use anyhow::Context;
use deadpool_postgres::Pool;
use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper_util::rt::{TokioIo, TokioTimer};
use hyper_util::server::graceful::GracefulShutdown;
use tokio::net::TcpListener;
use tokio::signal::unix::{SignalKind, signal};

use crate::admin::{self, Admin};
use crate::bus::Bus;
use crate::config::{ADMIN_PORT, AdminSettings, PORT, Settings};
use crate::db;
use crate::directory::{Directory, Limits};
use crate::metrics;
use crate::proxy::{Peer, Proxy};
use crate::telemetry::{self, STATS};
use crate::upstream::Upstream;

/// Between writes of when keys and grants were last used.
const FLUSH: Duration = Duration::from_secs(60);
/// Between looks whether Flock has filled the database, until it has.
const READY: Duration = Duration::from_millis(500);
/// Between removals of what the directory no longer needs, and of keys long gone.
const SWEEP: Duration = Duration::from_secs(30);
const CLEAN: Duration = Duration::from_secs(3600);

pub async fn serve(settings: Settings) -> anyhow::Result<()> {
    let pool = db::pool(&settings.database_url, settings.pool_size)?;
    // Lookups leave some connections to the other tasks.
    let mut limits = Limits::default();
    limits.lookups = limits.lookups.min(settings.pool_size.saturating_sub(1).max(1));
    let directory = Directory::new(pool.clone(), limits);
    let listen_url = settings.listen_database_url.clone().unwrap_or_else(|| settings.database_url.clone());
    let bus = Bus::new(listen_url, directory.clone(), settings.test_hooks);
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
    metrics::observe(pool.clone(), directory.clone());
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
                        listening: directory.is_listening(),
                        cached: directory.cached_entries(),
                        invalidations: directory.counters.invalidations.load(Ordering::Relaxed),
                        lookups: directory.counters.lookups.load(Ordering::Relaxed),
                        stale: directory.counters.stale.load(Ordering::Relaxed),
                        refused_lookups: directory.counters.refused.load(Ordering::Relaxed),
                        ready: directory.ready(),
                        draining: proxy.draining.load(Ordering::Relaxed),
                    },
                );
            }
        })
    });

    // Before the database is there: a task that exits before it's healthy rolls the update back
    // (047, section 5), so this one answers 503 for as long as that takes.
    let listener = bind(&settings.host, settings.port).await?;
    let database = tokio::spawn(use_database(pool, directory.clone(), bus));
    tracing::info!(
        version = crate::VERSION,
        pool = settings.pool_size,
        drain_seconds = settings.drain_seconds,
        access_log = settings.access_log,
        stats_seconds = settings.stats_seconds,
        slow_seconds = settings.slow_seconds,
        fds = telemetry::open_fds(),
        fd_limit = STATS.fd_limit.load(Ordering::Relaxed),
        host = settings.host,
        port = settings.port,
        threads = tokio::runtime::Handle::current().metrics().num_workers(),
        "listening"
    );
    let handler = {
        let proxy = proxy.clone();
        move |request| {
            let proxy = proxy.clone();
            async move { proxy.handle(request).await }
        }
    };
    let draining = || {
        // Nothing was sent here before it was ready.
        let drain = if directory.ready() { settings.drain_seconds } else { 0.0 };
        proxy.draining.store(true, Ordering::SeqCst);
        // Now, in case it's killed before the last connection closes.
        let directory = directory.clone();
        tokio::spawn(async move { directory.flush().await });
        drain
    };
    accept(listener, handler, draining).await?;
    if let Some(stats) = stats {
        stats.abort();
    }
    database.abort();
    // After a write in progress: it holds what it took until it is done.
    if let Err(e) = directory.flush().await {
        tracing::warn!(error = %e, "could not write when keys were last used");
    }
    Ok(())
}

/// Wait for the database, then listen for its changes and do what the directory needs now and
/// then.
async fn use_database(pool: Pool, directory: Arc<Directory>, bus: Arc<Bus>) {
    db::prepare(&pool).await;
    // Ready only once the bus listens, or failed to.
    let _listening = AbortOnDrop(bus.start().await);
    match directory.check_ready().await {
        Ok(true) => tracing::info!("the database is filled; serving"),
        Ok(false) => tracing::info!("waiting for Flock to fill the database"),
        Err(e) => tracing::warn!(error = %e, "could not read whether the database is filled"),
    }
    upkeep(directory).await;
}

struct AbortOnDrop(tokio::task::JoinHandle<()>);

impl Drop for AbortOnDrop {
    fn drop(&mut self) {
        self.0.abort();
    }
}

async fn upkeep(directory: Arc<Directory>) {
    let mut trouble = db::Trouble::default();
    let mut ready = tokio::time::interval(READY);
    let mut flush = tokio::time::interval(FLUSH);
    let mut sweep = tokio::time::interval(SWEEP);
    for tick in [&mut ready, &mut flush, &mut sweep] {
        tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
        tick.tick().await;
    }
    loop {
        tokio::select! {
            _ = ready.tick(), if !directory.ready() => match directory.check_ready().await {
                Ok(true) => tracing::info!("the database is filled; serving"),
                Ok(false) => {}
                Err(e) => if trouble.is_news(&e.to_string()) {
                    tracing::warn!(error = %e, "could not read whether the database is filled");
                },
            },
            _ = flush.tick() => if let Err(e) = directory.flush().await {
                tracing::warn!(error = %e, "could not write when keys were last used; trying again in a minute");
            },
            _ = sweep.tick() => directory.sweep(unix_now()),
        }
    }
}

/// `flock-s3-proxy admin` (047, D306). Like the proxy, it answers 503 for as long as its database
/// isn't there.
pub async fn serve_admin(settings: AdminSettings) -> anyhow::Result<()> {
    let pool = db::pool(&settings.database_url, 8)?;
    let admin = Arc::new(OnceLock::new());
    let listener = bind(&settings.host, settings.port).await?;
    tracing::info!(version = crate::VERSION, host = settings.host, port = settings.port, "listening");
    let database = tokio::spawn({
        let admin = admin.clone();
        async move {
            db::prepare(&pool).await;
            let _ = admin.set(Arc::new(Admin::new(pool.clone(), &settings.token)));
            tracing::info!("the database is ready");
            let mut tick = tokio::time::interval(CLEAN);
            loop {
                tick.tick().await;
                match admin::clean(&pool).await {
                    Ok(0) => {}
                    Ok(count) => tracing::info!(count, "deleted keys that expired or were revoked long ago"),
                    Err(e) => tracing::warn!(error = %e, "could not delete old keys"),
                }
            }
        }
    });
    let handler = move |request| {
        let admin: Option<Arc<Admin>> = admin.get().cloned();
        async move {
            match admin {
                Some(admin) => admin.handle(request).await,
                None => admin::waiting(),
            }
        }
    };
    accept(listener, handler, || 0.0).await?;
    database.abort();
    Ok(())
}

async fn bind(host: &str, port: u16) -> anyhow::Result<TcpListener> {
    TcpListener::bind((host, port)).await.with_context(|| format!("binding {host}:{port}"))
}

/// Answer requests with `handler` until SIGTERM, for the seconds more that `draining` then says,
/// and until every connection has closed.
async fn accept<H, F, B>(listener: TcpListener, handler: H, draining: impl Fn() -> f64) -> anyhow::Result<()>
where
    H: Fn(http::Request<hyper::body::Incoming>) -> F + Clone + Send + 'static,
    F: Future<Output = http::Response<B>> + Send + 'static,
    B: http_body::Body<Data = bytes::Bytes> + Send + 'static,
    B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
{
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
                                count = failed,
                                error = %e,
                                fds = telemetry::open_fds(),
                                fd_limit = STATS.fd_limit.load(Ordering::Relaxed),
                                connections = STATS.connections_open.load(Ordering::Relaxed),
                                "accepting connections failed"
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
                let handler = handler.clone();
                let service = service_fn(move |mut request: http::Request<hyper::body::Incoming>| {
                    request.extensions_mut().insert(Peer(peer));
                    let answer = handler(request);
                    async move { Ok::<_, Infallible>(answer.await) }
                });
                let connection = http1::Builder::new()
                    .timer(TokioTimer::new())
                    .keep_alive(true)
                    .serve_connection(TokioIo::new(stream), service);
                let connection = graceful.watch(connection);
                tokio::spawn(async move {
                    if let Err(e) = connection.await {
                        tracing::debug!(%peer, error = telemetry::causes(&e), "connection failed");
                    }
                    STATS.connections_open.fetch_sub(1, Ordering::Relaxed);
                });
            }
            _ = sigterm.recv(), if drained.is_none() => {
                // Fail /healthz while still serving, so a load balancer polling it stops sending
                // requests; only then stop taking connections (D272).
                let drain_seconds = draining();
                tracing::info!(
                    connections = STATS.connections_open.load(Ordering::Relaxed),
                    active = STATS.requests_active.load(Ordering::Relaxed),
                    fds = telemetry::open_fds(),
                    drain_seconds,
                    "SIGTERM: draining before stopping"
                );
                drained = Some(Box::pin(tokio::time::sleep(Duration::from_secs_f64(drain_seconds))));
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
    tracing::info!(duration_ms = telemetry::ms(stopping.elapsed()), "every connection closed");
    Ok(())
}

fn unix_now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64()
}

/// GET http://127.0.0.1:$FLOCK_S3_PORT/healthz (`--admin`: $FLOCK_S3_ADMIN_PORT), for the
/// container's health check.
pub fn healthcheck(args: &[String]) -> std::process::ExitCode {
    use std::io::{Read, Write};
    let (name, default) = match args {
        [] => ("FLOCK_S3_PORT", PORT),
        [admin] if admin == "--admin" => ("FLOCK_S3_ADMIN_PORT", ADMIN_PORT),
        _ => {
            eprintln!("usage: flock-s3-proxy healthcheck [--admin]");
            return std::process::ExitCode::from(2);
        }
    };
    let port = std::env::var(name).ok().and_then(|p| p.trim().parse::<u16>().ok()).unwrap_or(default);
    let check = || -> std::io::Result<bool> {
        let mut stream = std::net::TcpStream::connect(("127.0.0.1", port))?;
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
