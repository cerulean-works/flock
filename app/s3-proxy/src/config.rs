//! Settings from `FLOCK_*` variables, for the proxy and for `admin`. Unset and empty are the
//! same.

use anyhow::{Context, Result, bail};

use crate::logs::Format;

#[derive(Debug, Clone)]
pub struct Settings {
    pub database_url: String,
    /// The listening connection's database URL, to bypass a pooler (default: `database_url`).
    pub listen_database_url: Option<String>,
    pub web_url: Option<String>,
    pub upstream_endpoint: String,
    pub upstream_region: String,
    pub upstream_access_key_id: String,
    pub upstream_secret_access_key: String,
    pub public_url: Option<String>,
    /// Database connections of the proxy process (all its threads share one pool and cache).
    pub pool_size: usize,
    /// Threads serving requests (default: every core).
    pub workers: Option<usize>,
    pub host: String,
    pub port: u16,
    /// On SIGTERM, how long /healthz fails while the proxy keeps serving, before it stops taking
    /// connections.
    pub drain_seconds: f64,
    /// While this file exists /healthz fails too.
    pub drain_marker: String,
    /// Whether to log a line for each request (errors and slow requests are always logged).
    pub access_log: bool,
    /// Seconds between stats lines (0: none).
    pub stats_seconds: f64,
    /// A request whose answer takes this long to start is logged as slow.
    pub slow_seconds: f64,
    /// Test-only endpoints (`/_flock/notifications`), never in production.
    pub test_hooks: bool,
    pub log_level: String,
    pub log_format: Format,
}

/// What `flock-s3-proxy admin` needs (047, D306): no upstream, and a token of its own.
#[derive(Debug, Clone)]
pub struct AdminSettings {
    pub database_url: String,
    pub token: String,
    pub host: String,
    pub port: u16,
    pub log_level: String,
    pub log_format: Format,
}

pub const ADMIN_PORT: u16 = 8091;
pub const PORT: u16 = 8090;

