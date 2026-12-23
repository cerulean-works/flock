//! The proxy's database (047, D304): connecting, telling an outage from an answer, and
//! applying the migrations in `migrations/`.

use std::future::Future;
use std::str::FromStr;
use std::time::{Duration, Instant};

use anyhow::Context;
use deadpool_postgres::{Manager, ManagerConfig, Object, Pool, PoolError, RecyclingMethod, Runtime};
use opentelemetry::KeyValue;
use opentelemetry::trace::{SpanBuilder, SpanKind};
use tokio_postgres::NoTls;
use tokio_postgres::error::SqlState;

use crate::traces;

/// Every migration, in order. A release's migrations have to work with the release before it.
pub const MIGRATIONS: [(&str, &str); 1] = [("0001_init", include_str!("../migrations/0001_init.sql"))];

const LOCK: i64 = 0x0066_6C6F_636B_7333; // "flocks3"
const CONNECT_TIMEOUT: Duration = Duration::from_secs(2);
/// Between the proxy's attempts to prepare the database, doubling from the first to the second.
const RETRY: (Duration, Duration) = (Duration::from_millis(100), Duration::from_secs(2));

/// Why the database gave no answer.
#[derive(Debug, Clone)]
pub enum DbError {
    /// It can't be reached, or took too long.
    Unreachable(String),
    /// It answered with an error, whose SQLSTATE is this.
    Failed(String, Option<SqlState>),
}

impl std::fmt::Display for DbError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DbError::Unreachable(m) => write!(f, "database unreachable: {m}"),
            DbError::Failed(m, _) => write!(f, "database: {m}"),
        }
    }
}

impl std::error::Error for DbError {}

impl DbError {
    pub fn code(&self) -> Option<&SqlState> {
        match self {
            DbError::Failed(_, code) => code.as_ref(),
            _ => None,
        }
    }

    /// What a span says of it: its SQLSTATE, if it has one.
    pub fn kind(&self) -> &str {
        match self {
            DbError::Unreachable(_) => "unreachable",
            DbError::Failed(_, code) => code.as_ref().map_or("failed", SqlState::code),
        }
    }
}

impl From<tokio_postgres::Error> for DbError {
    fn from(e: tokio_postgres::Error) -> Self {
        let message = crate::telemetry::causes(&e);
        let Some(code) = e.code() else {
            // Not from the server: the connection failed, or an answer couldn't be read.
            let mut source = std::error::Error::source(&e);
            let mut io = e.is_closed();
            while let Some(cause) = source {
                io |= cause.is::<std::io::Error>();
                source = cause.source();
            }
            return if io { DbError::Unreachable(message) } else { DbError::Failed(message, None) };
        };
        let down = [
            SqlState::ADMIN_SHUTDOWN,
            SqlState::CRASH_SHUTDOWN,
            SqlState::CANNOT_CONNECT_NOW,
            SqlState::TOO_MANY_CONNECTIONS,
        ];
        if code.code().starts_with("08") || down.contains(code) {
            DbError::Unreachable(message)
        } else {
            DbError::Failed(message, Some(code.clone()))
        }
    }
}

impl From<PoolError> for DbError {
    fn from(e: PoolError) -> Self {
        match e {
            PoolError::Backend(e) => e.into(),
            other => DbError::Unreachable(other.to_string()),
        }
    }
}

pub fn pool(url: &str, size: usize) -> anyhow::Result<Pool> {
    let mut config = tokio_postgres::Config::from_str(url).context("FLOCK_S3_DATABASE_URL")?;
    if config.get_connect_timeout().is_none() {
        config.connect_timeout(CONNECT_TIMEOUT);
    }
    let manager = Manager::from_config(config, NoTls, ManagerConfig { recycling_method: RecyclingMethod::Fast });
    Ok(Pool::builder(manager).max_size(size).runtime(Runtime::Tokio1).build()?)
}

/// `work`, unless it takes longer than `limit`.
pub async fn within<T>(limit: Duration, work: impl Future<Output = Result<T, DbError>>) -> Result<T, DbError> {
    let span = traces::child(|| {
        let system = KeyValue::new("db.system.name", "postgresql");
        SpanBuilder::from_name("postgres").with_kind(SpanKind::Client).with_attributes([system])
    });
    let done = tokio::time::timeout(limit, work)
        .await
        .unwrap_or_else(|_| Err(DbError::Unreachable(format!("no answer in {:.1}s", limit.as_secs_f64()))));
    if let Err(e) = &done {
        traces::fail(&span, e.kind());
    }
    done
}

/// A connection of the pool's, which only goes back to it once `done`. Work that failed, or was
/// given up on, may leave it dead or busy.
pub struct Lease(Option<Object>);

impl Lease {
    pub async fn get(pool: &Pool) -> Result<Self, DbError> {
        Ok(Self(Some(pool.get().await?)))
    }

