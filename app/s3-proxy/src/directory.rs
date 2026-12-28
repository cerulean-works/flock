//! Who is calling and what they may do (047, D307): keys and tenants from the proxy's database,
//! kept in memory. One directory serves every thread of the process.

use std::collections::HashMap;
use std::future::Future;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};

use base64::Engine;
use deadpool_postgres::Pool;
use futures_util::FutureExt;
use futures_util::future::{BoxFuture, Shared};
use hmac::{Hmac, Mac};
use opentelemetry::trace::{FutureExt as _, SpanBuilder};
use parking_lot::Mutex;
use sha2::Sha256;
use tokio::sync::Semaphore;

use crate::db::{self, DbError, Lease};
use crate::error::{Failure, S3Error};
use crate::policy::{Bucket, Grant, Tenant};
use crate::sigv4::SignedRequest;
use crate::telemetry::ms;
use crate::traces;

/// The channel changes arrive on, as `key:<access key id>` or `tenant:<id>`.
pub const CHANNEL: &str = "flock_s3";
/// Every access key id starts with this (`app/api/src/s3_credentials.py`).
pub const KEY_PREFIX: &str = "FLK";

/// How long things last; tests shorten them.
#[derive(Debug, Clone)]
pub struct Limits {
    /// How long an entry is used without checking it, while notifications arrive.
    pub fresh: Duration,
    /// And while they don't.
    pub fresh_deaf: Duration,
    /// How long since it was last confirmed an entry is used while the database is unreachable.
    pub stale: Duration,
    /// A tenant is read again before a refusal, at most this often.
    pub reread: Duration,
    /// How long a refusal that comes sooner waits for a notification on its way.
    pub grace: Duration,
    /// How long one lookup may take, connecting included.
    pub query: Duration,
    /// How long after a failed lookup the next one is tried for entries that can do without.
    pub probe: Duration,
    /// Lookups in flight at once, and how long a request waits to start one.
    pub lookups: usize,
    pub lookup_wait: Duration,
    /// When a proxy starts and Flock last confirmed the data longer ago than `confirmed`, it waits
    /// this long for Flock to do so again, then serves what there is.
    pub confirmed: Duration,
    pub confirm_wait: Duration,
    /// How long after the start an unknown key is looked up again before it's refused: the
    /// release before may still issue keys, which take a moment to arrive (047, section 5).
    pub young: Duration,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            fresh: Duration::from_secs(300),
            fresh_deaf: Duration::from_secs(10),
            stale: Duration::from_secs(900),
            reread: Duration::from_secs(1),
            grace: Duration::from_millis(50),
            query: Duration::from_secs(2),
            probe: Duration::from_secs(1),
            lookups: 12,
            lookup_wait: Duration::from_secs(3),
            confirmed: Duration::from_secs(900),
            confirm_wait: Duration::from_secs(300),
            young: Duration::from_secs(900),
        }
    }
}

#[derive(Debug)]
pub struct Key {
    pub id: String,
    pub tenant: String,
    pub principal: String,
    pub read_only: bool,
    pub created_at: f64,
    pub expires_at: Option<f64>,
}

/// An entry as it was when the database last confirmed it.
pub struct Held<T> {
    pub value: Arc<T>,
    confirmed: Instant,
}

impl<T> Clone for Held<T> {
    fn clone(&self) -> Self {
        Self { value: self.value.clone(), confirmed: self.confirmed }
    }
}

/// The holder of a verified key.
#[derive(Clone)]
pub struct Caller {
    pub key: Arc<Key>,
    pub tenant: Held<Tenant>,
    /// When its request arrived: a refusal is final once the tenant was read after that.
    since: Instant,
    /// The same, as Unix time.
    now: f64,
}

impl Caller {
    /// Whether the key still counts, by the tenant as last read.
    fn check(&self) -> Result<(), S3Error> {
        let (key, tenant) = (&self.key, &self.tenant.value);
        // Lowering the tenant's maximum lifetime applies to existing keys too (D56).
        let too_old = tenant.key_max_ttl.is_some_and(|ttl| key.created_at + ttl as f64 <= self.now);
        if too_old || key.expires_at.is_some_and(|at| at <= self.now) {
            return Err(S3Error::new("ExpiredToken", "The provided token has expired", 400));
        }
        if !tenant.principals.contains(&key.principal) {
            return Err(S3Error::forbidden("AccessDenied", "Access Denied"));
        }
        Ok(())
    }
}