fn env(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

fn flag(name: &str) -> Result<bool> {
    match env(name).map(|v| v.to_ascii_lowercase()) {
        None => Ok(false),
        Some(v) if ["1", "true", "yes", "on"].contains(&v.as_str()) => Ok(true),
        Some(v) if ["0", "false", "no", "off"].contains(&v.as_str()) => Ok(false),
        Some(v) => bail!("{name} must be true or false, got {v:?}"),
    }
}

fn parsed<T: std::str::FromStr>(name: &str) -> Result<Option<T>>
where
    T::Err: std::error::Error + Send + Sync + 'static,
{
    env(name).map(|v| v.trim().parse::<T>().with_context(|| format!("{name}={v:?}"))).transpose()
}

fn required(name: &str, what: &str) -> Result<String> {
    env(name).with_context(|| format!("{name} must be set: {what}"))
}

fn database_url() -> Result<String> {
    required("FLOCK_S3_DATABASE_URL", "the URL of the S3 proxy's own database")
}

fn log_level() -> String {
    env("FLOCK_LOG_LEVEL").unwrap_or_else(|| "info".into()).to_ascii_lowercase()
}

fn log_format() -> Result<Format> {
    env("FLOCK_LOG_FORMAT").map_or(Ok(Format::Auto), |v| Format::parse(&v))
}

impl AdminSettings {
    /// From the environment, then `--host` and `--port` on top.
    pub fn load(args: &[String]) -> Result<Self> {
        let mut settings = AdminSettings {
            database_url: database_url()?,
            token: required("FLOCK_S3_ADMIN_TOKEN", "callers of the admin API present it")?,
            host: env("FLOCK_S3_HOST").unwrap_or_else(|| "0.0.0.0".into()),
            port: parsed("FLOCK_S3_ADMIN_PORT")?.unwrap_or(ADMIN_PORT),
            log_level: log_level(),
            log_format: log_format()?,
        };
        let mut args = args.iter();
        while let Some(arg) = args.next() {
            let mut value = || args.next().with_context(|| format!("{arg} needs a value"));
            match arg.as_str() {
                "--host" => settings.host = value()?.clone(),
                "--port" => settings.port = value()?.parse().context("--port")?,
                other => bail!("unknown argument {other:?}"),
            }
        }
        Ok(settings)
    }
}

impl Settings {
    /// From the environment, then `--host`, `--port` and `--workers` arguments on top.
    pub fn load(args: &[String]) -> Result<Self> {
        let need = |name: &str| {
            env(name).with_context(|| {
                "FLOCK_S3_UPSTREAM_ENDPOINT, FLOCK_S3_UPSTREAM_ACCESS_KEY_ID and \
                 FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY must all be set"
                    .to_string()
            })
        };
        let mut settings = Settings {
            database_url: database_url()?,
            listen_database_url: env("FLOCK_S3_LISTEN_DATABASE_URL"),
            web_url: env("FLOCK_WEB_URL"),
            upstream_endpoint: need("FLOCK_S3_UPSTREAM_ENDPOINT")?,
            upstream_region: env("FLOCK_S3_UPSTREAM_REGION").unwrap_or_else(|| "us-east-1".into()),
            upstream_access_key_id: need("FLOCK_S3_UPSTREAM_ACCESS_KEY_ID")?,
            upstream_secret_access_key: need("FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY")?,
            public_url: env("FLOCK_S3_PUBLIC_URL"),
            pool_size: parsed("FLOCK_S3_POOL_SIZE")?.unwrap_or(16),
            workers: parsed("FLOCK_S3_WORKERS")?,
            host: env("FLOCK_S3_HOST").unwrap_or_else(|| "0.0.0.0".into()),
            port: parsed("FLOCK_S3_PORT")?.unwrap_or(PORT),
            drain_seconds: parsed("FLOCK_S3_DRAIN_SECONDS")?.unwrap_or(0.0),
            drain_marker: env("FLOCK_DRAIN_MARKER").unwrap_or_else(|| "/tmp/flock-draining".into()),
            access_log: flag("FLOCK_S3_ACCESS_LOG")?,
            stats_seconds: parsed("FLOCK_S3_STATS_SECONDS")?.unwrap_or(30.0),
            slow_seconds: parsed("FLOCK_S3_SLOW_SECONDS")?.unwrap_or(10.0),
            test_hooks: flag("FLOCK_S3_TEST_HOOKS")?,
            log_level: log_level(),
            log_format: log_format()?,
        };
        let mut args = args.iter();
        while let Some(arg) = args.next() {
            let mut value = || args.next().with_context(|| format!("{arg} needs a value"));
            match arg.as_str() {
                "--host" => settings.host = value()?.clone(),
                "--port" => settings.port = value()?.parse().context("--port")?,
                "--workers" => settings.workers = Some(value()?.parse().context("--workers")?),
                "--drain" => settings.drain_seconds = value()?.parse().context("--drain")?,
                other => bail!("unknown argument {other:?}"),
            }
        }
        if settings.pool_size == 0 {
            bail!("FLOCK_S3_POOL_SIZE must be at least 1");
        }
        Ok(settings)
    }

    /// The dashboard's origin, the only one allowed to call the proxy from a browser (D69).
    pub fn web_origin(&self) -> Option<String> {
        let url = reqwest::Url::parse(self.web_url.as_deref()?).ok()?;
        let host = url.host_str()?;
        if url.scheme().is_empty() || host.is_empty() {
            return None;
        }
        // urlsplit's netloc: as written, port included (and any userinfo, which no one sets).
        let raw = self.web_url.as_deref()?;
        let rest = raw.split_once("://")?.1;
        let netloc = rest.split(['/', '?', '#']).next().unwrap_or(rest);
        Some(format!("{}://{netloc}", url.scheme()))
    }
}
