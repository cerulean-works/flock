//! Who is calling and which buckets they reach (D54, D61), and the open model uploads they may
//! write to (D97), from Postgres with a short cache. A port of `app/api/src/s3_proxy/auth.py`;
//! here one cache serves every thread of the process.

use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, Instant};

use base64::Engine;
use deadpool_postgres::Pool;
use hmac::{Hmac, Mac};
use parking_lot::Mutex;
use sha2::Sha256;
use tokio_util::task::TaskTracker;

use crate::error::{Failure, S3Error};
use crate::sigv4::SignedRequest;

/// The channel the database notifies (by triggers, see migration 0011) when keys, memberships,
/// buckets or org policies change.
pub const CHANNEL: &str = "s3_invalidate";
/// And the one it notifies with an upload's ULID when the upload's state changes (migration
/// 0015): committed, aborted or expired.
pub const UPLOADS_CHANNEL: &str = "flock_model_uploads";
/// Access key ids Flock issues start with this (`app/api/src/s3_credentials.py`).
pub const KEY_PREFIX: &str = "FLK";

const TTL: Duration = Duration::from_secs(10);
/// s3_keys.last_used_at is written at most this often per key, and so is
/// model_uploads.last_activity_at per upload (D101).
const LAST_USED_INTERVAL: Duration = Duration::from_secs(60);

#[derive(Debug, Clone)]
pub struct Bucket {
    pub name: String,
    pub upstream_name: String,
    pub created_at: f64,
    /// "datasets" or "models" for the buckets Flock owns.
    pub managed: Option<String>,
}

/// An open model upload (D100): its folder is `{prefix}/u/{ulid}/` of the org's flock-models,
/// under its model's folder (D134), and only `user` writes there.
#[derive(Debug, Clone)]
pub struct Upload {
    pub pk: i64,
    pub user: Option<i64>,
    pub org: i64,
    pub prefix: String,
}

#[derive(Debug)]
pub struct Org {
    pub pk: i64,
    /// Seconds; None: keys may live forever.
    pub max_ttl: Option<i64>,
    /// Live buckets by name.
    pub buckets: HashMap<String, Bucket>,
}

impl Org {
    /// The live bucket called `name`, or the org's flock-datasets by its upstream name (023,
    /// D172): forks and blends name their sources that way in their manifests, so Lance clients
    /// reading them through the proxy ask for it. Another org's upstream name is no bucket of
    /// this one.
    pub fn bucket(&self, name: &str) -> Option<&Bucket> {
        self.buckets.get(name).or_else(|| {
            self.buckets.values().find(|b| b.managed.as_deref() == Some("datasets") && b.upstream_name == name)
        })
    }
}

/// The holder of a verified S3 key, with what it may do in its org.
#[derive(Debug, Clone)]
pub struct Caller {
    pub user: i64,
    pub org: Arc<Org>,
    pub role: String,
    pub read_only: bool,
}

#[derive(Debug)]
struct Key {
    pk: i64,
    user: i64,
    org: i64,
    read_only: bool,
    created_at: f64,
    expires_at: Option<f64>,
}

#[derive(Clone, PartialEq, Eq, Hash)]
enum CacheKey {
    Key(String),
    Org(i64),
    Role(i64, i64),
    Projects(i64),
    Upload(String),
}

#[derive(Clone)]
enum Value {
    Key(Arc<Key>),
    Org(Arc<Org>),
    Role(Arc<str>),
    Projects(Arc<HashSet<i64>>),
    Upload(Arc<Upload>),
}

struct Cache {
    entries: HashMap<CacheKey, (Instant, Value)>,
    generation: u64,
}