#[derive(Debug, Clone)]
pub enum LookupError {
    Db(DbError),
    /// Too many lookups were in flight.
    Busy,
}

impl LookupError {
    fn kind(&self) -> &str {
        match self {
            LookupError::Db(e) => e.kind(),
            LookupError::Busy => "busy",
        }
    }
}

impl From<LookupError> for Failure {
    fn from(e: LookupError) -> Self {
        match e {
            LookupError::Db(DbError::Unreachable(m)) => Failure::Unavailable(m),
            LookupError::Db(e) => Failure::Internal(e.to_string()),
            LookupError::Busy => Failure::Busy,
        }
    }
}

/// A lookup's answer. None: a change arrived meanwhile, so the answer may be from before it.
type Answer<T> = Option<Result<Option<Held<T>>, LookupError>>;
type Flight<T> = Shared<BoxFuture<'static, Answer<T>>>;

/// One key or tenant: what was last read, and the lookup in flight.
struct Slot<T> {
    held: Option<Held<T>>,
    flight: Option<(u64, Flight<T>)>,
}

struct Table<T> {
    slots: Mutex<HashMap<String, Slot<T>>>,
}

impl<T> Default for Table<T> {
    fn default() -> Self {
        Self { slots: Mutex::new(HashMap::new()) }
    }
}

impl<T> Table<T> {
    /// Something changed: what is held, and the answer in flight, may be from before that.
    fn forget(&self, id: &str) -> bool {
        self.slots.lock().remove(id).is_some()
    }

    /// The lookups in flight may be from before a change nobody heard of: who waits for one, or
    /// comes now, starts another.
    fn restart(&self) {
        self.slots.lock().retain(|_, slot| {
            slot.flight = None;
            slot.held.is_some()
        });
    }

    fn sweep(&self, keep: impl Fn(&Held<T>) -> bool) {
        let mut slots = self.slots.lock();
        slots.retain(|_, slot| slot.flight.is_some() || slot.held.as_ref().is_some_and(&keep));
        if slots.capacity() > 4 * slots.len() + 1024 {
            slots.shrink_to_fit();
        }
    }
}

/// A kind of entry the directory holds.
trait Entry: Sized + Send + Sync + 'static {
    /// The span of a request that waits for one.
    const LOOKUP: &str;
    fn table(directory: &Directory) -> &Table<Self>;
    fn load(pool: &Pool, id: &str, limit: Duration) -> impl Future<Output = Result<Option<Self>, DbError>> + Send;
}

/// Which grants and keys were used, until they're written.
#[derive(Default)]
struct Used {
    keys: HashMap<String, f64>,
    /// By tenant and grant.
    grants: HashMap<(String, String), f64>,
}

/// Keys and tenants, each looked up once however many requests wait for it.
///
/// A notification drops the entry it names. When the listening connection is made again, any
/// entry may have missed one, so all are checked again, but still serve if the database can't
/// be reached. What doesn't exist, or was revoked, is never remembered.
pub struct Directory {
    pool: Pool,
    limits: Limits,
    key_secret: OnceLock<Vec<u8>>,
    ready: AtomicBool,
    started: Instant,
    /// Since when it has waited for Flock to confirm old data.
    unconfirmed: Mutex<Option<Instant>>,
    keys: Table<Key>,
    tenants: Table<Tenant>,
    /// Since when every change has been heard of; None while not listening.
    heard_since: Mutex<Option<Instant>>,
    permits: Semaphore,
    /// Those of `permits` that requests with a wrong signature may take: anyone can send those.
    unsigned: Arc<Semaphore>,
    /// While the database is unreachable: when to try it next.
    outage: Mutex<Option<Instant>>,
    next_flight: AtomicU64,
    used: Mutex<Used>,
    flushing: tokio::sync::Mutex<()>,
    pub counters: Counters,
}

/// For the stats line and tests.
#[derive(Default)]
pub struct Counters {
    /// Entries dropped by notifications.
    pub invalidations: AtomicU64,
    /// Lookups sent to the database.
    pub lookups: AtomicU64,
    /// Requests that used an entry the database couldn't confirm.
    pub stale: AtomicU64,
    /// Requests refused because too many lookups were in flight.
    pub refused: AtomicU64,
}

