//! This process's row in `flock_instances` (D147), which contract migrations wait for. A port
//! of `app/api/src/db/instances.py`, registered as service "s3" with the migrations this
//! release knows (embedded at build time from `app/api/src/db/migrations`).

use std::time::Duration;

use deadpool_postgres::Pool;
use uuid::Uuid;

/// The highest migration number of this release.
pub const LAST_MIGRATION: u32 = {
    match u32::from_str_radix(env!("FLOCK_LAST_MIGRATION"), 10) {
        Ok(n) => n,
        Err(_) => panic!("FLOCK_LAST_MIGRATION is not a number"),
    }
};
/// `Migrations.LOCK + 1`: held while a contract is checked and applied, and shared by an
/// instance registering.
#[allow(clippy::unusual_byte_groupings)] // grouped as in db/migrate.py, to find it there
const INSTANCES_LOCK: i64 = 0x7472_6163_6B65_72 + 1;
/// Seconds without a heartbeat after which an instance counts as gone.
const GONE: f64 = 60.0;
const HEARTBEAT: Duration = Duration::from_secs(15);

pub struct Instance {
    pub id: Uuid,
    pool: Pool,
    knows: String,
}

impl Instance {
    pub fn new(pool: Pool) -> Self {
        Self { id: Uuid::new_v4(), pool, knows: format!("{LAST_MIGRATION:04}") }
    }

    /// Add this process's row (or bring it back), and refuse a database with a contract applied
    /// that this release doesn't know (D148).
    pub async fn register(&self) -> anyhow::Result<()> {
        let mut client = self.pool.get().await?;
        let tx = client.transaction().await?;
        // Waits while a contract is checked and applied, so either that contract sees this row
        // and waits, or this sees the applied contract and refuses.
        tx.execute("SELECT pg_advisory_xact_lock_shared($1)", &[&INSTANCES_LOCK]).await?;
        let has_table: bool = tx.query_one("SELECT to_regclass('schema_migrations') IS NOT NULL", &[]).await?.get(0);
        if has_table {
            let mut newer: Vec<String> = tx
                .query("SELECT version FROM schema_migrations", &[])
                .await?
                .into_iter()
                .map(|row| row.get::<_, String>(0))
                .filter(|v| {
                    v.ends_with(".contract")
                        && v.get(..4).and_then(|n| n.parse::<u32>().ok()).is_some_and(|n| n > LAST_MIGRATION)
                })
                .collect();
            newer.sort();
            if let Some(last) = newer.last() {
                let names: Vec<&str> = newer.iter().map(|v| v.trim_end_matches(".contract")).collect();
                anyhow::bail!(
                    "database has contract migrations this release doesn't know ({}): deploy a release from {} or later",
                    names.join(", "),
                    &last[..4]
                );
            }
        }
        // Contracts this release doesn't know wait again from when it goes (D147).
        tx.execute("DELETE FROM flock_contract_waits WHERE number > $1", &[&(LAST_MIGRATION as i32)]).await?;
        tx.execute(
            "INSERT INTO flock_instances (id, service, knows) VALUES ($1, $2, $3) \
             ON CONFLICT (id) DO UPDATE SET seen_at = now()",
            &[&self.id, &"s3", &self.knows],
        )
        .await?;
        tx.commit().await?;
        Ok(())
    }

    /// Update `seen_at`. A process that missed its heartbeats for `GONE` seconds (one that was
    /// paused) has counted as gone, so it registers again.
    async fn beat(&self) -> anyhow::Result<()> {
        let client = self.pool.get().await?;
        let fresh = client
            .query_opt(
                "UPDATE flock_instances SET seen_at = now() \
                 WHERE id = $1 AND seen_at >= now() - make_interval(secs => $2) RETURNING true",
                &[&self.id, &GONE],
            )
            .await?;
        drop(client);
        if fresh.is_none() {
            self.register().await?;
        }
        Ok(())
    }

    pub async fn heartbeat(&self) {
        loop {
            tokio::time::sleep(HEARTBEAT).await;
            if let Err(e) = self.beat().await {
                tracing::error!("instance heartbeat failed: {e:#}");
            }
        }
    }

    pub async fn close(&self) {
        let result = async {
            let client = self.pool.get().await?;
            client.execute("DELETE FROM flock_instances WHERE id = $1", &[&self.id]).await?;
            anyhow::Ok(())
        }
        .await;
        if let Err(e) = result {
            tracing::error!("could not remove this instance from flock_instances: {e:#}");
        }
    }
}