/// Keys, roles and orgs' buckets and policies, cached for `TTL`.
///
/// Any notification on `s3_invalidate` drops the whole cache, and so does the bus losing or
/// making its listening connection. While it is down nothing is cached, so a missed
/// notification can't leave stale permissions behind. Keys are never cached as missing, so a
/// new key works at once.
pub struct Directory {
    pool: Pool,
    server_secret: Vec<u8>,
    cache: Mutex<Cache>,
    pub listening: Arc<AtomicBool>,
    last_used: Mutex<HashMap<i64, Instant>>,
    last_active: Mutex<HashMap<i64, Instant>>,
    pub tasks: TaskTracker,
    /// How many times the cache was dropped (for logs and tests).
    pub invalidations: AtomicU64,
}

impl Directory {
    pub async fn start(pool: Pool) -> anyhow::Result<Self> {
        let client = pool.get().await?;
        let secret: Option<String> = client
            .query_opt("SELECT value FROM meta WHERE key = 's3_key_secret'", &[])
            .await?
            .and_then(|row| row.get(0));
        let Some(secret) = secret.filter(|s| !s.is_empty()) else {
            anyhow::bail!("the database has no s3_key_secret: start the API first");
        };
        Ok(Self {
            pool,
            server_secret: secret.into_bytes(),
            cache: Mutex::new(Cache { entries: HashMap::new(), generation: 0 }),
            listening: Arc::new(AtomicBool::new(false)),
            last_used: Mutex::new(HashMap::new()),
            last_active: Mutex::new(HashMap::new()),
            tasks: TaskTracker::new(),
            invalidations: AtomicU64::new(0),
        })
    }

    pub fn invalidate(&self) {
        let mut cache = self.cache.lock();
        cache.generation += 1;
        cache.entries.clear();
        self.invalidations.fetch_add(1, Ordering::Relaxed);
    }

    /// How many keys, orgs, projects and uploads are cached, for the stats line.
    pub fn cached_entries(&self) -> usize {
        self.cache.lock().entries.len()
    }

    /// The upload `ulid` is no longer open: stop letting writes into its folder.
    pub fn forget_upload(&self, ulid: &str) {
        let mut cache = self.cache.lock();
        cache.generation += 1;
        cache.entries.remove(&CacheKey::Upload(ulid.to_owned()));
    }

    async fn cached<F, Fut>(&self, key: CacheKey, load: F) -> Result<Option<Value>, Failure>
    where
        F: FnOnce() -> Fut,
        Fut: std::future::Future<Output = Result<Option<Value>, Failure>>,
    {
        let generation = {
            let cache = self.cache.lock();
            if let Some((expires, value)) = cache.entries.get(&key)
                && *expires > Instant::now()
            {
                return Ok(Some(value.clone()));
            }
            cache.generation
        };
        let now = Instant::now();
        let value = load().await?;
        if let Some(value) = &value {
            // Not if a notification arrived while loading: the value may predate the change.
            let mut cache = self.cache.lock();
            if self.listening.load(Ordering::SeqCst) && cache.generation == generation {
                cache.entries.insert(key, (now + TTL, value.clone()));
            }
        }
        Ok(value)
    }

    /// The secret access key of `access_key_id`: its HMAC-SHA256 under the server secret, as
    /// unpadded URL-safe base64 (43 characters).
    pub fn secret_for(&self, access_key_id: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(&self.server_secret).expect("any key length");
        mac.update(access_key_id.as_bytes());
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }

    /// The caller behind a request's signature; fails if the key doesn't exist, the signature
    /// is wrong, the key has expired or its user left its org.
    pub async fn authenticate(&self, signed: &SignedRequest, now: f64) -> Result<Caller, Failure> {
        let akid = &signed.access_key_id;
        let missing = || S3Error::forbidden("InvalidAccessKeyId", "The AWS Access Key Id you provided does not exist");
        let mut key = None;
        if akid.starts_with(KEY_PREFIX)
            && let Some(Value::Key(k)) = self.cached(CacheKey::Key(akid.clone()), || self.load_key(akid)).await?
        {
            key = Some(k);
        }
        let key = key.ok_or_else(missing)?;
        if !signed.verify(&self.secret_for(akid)) {
            return Err(S3Error::forbidden(
                "SignatureDoesNotMatch",
                "The request signature we calculated does not match the signature you provided",
            )
            .into());
        }
        let org = match self.cached(CacheKey::Org(key.org), || self.load_org(key.org)).await? {
            Some(Value::Org(org)) => org,
            _ => return Err(missing().into()), // deleted since the key was cached
        };
        // Lowering the org's maximum lifetime applies to existing keys too (D56).
        let too_old = org.max_ttl.is_some_and(|ttl| key.created_at + ttl as f64 <= now);
        if key.expires_at.is_some_and(|at| at <= now) || too_old {
            return Err(S3Error::new("ExpiredToken", "The provided token has expired", 400).into());
        }
        let role = match self.cached(CacheKey::Role(key.user, key.org), || self.load_role(key.user, key.org)).await? {
            Some(Value::Role(role)) => role,
            _ => "".into(),
        };
        if role.is_empty() {
            // removed from the org since the key was made
            return Err(S3Error::forbidden("AccessDenied", "Access Denied").into());
        }
        self.touch(key.pk);
        Ok(Caller { user: key.user, org, role: role.to_string(), read_only: key.read_only })
    }

    async fn load_key(&self, akid: &str) -> Result<Option<Value>, Failure> {
        let client = self.pool.get().await?;
        let statement = client
            .prepare_cached(
                "SELECT pk, user_pk, org_pk, read_only, extract(epoch FROM created_at)::float8, \
                 extract(epoch FROM expires_at)::float8 FROM s3_keys WHERE access_key_id = $1",
            )
            .await?;
        let row = client.query_opt(&statement, &[&akid]).await?;
        Ok(row.map(|row| {
            Value::Key(Arc::new(Key {
                pk: row.get(0),
                user: row.get(1),
                org: row.get(2),
                read_only: row.get(3),
                created_at: row.get(4),
                expires_at: row.get(5),
            }))
        }))
    }

    async fn load_org(&self, pk: i64) -> Result<Option<Value>, Failure> {
        let client = self.pool.get().await?;
        let statement = client.prepare_cached("SELECT s3_key_max_ttl::bigint FROM orgs WHERE pk = $1").await?;
        let Some(row) = client.query_opt(&statement, &[&pk]).await? else {
            return Ok(None);
        };
        let max_ttl: Option<i64> = row.get(0);
        let statement = client
            .prepare_cached(
                "SELECT name, upstream_name, extract(epoch FROM created_at)::float8, managed \
                 FROM s3_buckets WHERE org_pk = $1 AND deleted_at IS NULL",
            )
            .await?;
        let buckets = client
            .query(&statement, &[&pk])
            .await?
            .into_iter()
            .map(|row| {
                let bucket =
                    Bucket { name: row.get(0), upstream_name: row.get(1), created_at: row.get(2), managed: row.get(3) };
                (bucket.name.clone(), bucket)
            })
            .collect();
        Ok(Some(Value::Org(Arc::new(Org { pk, max_ttl, buckets }))))
    }

    /// The key's user's role in its org: super admins are admins of every org (D19). `""`
    /// (cached) for someone outside it.
    async fn load_role(&self, user: i64, org: i64) -> Result<Option<Value>, Failure> {
        let client = self.pool.get().await?;
        let statement = client
            .prepare_cached(
                "SELECT u.is_superadmin, m.role FROM users u \
                 LEFT JOIN memberships m ON m.user_pk = u.pk AND m.org_pk = $2 WHERE u.pk = $1",
            )
            .await?;
        let role = match client.query_opt(&statement, &[&user, &org]).await? {
            None => String::new(),
            Some(row) if row.get::<_, bool>(0) => "admin".into(),
            Some(row) => row.get::<_, Option<String>>(1).unwrap_or_default(),
        };
        Ok(Some(Value::Role(role.into())))
    }