impl Directory {
    pub fn new(pool: Pool, limits: Limits) -> Arc<Self> {
        Arc::new(Self {
            pool,
            permits: Semaphore::new(limits.lookups),
            unsigned: Arc::new(Semaphore::new((limits.lookups / 4).max(1))),
            limits,
            key_secret: OnceLock::new(),
            ready: AtomicBool::new(false),
            started: Instant::now(),
            unconfirmed: Mutex::new(None),
            keys: Table::default(),
            tenants: Table::default(),
            heard_since: Mutex::new(None),
            outage: Mutex::new(None),
            next_flight: AtomicU64::new(0),
            used: Mutex::default(),
            flushing: tokio::sync::Mutex::default(),
            counters: Counters::default(),
        })
    }

    // ------------------------------------------------------------------ readiness

    /// Whether Flock has filled the database once. It stays true through an outage.
    pub fn ready(&self) -> bool {
        self.ready.load(Ordering::Acquire)
    }

    /// Read whether Flock has filled the database, and the secret of the keys with it. Data that
    /// Flock hasn't confirmed for a while may lack revocations (after a rollback, say), so that
    /// waits for Flock too, but not for ever: S3 has to start without it.
    pub async fn check_ready(&self) -> Result<bool, DbError> {
        if self.ready() {
            return Ok(true);
        }
        let confirmed = self.limits.confirmed.as_secs_f64();
        let found: Option<(String, bool)> = db::within(self.limits.query, async {
            let client = Lease::get(&self.pool).await?;
            let row = client
                .query_opt(
                    "SELECT key_secret, ready_at >= now() - make_interval(secs => $1) FROM settings
                     WHERE ready_at IS NOT NULL AND key_secret IS NOT NULL",
                    &[&confirmed],
                )
                .await?;
            client.done();
            Ok(row.map(|row| (row.get(0), row.get(1))))
        })
        .await?;
        if let Some((secret, recent)) = found {
            if !recent {
                let since = *self.unconfirmed.lock().get_or_insert_with(Instant::now);
                if since.elapsed() < self.limits.confirm_wait {
                    return Ok(false);
                }
                tracing::warn!("Flock hasn't confirmed the data lately: serving it as it is");
            }
            let _ = self.key_secret.set(secret.into_bytes());
            self.ready.store(true, Ordering::Release);
        }
        Ok(self.ready())
    }

    // ------------------------------------------------------------------ changes

    /// The bus hears of every change from now on, but may have missed some before.
    pub fn listening(&self) {
        *self.heard_since.lock() = Some(Instant::now());
        *self.outage.lock() = None;
        self.keys.restart();
        self.tenants.restart();
    }

    pub fn deaf(&self) {
        *self.heard_since.lock() = None;
    }

    pub fn is_listening(&self) -> bool {
        self.heard_since.lock().is_some()
    }

    pub fn changed(&self, payload: &str) {
        let dropped = match payload.split_once(':') {
            Some(("key", id)) => self.keys.forget(id),
            Some(("tenant", id)) => self.tenants.forget(id),
            _ => false,
        };
        self.counters.invalidations.fetch_add(u64::from(dropped), Ordering::Relaxed);
    }

    /// Drop what can't be used any more.
    pub fn sweep(&self, now: f64) {
        let stale = self.limits.stale;
        self.keys.sweep(|k| k.confirmed.elapsed() < stale && k.value.expires_at.is_none_or(|at| at > now));
        self.tenants.sweep(|t| t.confirmed.elapsed() < stale);
    }

    /// How many keys and tenants are held.
    pub fn cached_entries(&self) -> usize {
        self.keys.slots.lock().len() + self.tenants.slots.lock().len()
    }

    // ------------------------------------------------------------------ lookups

    fn fresh<T>(&self, held: &Held<T>) -> bool {
        match *self.heard_since.lock() {
            Some(since) => held.confirmed >= since && held.confirmed.elapsed() < self.limits.fresh,
            None => held.confirmed.elapsed() < self.limits.fresh_deaf,
        }
    }

    /// Whether the database was unreachable a moment ago. Once every `probe` it says no, to one
    /// request, which then tries.
    fn known_outage(&self) -> bool {
        let mut next = self.outage.lock();
        let Some(at) = next.as_mut() else {
            return false;
        };
        let now = Instant::now();
        if now >= *at {
            *at = now + self.limits.probe.max(self.limits.query);
            return false;
        }
        true
    }