    pub fn done(mut self) {
        self.0.take();
    }
}

impl std::ops::Deref for Lease {
    type Target = Object;
    fn deref(&self) -> &Object {
        self.0.as_ref().expect("a lease that isn't done")
    }
}

impl std::ops::DerefMut for Lease {
    fn deref_mut(&mut self) -> &mut Object {
        self.0.as_mut().expect("a lease that isn't done")
    }
}

impl Drop for Lease {
    fn drop(&mut self) {
        if let Some(object) = self.0.take() {
            drop(Object::take(object));
        }
    }
}

/// Apply the migrations that are missing, all in one transaction.
pub async fn migrate(pool: &Pool) -> Result<(), DbError> {
    within(Duration::from_secs(60), async {
        let mut client = Lease::get(pool).await?;
        if applied(&client).await?.is_some_and(|done| MIGRATIONS.iter().all(|(name, _)| done.contains(&(*name).into())))
        {
            client.done();
            return Ok(());
        }
        let tx = client.transaction().await?;
        tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
        tx.execute("SELECT pg_advisory_xact_lock($1)", &[&LOCK]).await?;
        tx.batch_execute(
            "CREATE TABLE IF NOT EXISTS migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL)",
        )
        .await?;
        let rows = tx.query("SELECT name FROM migrations", &[]).await?;
        let done: Vec<String> = rows.iter().map(|row| row.get(0)).collect();
        let missing = MIGRATIONS.iter().filter(|(name, _)| !done.iter().any(|d| d == name));
        for (name, sql) in missing.clone() {
            tx.batch_execute(sql).await?;
            tx.execute("INSERT INTO migrations VALUES ($1, now())", &[name]).await?;
        }
        tx.commit().await?;
        for (migration, _) in missing {
            tracing::info!(migration, "migration applied");
        }
        client.done();
        Ok(())
    })
    .await
}

/// The migrations applied so far; None before the first.
async fn applied(client: &Object) -> Result<Option<Vec<String>>, DbError> {
    let row = client.query_one("SELECT to_regclass('migrations') IS NOT NULL", &[]).await?;
    if !row.get::<_, bool>(0) {
        return Ok(None);
    }
    let rows = client.query("SELECT name FROM migrations", &[]).await?;
    Ok(Some(rows.iter().map(|row| row.get(0)).collect()))
}

/// Migrate, however long it takes until that works (047, section 5): nothing may exit for want of
/// a database, since Swarm would roll the update back.
pub async fn prepare(pool: &Pool) {
    let mut trouble = Trouble::default();
    let mut delay = RETRY.0;
    let mut attempt = 1;
    while let Err(e) = migrate(pool).await {
        if trouble.is_news(&e.to_string()) {
            tracing::warn!(attempt, error = %e, "the database isn't ready, so requests get 503; still trying");
        }
        tokio::time::sleep(delay).await;
        delay = (delay * 2).min(RETRY.1);
        attempt += 1;
    }
}

/// Decides when to log a failure that keeps coming back: at once, then every 30 seconds, or 5 if
/// it became a different one.
#[derive(Debug, Default)]
pub struct Trouble {
    last: Option<(String, Instant)>,
    open: bool,
}

impl Trouble {
    pub fn is_news(&mut self, what: &str) -> bool {
        self.is_news_at(what, Instant::now())
    }

    fn is_news_at(&mut self, what: &str, now: Instant) -> bool {
        let news = self.last.as_ref().is_none_or(|(last, at)| {
            let quiet = if last == what { 30 } else { 5 };
            now.saturating_duration_since(*at) >= Duration::from_secs(quiet)
        });
        if news {
            self.last = Some((what.to_owned(), now));
            self.open = true;
        }
        news
    }

    /// It works now: whether that ends a failure that was logged, and so is news too.
    pub fn over(&mut self) -> bool {
        std::mem::take(&mut self.open)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_migration_is_embedded_in_order() {
        let mut files: Vec<String> = std::fs::read_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/migrations"))
            .unwrap()
            .map(|f| f.unwrap().file_name().into_string().unwrap().trim_end_matches(".sql").to_owned())
            .collect();
        files.sort();
        assert_eq!(files, MIGRATIONS.map(|(name, _)| name));
    }

    #[test]
    fn trouble_is_logged_now_and_then() {
        let (mut trouble, start) = (Trouble::default(), Instant::now());
        let mut news = |what: &str, seconds: u64| trouble.is_news_at(what, start + Duration::from_secs(seconds));
        assert!(news("refused", 0));
        assert!(!news("refused", 29));
        assert!(news("refused", 30));
        assert!(!news("no such database", 34));
        assert!(news("no such database", 35));
        assert!(trouble.over() && !trouble.over());
        // One that comes and goes is still logged only now and then.
        assert!(!trouble.is_news_at("no such database", start + Duration::from_secs(36)) && !trouble.over());
    }
}