    fn touch(&self, key_pk: i64) {
        if !throttle(&self.last_used, key_pk) {
            return;
        }
        let pool = self.pool.clone();
        self.tasks.spawn(async move {
            let result: Result<(), Failure> = async {
                let client = pool.get().await?;
                client.execute("UPDATE s3_keys SET last_used_at = now() WHERE pk = $1", &[&key_pk]).await?;
                Ok(())
            }
            .await;
            if let Err(e) = result {
                tracing::error!("could not update last_used_at of S3 key {key_pk}: {e:?}");
            }
        });
    }

    /// The pks of the org's live projects: writes under `-projects/{pk}/` of its flock-datasets
    /// go only into these (D160). Dropped on `s3_invalidate` when projects are created or
    /// deleted (migration 0022).
    pub async fn live_projects(&self, org_pk: i64) -> Result<Arc<HashSet<i64>>, Failure> {
        let load = || async move {
            let client = self.pool.get().await?;
            let statement =
                client.prepare_cached("SELECT pk FROM projects WHERE org_pk = $1 AND deleted_at IS NULL").await?;
            let rows = client.query(&statement, &[&org_pk]).await?;
            Ok(Some(Value::Projects(Arc::new(rows.iter().map(|r| r.get::<_, i64>(0)).collect()))))
        };
        match self.cached(CacheKey::Projects(org_pk), load).await? {
            Some(Value::Projects(projects)) => Ok(projects),
            _ => Ok(Arc::default()),
        }
    }

    /// The open upload `ulid`, if there is one. Only open ones are cached (and dropped when
    /// their state changes), so a new upload is writable at once.
    pub async fn open_upload(&self, ulid: &str) -> Result<Option<Arc<Upload>>, Failure> {
        let load = || async move {
            let client = self.pool.get().await?;
            let statement = client
                .prepare_cached(
                    "SELECT u.pk, u.user_pk, m.org_pk, m.prefix FROM model_uploads u \
                     JOIN models m ON m.pk = u.model_pk \
                     WHERE u.ulid = $1 AND u.state = 'open' AND m.deleted_at IS NULL",
                )
                .await?;
            let row = client.query_opt(&statement, &[&ulid]).await?;
            Ok(row.map(|row| {
                Value::Upload(Arc::new(Upload {
                    pk: row.get(0),
                    user: row.get(1),
                    org: row.get(2),
                    prefix: row.get(3),
                }))
            }))
        };
        match self.cached(CacheKey::Upload(ulid.to_owned()), load).await? {
            Some(Value::Upload(upload)) => Ok(Some(upload)),
            _ => Ok(None),
        }
    }

    /// Note a write into an open upload (D101), at most once a minute: the sweep expires uploads
    /// without activity.
    pub fn touch_upload(&self, upload_pk: i64) {
        if !throttle(&self.last_active, upload_pk) {
            return;
        }
        let pool = self.pool.clone();
        self.tasks.spawn(async move {
            let result: Result<(), Failure> = async {
                let client = pool.get().await?;
                client
                    .execute(
                        "UPDATE model_uploads SET last_activity_at = now() WHERE pk = $1 AND state = 'open'",
                        &[&upload_pk],
                    )
                    .await?;
                Ok(())
            }
            .await;
            if let Err(e) = result {
                tracing::error!("could not update last_activity_at of model upload {upload_pk}: {e:?}");
            }
        });
    }
}

/// Whether `pk` wasn't noted in the last `LAST_USED_INTERVAL` (and note it now if so).
fn throttle(seen: &Mutex<HashMap<i64, Instant>>, pk: i64) -> bool {
    let now = Instant::now();
    let mut seen = seen.lock();
    if seen.get(&pk).is_some_and(|at| now.duration_since(*at) < LAST_USED_INTERVAL) {
        return false;
    }
    seen.insert(pk, now);
    true
}