    /// The entry `id`, from memory or the database. None: there is none. With `recent`, only as
    /// the database had it within the last `reread`.
    async fn get<T: Entry>(self: &Arc<Self>, id: &str, recent: bool) -> Result<Option<Held<T>>, LookupError> {
        let usable = |held: &Held<T>| !recent && held.confirmed.elapsed() < self.limits.stale;
        // An answer older than a change isn't used, unless changes keep coming.
        for _ in 0..5 {
            let flight = {
                let mut slots = T::table(self).slots.lock();
                let slot = slots.get(id);
                if let Some(held) = slot.and_then(|s| s.held.as_ref()) {
                    let new_enough =
                        if recent { held.confirmed.elapsed() < self.limits.reread } else { self.fresh(held) };
                    if new_enough {
                        return Ok(Some(held.clone()));
                    }
                    // In an outage, one request at a time waits to see if it's over.
                    if usable(held) && self.known_outage() {
                        self.counters.stale.fetch_add(1, Ordering::Relaxed);
                        return Ok(Some(held.clone()));
                    }
                }
                match slot.and_then(|s| s.flight.as_ref()) {
                    Some((_, flight)) => flight.clone(),
                    None => self.start::<T>(&mut slots, id),
                }
            };
            let span = traces::child(|| SpanBuilder::from_name(T::LOOKUP));
            let answer = flight.await;
            if let Some(Err(e)) = &answer {
                traces::fail(&span, e.kind());
            }
            match answer {
                None => continue,
                Some(Err(LookupError::Db(DbError::Unreachable(m)))) => {
                    // As held now: a notification may have dropped it while this waited.
                    let held = T::table(self).slots.lock().get(id).and_then(|s| s.held.clone());
                    return match held.filter(usable) {
                        Some(held) => {
                            self.counters.stale.fetch_add(1, Ordering::Relaxed);
                            Ok(Some(held))
                        }
                        None => Err(LookupError::Db(DbError::Unreachable(m))),
                    };
                }
                Some(answer) => {
                    if matches!(answer, Err(LookupError::Busy)) {
                        self.counters.refused.fetch_add(1, Ordering::Relaxed);
                    }
                    return answer;
                }
            }
        }
        self.counters.refused.fetch_add(1, Ordering::Relaxed);
        Err(LookupError::Busy)
    }

    /// Start looking `id` up, in a task of its own: the request that asked may go away.
    fn start<T: Entry>(self: &Arc<Self>, slots: &mut HashMap<String, Slot<T>>, id: &str) -> Flight<T> {
        let number = self.next_flight.fetch_add(1, Ordering::Relaxed);
        let (directory, name) = (self.clone(), id.to_owned());
        let task = tokio::spawn(async move { directory.look_up::<T>(number, &name).await });
        // panic = "abort": the task can't fail otherwise, but for the runtime stopping.
        let flight: BoxFuture<'static, Answer<T>> = Box::pin(task.map(|answer| answer.unwrap_or(None)));
        let flight = flight.shared();
        slots.entry(id.to_owned()).or_insert(Slot { held: None, flight: None }).flight = Some((number, flight.clone()));
        flight
    }

    async fn look_up<T: Entry>(&self, number: u64, id: &str) -> Answer<T> {
        let answer = self.query::<T>(id).await;
        let mut slots = T::table(self).slots.lock();
        // A notification took the slot away, and maybe another lookup made a new one.
        let slot = slots.get_mut(id).filter(|s| s.flight.as_ref().is_some_and(|(n, _)| *n == number))?;
        slot.flight = None;
        match &answer {
            Ok(Some(held)) => slot.held = Some(held.clone()),
            Ok(None) => drop(slots.remove(id)),
            // Without anything held, the slot has no use.
            Err(_) if slot.held.is_none() => drop(slots.remove(id)),
            Err(_) => {}
        }
        Some(answer)
    }

    async fn query<T: Entry>(&self, id: &str) -> Result<Option<Held<T>>, LookupError> {
        let unreachable =
            || Err(LookupError::Db(DbError::Unreachable("other lookups just found it unreachable".into())));
        let was_out = self.outage.lock().is_some();
        let Ok(Ok(_permit)) = tokio::time::timeout(self.limits.lookup_wait, self.permits.acquire()).await else {
            // Those ahead of it may be waiting for a database that isn't there.
            return if self.outage.lock().is_some() { unreachable() } else { Err(LookupError::Busy) };
        };
        if !was_out && self.outage.lock().is_some() {
            return unreachable();
        }
        self.counters.lookups.fetch_add(1, Ordering::Relaxed);
        let confirmed = Instant::now();
        let loaded = T::load(&self.pool, id, self.limits.query).await;
        tracing::debug!(lookup = T::LOOKUP, id, duration_ms = ms(confirmed.elapsed()), "looked up");
        let mut outage = self.outage.lock();
        match &loaded {
            Err(DbError::Unreachable(m)) => {
                if outage.is_none() {
                    tracing::warn!(error = m, "the database can't be reached; using what is known");
                }
                *outage = Some(Instant::now() + self.limits.probe);
            }
            _ => {
                if outage.take().is_some() {
                    tracing::info!("the database answers again");
                }
            }
        }
        loaded.map(|v| v.map(|value| Held { value: Arc::new(value), confirmed })).map_err(LookupError::Db)
    }

    // ------------------------------------------------------------------ requests

    /// The secret access key of `access_key_id`.
    fn secret_for(&self, access_key_id: &str) -> Option<String> {
        self.key_secret.get().map(|secret| secret_for(secret, access_key_id))
    }

    /// The caller behind a request's signature; fails if the key doesn't exist, the signature is
    /// wrong, the key has expired or its principal isn't active.
    pub async fn authenticate(self: &Arc<Self>, signed: &SignedRequest, now: f64) -> Result<Caller, Failure> {
        let since = Instant::now();
        let id = &signed.access_key_id;
        if !self.ready() {
            return Err(Failure::Unavailable("the database isn't filled yet".into()));
        }
        if !is_key_id(id) {
            return Err(missing().into());
        }
        if !self.secret_for(id).is_some_and(|secret| signed.verify(&secret)) {
            return Err(self.unverified(id).await.into());
        }
        // From here on the key is known to have been issued.
        let mut key = self.get::<Key>(id, false).await?;
        for times in [1, 3] {
            if key.is_some() || self.started.elapsed() >= self.limits.young {
                break;
            }
            tokio::time::sleep(self.limits.grace * times).await;
            key = self.get::<Key>(id, false).await?;
        }
        let key = key.ok_or_else(missing)?.value;
        let tenant = self.get::<Tenant>(&key.tenant, false).await?.ok_or_else(missing)?;
        let mut caller = Caller { key, tenant, since, now };
        let principal = caller.key.principal.clone();
        self.search(&mut caller, |t| t.principals.contains(&principal).then_some(())).await?;
        caller.check()?;
        self.used.lock().keys.insert(caller.key.id.clone(), now);
        Ok(caller)
    }

    /// The refusal of a request whose signature is wrong: it says whether there is such a key, if
    /// that can be found out without holding up others.
    async fn unverified(self: &Arc<Self>, id: &str) -> S3Error {
        if let Ok(permit) = self.unsigned.clone().try_acquire_owned() {
            let (directory, id) = (self.clone(), id.to_owned());
            // A task, as the lookup is: it outlives a client that hangs up, so the permit must too.
            let found = async move {
                let _permit = permit;
                directory.get::<Key>(&id, false).await
            };
            let found = tokio::spawn(found.with_current_context());
            if let Ok(Ok(None)) = found.await {
                return missing();
            }
        }
        S3Error::forbidden(
            "SignatureDoesNotMatch",
            "The request signature we calculated does not match the signature you provided",
        )
    }

    /// What `look` finds in the caller's tenant. Before saying it isn't there, the tenant is read
    /// again if it was read before the request came, at most once every `reread`. Fails if the key
    /// no longer counts by then.
    pub async fn find<R>(
        self: &Arc<Self>,
        caller: &mut Caller,
        look: impl Fn(&Tenant) -> Option<R>,
    ) -> Result<Option<R>, Failure> {
        let before = caller.tenant.value.clone();
        let found = self.search(caller, look).await?;
        if !Arc::ptr_eq(&before, &caller.tenant.value) {
            caller.check()?;
        }
        Ok(found)
    }

    async fn search<R>(
        self: &Arc<Self>,
        caller: &mut Caller,
        look: impl Fn(&Tenant) -> Option<R>,
    ) -> Result<Option<R>, Failure> {
        let mut waited = false;
        loop {
            if let Some(found) = look(&caller.tenant.value) {
                return Ok(Some(found));
            }
            if caller.tenant.confirmed >= caller.since || waited {
                return Ok(None);
            }
            let age = caller.tenant.confirmed.elapsed();
            let mut recent = true;
            if age < self.limits.reread {
                // Just read: a change since then is a notification on its way, or, without
                // those, seen once it may be read again.
                waited = true;
                recent = !self.is_listening();
                let wait = if recent { self.limits.reread - age } else { self.limits.grace.min(self.limits.reread) };
                tokio::time::sleep(wait).await;
            }
            let id = caller.key.tenant.clone();
            caller.tenant = self.get::<Tenant>(&id, recent).await?.ok_or_else(missing)?;
        }
    }

    // ------------------------------------------------------------------ last used

    pub fn used_grants(&self, tenant: &str, grants: Vec<String>, now: f64) {
        if grants.is_empty() {
            return;
        }
        let mut used = self.used.lock();
        for grant in grants {
            used.grants.insert((tenant.to_owned(), grant), now);
        }
    }

    /// Write when keys and grants were last used, in one statement. What fails is kept for the
    /// next time.
    pub async fn flush(&self) -> Result<(), DbError> {
        let _one_at_a_time = self.flushing.lock().await;
        let used = std::mem::take(&mut *self.used.lock());
        if used.keys.is_empty() && used.grants.is_empty() {
            return Ok(());
        }
        let (keys, key_times): (Vec<&String>, Vec<f64>) = used.keys.iter().map(|(id, at)| (id, *at)).unzip();
        let mut grants: [Vec<&String>; 2] = Default::default();
        let mut grant_times = Vec::new();
        for ((tenant, id), at) in &used.grants {
            grants[0].push(tenant);
            grants[1].push(id);
            grant_times.push(*at);
        }
        let written = db::within(Duration::from_secs(10), async {
            let client = Lease::get(&self.pool).await?;
            // Rows are locked in order, and grants before keys as `put_tenant` does, so that none
            // of them deadlock: the count makes `k` wait for `g`.
            client
                .execute(
                    "WITH g AS MATERIALIZED (
                         SELECT g.tenant, g.id, to_timestamp(u.at) AS at
                         FROM unnest($3::text[], $4::text[], $5::float8[]) u (tenant, id, at)
                         JOIN grants g ON (g.tenant, g.id) = (u.tenant, u.id)
                         WHERE g.last_used_at IS NULL OR g.last_used_at < to_timestamp(u.at)
                         ORDER BY g.tenant, g.id FOR NO KEY UPDATE OF g
                     ), k AS MATERIALIZED (
                         SELECT k.access_key_id, to_timestamp(u.at) AS at
                         FROM unnest($1::text[], $2::float8[]) u (id, at) JOIN keys k ON k.access_key_id = u.id
                         WHERE (SELECT count(*) FROM g) >= 0
                             AND (k.last_used_at IS NULL OR k.last_used_at < to_timestamp(u.at))
                         ORDER BY k.access_key_id FOR NO KEY UPDATE OF k
                     ), written AS (
                         UPDATE keys SET last_used_at = k.at FROM k WHERE keys.access_key_id = k.access_key_id
                     )
                     UPDATE grants SET last_used_at = g.at FROM g WHERE (grants.tenant, grants.id) = (g.tenant, g.id)",
                    &[&keys, &key_times, &grants[0], &grants[1], &grant_times],
                )
                .await?;
            client.done();
            Ok(())
        })
        .await;
        if written.is_err() {
            let mut newer = self.used.lock();
            for (id, at) in used.keys {
                newer.keys.entry(id).or_insert(at);
            }
            for (id, at) in used.grants {
                newer.grants.entry(id).or_insert(at);
            }
        }
        written
    }
}

/// The secret access key of `access_key_id`: its HMAC-SHA256 under the key secret, as unpadded
/// URL-safe base64 (43 characters), as `app/api/src/s3_credentials.py` derives it (D55).
pub fn secret_for(key_secret: &[u8], access_key_id: &str) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(key_secret).expect("any key length");
    mac.update(access_key_id.as_bytes());
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
}

fn missing() -> S3Error {
    S3Error::forbidden("InvalidAccessKeyId", "The AWS Access Key Id you provided does not exist")
}

/// Whether `id` could be one of the proxy's keys.
pub fn is_key_id(id: &str) -> bool {
    id.starts_with(KEY_PREFIX) && id.len() <= 128 && id.bytes().all(|b| b.is_ascii_alphanumeric())
}

impl Entry for Key {
    const LOOKUP: &str = "look up key";

    fn table(directory: &Directory) -> &Table<Self> {
        &directory.keys
    }

    async fn load(pool: &Pool, id: &str, limit: Duration) -> Result<Option<Self>, DbError> {
        db::within(limit, async {
            let client = Lease::get(pool).await?;
            let statement = client
                .prepare_cached(
                    "SELECT tenant, principal, read_only, extract(epoch FROM created_at)::float8, \
                     extract(epoch FROM expires_at)::float8 \
                     FROM keys WHERE access_key_id = $1 AND revoked_at IS NULL",
                )
                .await?;
            let row = client.query_opt(&statement, &[&id]).await?;
            client.done();
            Ok(row.map(|row| Key {
                id: id.to_owned(),
                tenant: row.get(0),
                principal: row.get(1),
                read_only: row.get(2),
                created_at: row.get(3),
                expires_at: row.get(4),
            }))
        })
        .await
    }
}

impl Entry for Tenant {
    const LOOKUP: &str = "look up tenant";

    fn table(directory: &Directory) -> &Table<Self> {
        &directory.tenants
    }

    /// In one statement, so all of it is from one moment.
    async fn load(pool: &Pool, id: &str, limit: Duration) -> Result<Option<Self>, DbError> {
        #[derive(serde::Deserialize)]
        struct Row(String, String, Option<String>, f64, Vec<crate::policy::Guard>);
        #[derive(serde::Deserialize)]
        struct GrantRow(String, Option<String>, String, String);

        db::within(limit, async {
            let client = Lease::get(pool).await?;
            let statement = client
                .prepare_cached(
                    "SELECT key_max_ttl,
                         ARRAY(SELECT id FROM principals WHERE tenant = $1),
                         (SELECT coalesce(json_agg(json_build_array(
                             name, upstream_name, alias, extract(epoch FROM created_at)::float8, guards)), '[]')::text
                             FROM buckets WHERE tenant = $1),
                         (SELECT coalesce(json_agg(json_build_array(id, principal, bucket, prefix)), '[]')::text
                             FROM grants WHERE tenant = $1)
                     FROM tenants WHERE id = $1 AND NOT deleted",
                )
                .await?;
            let row = client.query_opt(&statement, &[&id]).await?;
            client.done();
            let Some(row) = row else {
                return Ok(None);
            };
            let bad = |e: serde_json::Error| DbError::Failed(format!("reading tenant {id}: {e}"), None);
            let buckets: Vec<Row> = serde_json::from_str(row.get(2)).map_err(bad)?;
            let rows: Vec<GrantRow> = serde_json::from_str(row.get(3)).map_err(bad)?;
            let mut grants: HashMap<String, HashMap<String, Vec<Grant>>> = HashMap::new();
            for GrantRow(id, principal, bucket, prefix) in rows {
                grants.entry(bucket).or_default().entry(prefix).or_default().push(Grant { id, principal });
            }
            Ok(Some(Tenant {
                id: id.to_owned(),
                key_max_ttl: row.get(0),
                principals: row.get::<_, Vec<String>>(1).into_iter().collect(),
                buckets: buckets
                    .into_iter()
                    .map(|Row(name, upstream_name, alias, created_at, guards)| {
                        (name.clone(), Bucket { name, upstream_name, alias, created_at, guards })
                    })
                    .collect(),
                grants,
            }))
        })
        .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// As `s3_credentials.secret_for("server secret", "FLKABCDEFGHIJKLMNOPQ")`.
    #[test]
    fn secrets_are_derived_as_flock_does() {
        assert_eq!(secret_for(b"server secret", "FLKABCDEFGHIJKLMNOPQ"), "hVClJcA5oLmd14dXxy4-oPaPXdB8Q-UfAaWGeKY6KzU");
    }

    #[test]
    fn key_ids() {
        assert!(is_key_id("FLKABCDEFGHIJKLMNOPQ"));
        for id in ["", "AKIAABCDEFGHIJKLMNOP", "FLK\0", "FLK/x", "FLK é", &format!("FLK{}", "A".repeat(200))] {
            assert!(!is_key_id(id), "{id:?}");
        }
    }
}
