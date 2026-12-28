//! The private admin API (047, D306), which `flock-s3-proxy admin` serves: Flock fills the
//! proxy's database through it. Every change notifies the proxies in its own transaction.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::Arc;
use std::time::Duration;

use bytes::Bytes;
use deadpool_postgres::{Pool, Transaction};
use http::{Method, Request, Response, StatusCode, header};
use http_body_util::{BodyExt, Full, LengthLimitError, Limited};
use opentelemetry::propagation::TextMapPropagator;
use opentelemetry::trace::{FutureExt, SpanBuilder, TraceContextExt};
use opentelemetry::{Context, KeyValue};
use opentelemetry_http::HeaderExtractor;
use opentelemetry_sdk::propagation::TraceContextPropagator;
use parking_lot::Mutex;
use rand::Rng;
use serde::de::DeserializeOwned;
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use tokio_postgres::error::SqlState;

use crate::db::{self, DbError, Lease, Trouble};
use crate::directory::{CHANNEL, KEY_PREFIX, secret_for};
use crate::policy::Guard;
use crate::{metrics, telemetry, traces};

/// Importing a key takes about 250 bytes, so this fits over 100,000 of them.
const MAX_BODY: usize = 32 * 1024 * 1024;
const TIMEOUT: Duration = Duration::from_secs(60);
/// A key younger than this isn't revoked for missing in a tenant's `keys`: its row in Flock may
/// not have been committed when Flock read them.
const GRACE_SECONDS: f64 = 600.0;
/// How much longer than the tenant's maximum a new key may live: clocks differ, and the request
/// took a moment.
const SKEW_SECONDS: f64 = 60.0;
/// How long a key is kept after it expired, and the revocation of one this database never had.
const KEEP_DAYS: i32 = 30;
const ALPHABET: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

/// What it answers, besides /healthz.
const ROUTES: [(&str, Method); 9] = [
    ("/v1/status", Method::GET),
    ("/v1/key-secret", Method::PUT),
    ("/v1/tenant", Method::PUT),
    ("/v1/ready", Method::POST),
    ("/v1/keys", Method::POST),
    ("/v1/keys/import", Method::POST),
    ("/v1/keys/revoke", Method::POST),
    ("/v1/keys/usage", Method::POST),
    ("/v1/grants/usage", Method::POST),
];

pub struct Admin {
    pool: Pool,
    token: [u8; 32],
    /// The database's, as health checks find it.
    trouble: Mutex<Trouble>,
}

/// A call refused or failed: its status, code and message.
#[derive(Debug)]
pub struct Refusal(pub u16, pub &'static str, pub String);

impl From<DbError> for Refusal {
    fn from(e: DbError) -> Self {
        match e {
            DbError::Unreachable(m) => Refusal(503, "unavailable", format!("the database can't be reached: {m}")),
            // Data PostgreSQL won't take (class 22), such as a time out of range.
            DbError::Failed(m, Some(code)) if code.code().starts_with("22") => Refusal(422, "invalid", m),
            DbError::Failed(m, Some(SqlState::LOCK_NOT_AVAILABLE | SqlState::QUERY_CANCELED)) => {
                Refusal(503, "unavailable", m)
            }
            DbError::Failed(m, _) => Refusal(500, "internal", m),
        }
    }
}

impl From<tokio_postgres::Error> for Refusal {
    fn from(e: tokio_postgres::Error) -> Self {
        DbError::from(e).into()
    }
}

fn invalid(message: impl Into<String>) -> Refusal {
    Refusal(422, "invalid", message.into())
}

type Answer = Result<(u16, Value), Refusal>;

// ---------------------------------------------------------------------- bodies

/// A field that may be null but not missing, which would mean something by mistake.
fn nullable<'de, D: Deserializer<'de>, T: Deserialize<'de>>(d: D) -> Result<Option<T>, D::Error> {
    Option::deserialize(d)
}

#[derive(Deserialize)]
pub struct Secret {
    pub secret: String,
}

#[derive(Deserialize)]
pub struct TenantState {
    pub tenant: String,
    pub version: i64,
    #[serde(default)]
    pub deleted: bool,
    #[serde(deserialize_with = "nullable")]
    pub key_max_ttl: Option<i64>,
    pub principals: Vec<String>,
    pub buckets: Vec<BucketState>,
    pub grants: Vec<GrantState>,
    #[serde(default)]
    pub keys: Option<Vec<String>>,
}

#[derive(Deserialize)]
pub struct BucketState {
    pub name: String,
    pub upstream_name: String,
    #[serde(default)]
    pub alias: Option<String>,
    pub created_at: f64,
    #[serde(default)]
    pub guards: Vec<Guard>,
}

#[derive(Deserialize)]
pub struct GrantState {
    pub id: String,
    #[serde(deserialize_with = "nullable")]
    pub principal: Option<String>,
    pub bucket: String,
    pub prefix: String,
}

#[derive(Deserialize)]
pub struct KeyRequest {
    pub tenant: String,
    pub principal: String,
    #[serde(default)]
    pub name: String,
    pub read_only: bool,
    #[serde(deserialize_with = "nullable")]
    pub expires_at: Option<f64>,
}

#[derive(Deserialize)]
pub struct Import {
    pub keys: Vec<ImportedKey>,
}

#[derive(Deserialize)]
pub struct ImportedKey {
    pub access_key_id: String,
    pub tenant: String,
    pub principal: String,
    #[serde(default)]
    pub name: String,
    pub read_only: bool,
    pub created_at: f64,
    #[serde(deserialize_with = "nullable")]
    pub expires_at: Option<f64>,
}

#[derive(Deserialize)]
pub struct KeyIds {
    pub access_key_ids: Vec<String>,
}

#[derive(Deserialize)]
pub struct GrantIds {
    pub tenant: String,
    pub ids: Vec<String>,
}

/// An id or a name: some text PostgreSQL can hold and a notification can carry.
fn text(what: &str, value: &str) -> Result<(), Refusal> {
    if value.is_empty() || value.len() > 1024 || value.contains('\0') {
        return Err(invalid(format!("{what} must be 1 to 1024 bytes of text")));
    }
    Ok(())
}

/// A display name, which may be empty.
fn label(value: &str) -> Result<(), Refusal> {
    if value.len() > 4096 || value.contains('\0') {
        return Err(invalid("name must be at most 4096 bytes of text"));
    }
    Ok(())
}

fn time(what: &str, value: f64) -> Result<(), Refusal> {
    // Up to the year 9999.
    if !(0.0..=253_402_300_799.0).contains(&value) {
        return Err(invalid(format!("{what} must be a time in epoch seconds")));
    }
    Ok(())
}

impl TenantState {
    fn check(&self) -> Result<(), Refusal> {
        text("tenant", &self.tenant)?;
        if self.version < 1 || self.key_max_ttl.is_some_and(|ttl| ttl < 0) {
            return Err(invalid("version must be positive, and key_max_ttl not negative"));
        }
        let mut seen = BTreeSet::new();
        for principal in &self.principals {
            text("a principal", principal)?;
        }
        for bucket in &self.buckets {
            text("a bucket's name", &bucket.name)?;
            text("a bucket's upstream_name", &bucket.upstream_name)?;
            time("a bucket's created_at", bucket.created_at)?;
            if let Some(alias) = &bucket.alias {
                text("a bucket's alias", alias)?;
            }
            for guard in &bucket.guards {
                if !(guard.prefix.is_empty() || guard.prefix.ends_with('/')) || guard.prefix.contains('\0') {
                    return Err(invalid(format!("the guard prefix {:?} must be empty or end in /", guard.prefix)));
                }
                if guard.message.contains('\0') {
                    return Err(invalid("a guard's message must be text"));
                }
            }
            if !seen.insert(("bucket", &bucket.name)) {
                return Err(invalid(format!("two buckets are called {:?}", bucket.name)));
            }
        }
        for grant in &self.grants {
            text("a grant's id", &grant.id)?;
            text("a grant's bucket", &grant.bucket)?;
            if let Some(principal) = &grant.principal {
                text("a grant's principal", principal)?;
            }
            if grant.prefix.len() < 2 || !grant.prefix.ends_with('/') || grant.prefix.contains('\0') {
                return Err(invalid(format!("the grant prefix {:?} must name a folder and end in /", grant.prefix)));
            }
            if !seen.insert(("grant", &grant.id)) {
                return Err(invalid(format!("two grants have the id {:?}", grant.id)));
            }
        }
        Ok(())
    }
}

// ---------------------------------------------------------------------- changes

/// Run `$work` in a transaction `$tx`, again if it lost a deadlock or a race. A macro because an
/// async closure that borrows isn't `Send`.
macro_rules! change {
    ($pool:expr, |$tx:ident| $work:expr) => {{
        let mut attempt = 0;
        loop {
            let done: Result<_, DbError> = db::within(TIMEOUT, async {
                let mut client = Lease::get($pool).await?;
                let $tx = client.transaction().await?;
                $tx.batch_execute("SET LOCAL lock_timeout = '4s'; SET LOCAL statement_timeout = '30s'").await?;
                let done = $work;
                $tx.commit().await?;
                client.done();
                Ok(done)
            })
            .await;
            attempt += 1;
            match done {
                Err(e) if attempt < 5 && lost(&e) => tracing::info!(attempt, error = %e, "lost a race; trying again"),
                done => break done,
            }
        }
    }};
}

fn lost(e: &DbError) -> bool {
    e.code().is_some_and(|c| [SqlState::T_R_DEADLOCK_DETECTED, SqlState::T_R_SERIALIZATION_FAILURE].contains(c))
}

async fn notify(tx: &Transaction<'_>, kind: &str, ids: &[String]) -> Result<(), DbError> {
    if !ids.is_empty() {
        tx.execute("SELECT pg_notify($1, $2 || ':' || id) FROM unnest($3::text[]) id", &[&CHANNEL, &kind, &ids])
            .await?;
    }
    Ok(())
}

/// Bring a tenant to `state` unless it has a newer one. The counts are of what differed, by
/// kind; nothing else is written or notified.
async fn put_tenant(tx: &Transaction<'_>, state: &TenantState) -> Result<Option<BTreeMap<&'static str, u64>>, DbError> {
    let id = &state.tenant;
    // The row, new or not, is locked until the end: calls for one tenant take turns.
    let new = tx
        .execute("INSERT INTO tenants (id, version, deleted) VALUES ($1, 0, true) ON CONFLICT DO NOTHING", &[id])
        .await?;
    let row = tx.query_one("SELECT version, key_max_ttl, deleted FROM tenants WHERE id = $1 FOR UPDATE", &[id]).await?;
    if state.version <= row.get::<_, i64>(0) {
        return Ok(None);
    }
    let differs =
        new > 0 || row.get::<_, Option<i64>>(1) != state.key_max_ttl || row.get::<_, bool>(2) != state.deleted;
    tx.execute(
        "UPDATE tenants SET version = $2, key_max_ttl = $3, deleted = $4 WHERE id = $1",
        &[id, &state.version, &state.key_max_ttl, &state.deleted],
    )
    .await?;

    let mut principals =
        tx.execute("DELETE FROM principals WHERE tenant = $1 AND id <> ALL ($2)", &[id, &state.principals]).await?;
    principals += tx
        .execute(
            "INSERT INTO principals (tenant, id) SELECT $1, id FROM unnest($2::text[]) id ON CONFLICT DO NOTHING",
            &[id, &state.principals],
        )
        .await?;

    let names: Vec<&str> = state.buckets.iter().map(|b| b.name.as_str()).collect();
    let upstream_names: Vec<&str> = state.buckets.iter().map(|b| b.upstream_name.as_str()).collect();
    let aliases: Vec<Option<&str>> = state.buckets.iter().map(|b| b.alias.as_deref()).collect();
    let created: Vec<f64> = state.buckets.iter().map(|b| b.created_at).collect();
    let guards: Vec<String> =
        state.buckets.iter().map(|b| serde_json::to_string(&b.guards).expect("guards are JSON")).collect();
    let mut buckets = tx.execute("DELETE FROM buckets WHERE tenant = $1 AND name <> ALL ($2)", &[id, &names]).await?;
    buckets += tx
        .execute(
            "INSERT INTO buckets AS b (tenant, name, upstream_name, alias, created_at, guards)
             SELECT $1, name, upstream_name, alias, to_timestamp(created_at), guards::jsonb
             FROM unnest($2::text[], $3::text[], $4::text[], $5::float8[], $6::text[])
                 u (name, upstream_name, alias, created_at, guards)
             ON CONFLICT (tenant, name) DO UPDATE SET upstream_name = excluded.upstream_name, alias = excluded.alias,
                 created_at = excluded.created_at, guards = excluded.guards
             WHERE (b.upstream_name, b.alias, b.created_at, b.guards)
                 IS DISTINCT FROM (excluded.upstream_name, excluded.alias, excluded.created_at, excluded.guards)",
            &[id, &names, &upstream_names, &aliases, &created, &guards],
        )
        .await?;

    let ids: Vec<&str> = state.grants.iter().map(|g| g.id.as_str()).collect();
    let owners: Vec<Option<&str>> = state.grants.iter().map(|g| g.principal.as_deref()).collect();
    let places: Vec<&str> = state.grants.iter().map(|g| g.bucket.as_str()).collect();
    let prefixes: Vec<&str> = state.grants.iter().map(|g| g.prefix.as_str()).collect();
    let mut grants = tx.execute("DELETE FROM grants WHERE tenant = $1 AND id <> ALL ($2)", &[id, &ids]).await?;
    grants += tx
        .execute(
            "INSERT INTO grants AS g (tenant, id, principal, bucket, prefix)
             SELECT $1, * FROM unnest($2::text[], $3::text[], $4::text[], $5::text[])
             ON CONFLICT (tenant, id) DO UPDATE SET principal = excluded.principal, bucket = excluded.bucket,
                 prefix = excluded.prefix
             WHERE (g.principal, g.bucket, g.prefix)
                 IS DISTINCT FROM (excluded.principal, excluded.bucket, excluded.prefix)",
            &[id, &ids, &owners, &places, &prefixes],
        )
        .await?;
    if differs || principals + buckets + grants > 0 {
        notify(tx, "tenant", std::slice::from_ref(id)).await?;
    }

    let mut revoked = Vec::new();
    if let Some(keys) = &state.keys {
        let rows = tx
            .query(
                "UPDATE keys SET revoked_at = now() WHERE access_key_id IN (
                     SELECT access_key_id FROM keys
                     WHERE tenant = $1 AND revoked_at IS NULL AND access_key_id <> ALL ($2)
                         AND created_at < now() - make_interval(secs => $3)
                         AND (expires_at IS NULL OR expires_at > now())
                     ORDER BY access_key_id FOR UPDATE
                 ) RETURNING access_key_id",
                &[id, keys, &GRACE_SECONDS],
            )
            .await?;
        revoked = rows.iter().map(|row| row.get(0)).collect();
        notify(tx, "key", &revoked).await?;
    }
    let counts = [
        ("tenant", u64::from(differs)),
        ("principals", principals),
        ("buckets", buckets),
        ("grants", grants),
        ("keys", revoked.len() as u64),
    ];
    Ok(Some(counts.into_iter().filter(|(_, n)| *n > 0).collect()))
}

/// Issue a key, unless its tenant isn't there or caps lifetimes lower.
async fn issue(tx: &Transaction<'_>, request: &KeyRequest) -> Result<Answer, DbError> {
    let tenant = &request.tenant;
    let row = tx
        .query_opt(
            "SELECT t.key_max_ttl, s.key_secret, extract(epoch FROM now())::float8
             FROM tenants t, settings s WHERE t.id = $1 AND NOT t.deleted FOR SHARE OF t",
            &[tenant],
        )
        .await?;
    let Some(row) = row else {
        return Ok(Err(Refusal(404, "unknown_tenant", format!("there is no tenant {tenant:?}"))));
    };
    let (max_ttl, secret, now): (Option<i64>, Option<String>, f64) = (row.get(0), row.get(1), row.get(2));
    let Some(secret) = secret else {
        return Ok(Err(Refusal(409, "no_key_secret", "the key secret has to be set first".into())));
    };
    if let Some(ttl) = max_ttl
        && request.expires_at.is_none_or(|at| at > now + ttl as f64 + SKEW_SECONDS)
    {
        return Ok(Err(Refusal(422, "expiry_too_long", format!("keys of {tenant} live at most {ttl} seconds"))));
    }
    let added = tx
        .execute(
            "INSERT INTO principals (tenant, id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            &[tenant, &request.principal],
        )
        .await?;
    if added > 0 {
        notify(tx, "tenant", std::slice::from_ref(tenant)).await?;
    }
    let id = new_access_key_id();
    let row = tx
        .query_one(
            "INSERT INTO keys (access_key_id, tenant, principal, name, read_only, created_at, expires_at)
             VALUES ($1, $2, $3, $4, $5, now(), to_timestamp($6::float8))
             RETURNING extract(epoch FROM created_at)::float8, extract(epoch FROM expires_at)::float8",
            &[&id, tenant, &request.principal, &request.name, &request.read_only, &request.expires_at],
        )
        .await?;
    Ok(Ok((
        201,
        json!({
            "access_key_id": id,
            "secret_access_key": secret_for(secret.as_bytes(), &id),
            "created_at": row.get::<_, f64>(0),
            "expires_at": row.get::<_, Option<f64>>(1),
        }),
    )))
}

/// `FLK` and 17 random base32 characters: 20 in all, like an AWS access key id (D55).
fn new_access_key_id() -> String {
    let mut rng = rand::rngs::OsRng;
    (0..17).fold(KEY_PREFIX.to_owned(), |mut id, _| {
        id.push(ALPHABET[rng.gen_range(0..ALPHABET.len())] as char);
        id
    })
}

async fn import(tx: &Transaction<'_>, keys: &[ImportedKey]) -> Result<u64, DbError> {
    let mut keys: Vec<&ImportedKey> = keys.iter().collect();
    keys.sort_by(|a, b| a.access_key_id.cmp(&b.access_key_id));
    let ids: Vec<&str> = keys.iter().map(|k| k.access_key_id.as_str()).collect();
    let tenants: Vec<&str> = keys.iter().map(|k| k.tenant.as_str()).collect();
    let principals: Vec<&str> = keys.iter().map(|k| k.principal.as_str()).collect();
    let names: Vec<&str> = keys.iter().map(|k| k.name.as_str()).collect();
    let read_only: Vec<bool> = keys.iter().map(|k| k.read_only).collect();
    let created: Vec<f64> = keys.iter().map(|k| k.created_at).collect();
    let expires: Vec<Option<f64>> = keys.iter().map(|k| k.expires_at).collect();
    // Not those `clean` would delete again.
    tx.execute(
        "INSERT INTO keys (access_key_id, tenant, principal, name, read_only, created_at, expires_at)
         SELECT id, tenant, principal, name, read_only, to_timestamp(created_at), to_timestamp(expires_at)
         FROM unnest($1::text[], $2::text[], $3::text[], $4::text[], $5::bool[], $6::float8[], $7::float8[])
             u (id, tenant, principal, name, read_only, created_at, expires_at)
         WHERE expires_at IS NULL OR to_timestamp(expires_at) > now() - make_interval(days => $8)
         ON CONFLICT DO NOTHING",
        &[&ids, &tenants, &principals, &names, &read_only, &created, &expires, &KEEP_DAYS],
    )
    .await
    .map_err(Into::into)
}

/// Revoke keys; those this database never had are recorded, so a late import doesn't add them.
async fn revoke(tx: &Transaction<'_>, ids: &[String]) -> Result<u64, DbError> {
    let ids: Vec<&String> = ids.iter().collect::<BTreeSet<_>>().into_iter().collect();
    let rows = tx
        .query(
            "INSERT INTO keys AS k (access_key_id, revoked_at) SELECT id, now() FROM unnest($1::text[]) id
             ON CONFLICT (access_key_id) DO UPDATE SET revoked_at = excluded.revoked_at WHERE k.revoked_at IS NULL
             RETURNING k.access_key_id",
            &[&ids],
        )
        .await?;
    let revoked: Vec<String> = rows.iter().map(|row| row.get(0)).collect();
    notify(tx, "key", &revoked).await?;
    Ok(revoked.len() as u64)
}

/// Delete keys no one can use or bring back any more: a revoked one once it would have expired,
/// and a day after it was revoked at the earliest; others a while after they expired.
pub async fn clean(pool: &Pool) -> Result<u64, DbError> {
    db::within(TIMEOUT, async {
        let client = Lease::get(pool).await?;
        let deleted = client
            .execute(
                "DELETE FROM keys WHERE CASE
                     WHEN revoked_at IS NULL THEN expires_at < now() - make_interval(days => $1)
                     WHEN tenant IS NULL THEN revoked_at < now() - make_interval(days => $1)
                     ELSE expires_at < now() AND revoked_at < now() - interval '1 day' END",
                &[&KEEP_DAYS],
            )
            .await?;
        client.done();
        Ok(deleted)
    })
    .await
}

fn usage(ids: &[String], rows: &[tokio_postgres::Row]) -> Value {
    let used: HashMap<&str, Option<f64>> = rows.iter().map(|row| (row.get(0), row.get(1))).collect();
    let usage: serde_json::Map<String, Value> =
        ids.iter().map(|id| (id.clone(), json!(used.get(id.as_str()).copied().flatten()))).collect();
    json!({ "usage": usage })
}

// ---------------------------------------------------------------------- HTTP

impl Admin {
    pub fn new(pool: Pool, token: &str) -> Self {
        Self { pool, token: Sha256::digest(token).into(), trouble: Mutex::default() }
    }

    pub async fn handle<B>(self: Arc<Self>, request: Request<B>) -> Response<Full<Bytes>>
    where
        B: http_body::Body<Data = Bytes>,
        B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
    {
        let started = std::time::Instant::now();
        let (method, path) = (request.method().clone(), request.uri().path().to_owned());
        if path == "/healthz" {
            return self.health().await;
        }
        // Only Flock's API calls this one, so its trace goes on here.
        let caller = HeaderExtractor(request.headers());
        let caller = TraceContextPropagator::new().extract_with_context(&Context::new(), &caller);
        let context = traces::server(caller, || {
            let route = ROUTES.iter().find(|(route, _)| *route == path);
            SpanBuilder::from_name(route.map_or("Other".into(), |(route, method)| format!("{method} {route}")))
                .with_attributes([KeyValue::new("http.request.method", method.to_string())])
        });
        let answer = self.answer(request).with_context(context.clone()).await;
        let _current = context.clone().attach();
        let duration_ms = telemetry::ms(started.elapsed());
        let (status, body) = match answer {
            Ok((status, body)) => {
                tracing::debug!(%method, path, status, duration_ms, "request");
                (status, body)
            }
            Err(Refusal(status, code, message)) => {
                // What is wrong with a secret may quote it.
                let error = if path == "/v1/key-secret" && status < 500 { code } else { &message };
                macro_rules! line {
                    ($level:ident) => {
                        tracing::$level!(%method, path, status, duration_ms, code, error, "request")
                    };
                }
                match status {
                    500 => line!(error),
                    501.. => line!(warn),
                    _ => line!(info),
                }
                if status >= 500 {
                    traces::fail(&context, code);
                }
                (status, json!({ "error": code, "message": message }))
            }
        };
        context.span().set_attribute(KeyValue::new("http.response.status_code", i64::from(status)));
        let route = ROUTES.iter().find(|(route, _)| *route == path).map(|(route, _)| *route);
        metrics::admin(method.as_str(), route, status, started.elapsed());
        response(status, &body)
    }

    /// Whether the database answers, logged when that changes.
    async fn health(&self) -> Response<Full<Bytes>> {
        match db::within(Duration::from_secs(2), self.rows("SELECT 1", &[])).await {
            Ok(_) => {
                if self.trouble.lock().over() {
                    tracing::info!("the database answers again");
                }
                response(200, &json!({ "ok": true }))
            }
            Err(e) => {
                if self.trouble.lock().is_news(&e.to_string()) {
                    tracing::warn!(error = %e, "the database can't be used");
                }
                let Refusal(status, code, message) = e.into();
                response(status, &json!({ "error": code, "message": message }))
            }
        }
    }

    async fn answer<B>(&self, request: Request<B>) -> Answer
    where
        B: http_body::Body<Data = Bytes>,
        B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
    {
        let path = request.uri().path().to_owned();
        let given = request.headers().get(header::AUTHORIZATION).map_or(&b""[..], |v| v.as_bytes());
        let given = given.strip_prefix(b"Bearer ").unwrap_or_default();
        // Digests have one length, so comparing them tells nothing about the token.
        let same: bool = <[u8; 32]>::from(Sha256::digest(given)).ct_eq(&self.token).into();
        if !same {
            return Err(Refusal(401, "unauthorized", "a valid Authorization: Bearer token is needed".into()));
        }
        let Some((_, expected)) = ROUTES.iter().find(|(route, _)| *route == path) else {
            return Err(Refusal(404, "not_found", format!("there is no {path}")));
        };
        if request.method() != expected {
            return Err(Refusal(405, "method_not_allowed", format!("{path} takes {expected}")));
        }
        if path == "/v1/status" {
            return self.status().await;
        }
        let body = read(request.into_body()).await?;
        match path.as_str() {
            "/v1/key-secret" => self.key_secret(parse(&body)?).await,
            "/v1/tenant" => self.tenant(parse(&body)?).await,
            "/v1/ready" => self.ready().await,
            "/v1/keys" => self.issue(parse(&body)?).await,
            "/v1/keys/import" => self.import(parse(&body)?).await,
            "/v1/keys/revoke" => self.revoke(parse(&body)?).await,
            "/v1/keys/usage" => self.key_usage(parse(&body)?).await,
            _ => self.grant_usage(parse(&body)?).await,
        }
    }

    async fn rows(
        &self,
        sql: &str,
        params: &[&(dyn tokio_postgres::types::ToSql + Sync)],
    ) -> Result<Vec<tokio_postgres::Row>, DbError> {
        db::within(TIMEOUT, async {
            let client = Lease::get(&self.pool).await?;
            let rows = client.query(sql, params).await?;
            client.done();
            Ok(rows)
        })
        .await
    }

    async fn status(&self) -> Answer {
        let rows = self
            .rows(
                "SELECT ready_at IS NOT NULL, key_secret IS NOT NULL,
                         (SELECT count(*) FROM tenants WHERE NOT deleted),
                         (SELECT count(*) FROM keys
                             WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now()))
                     FROM settings",
                &[],
            )
            .await?;
        let row = &rows[0];
        Ok((
            200,
            json!({
                "ready": row.get::<_, bool>(0),
                "has_key_secret": row.get::<_, bool>(1),
                "tenants": row.get::<_, i64>(2),
                "keys": row.get::<_, i64>(3),
            }),
        ))
    }

    async fn key_secret(&self, body: Secret) -> Answer {
        text("secret", &body.secret)?;
        let changed = change!(&self.pool, |tx| {
            let row = tx.query_one("SELECT key_secret FROM settings FOR UPDATE", &[]).await?;
            match row.get::<_, Option<String>>(0) {
                None => {
                    tx.execute("UPDATE settings SET key_secret = $1", &[&body.secret]).await?;
                    Some(true)
                }
                Some(stored) => bool::from(stored.as_bytes().ct_eq(body.secret.as_bytes())).then_some(false),
            }
        })?;
        let Some(changed) = changed else {
            return Err(Refusal(409, "secret_differs", "another key secret is set, and keys depend on it".into()));
        };
        if changed {
            tracing::info!("key secret set");
        }
        Ok((200, json!({ "changed": changed })))
    }

    async fn tenant(&self, state: TenantState) -> Answer {
        state.check()?;
        let changed = change!(&self.pool, |tx| put_tenant(&tx, &state).await?)?;
        if let Some(changed) = changed.as_ref().filter(|c| !c.is_empty()) {
            let changed = |kind: &str| changed.get(kind).copied();
            tracing::info!(
                tenant = state.tenant,
                version = state.version,
                deleted = state.deleted,
                principals = changed("principals"),
                buckets = changed("buckets"),
                grants = changed("grants"),
                revoked = changed("keys"),
                "tenant changed"
            );
        }
        Ok((200, json!({ "applied": changed.is_some(), "changed": changed.unwrap_or_default() })))
    }

    async fn ready(&self) -> Answer {
        let set = change!(&self.pool, |tx| {
            let sql = "WITH old AS (SELECT ready_at FROM settings)
                 UPDATE settings SET ready_at = now() FROM old WHERE key_secret IS NOT NULL
                 RETURNING old.ready_at IS NULL";
            tx.query_opt(sql, &[]).await?
        })?;
        let Some(first) = set else {
            return Err(Refusal(409, "no_key_secret", "the key secret has to be set first".into()));
        };
        // Flock says so again now and then.
        if first.get(0) {
            tracing::info!("the database is filled");
        }
        Ok((200, json!({ "ready": true })))
    }

    async fn issue(&self, request: KeyRequest) -> Answer {
        text("tenant", &request.tenant)?;
        text("principal", &request.principal)?;
        label(&request.name)?;
        if let Some(at) = request.expires_at {
            time("expires_at", at)?;
        }
        let (status, key) = change!(&self.pool, |tx| issue(&tx, &request).await?)??;
        tracing::info!(
            tenant = request.tenant,
            principal = request.principal,
            access_key_id = key["access_key_id"].as_str(),
            read_only = request.read_only,
            "key issued"
        );
        Ok((status, key))
    }

    async fn import(&self, body: Import) -> Answer {
        for key in &body.keys {
            text("an access key id", &key.access_key_id)?;
            text("tenant", &key.tenant)?;
            text("principal", &key.principal)?;
            label(&key.name)?;
            time("created_at", key.created_at)?;
            if let Some(at) = key.expires_at {
                time("expires_at", at)?;
            }
        }
        let added = change!(&self.pool, |tx| import(&tx, &body.keys).await?)?;
        if added > 0 {
            tracing::info!(count = added, "keys imported");
        }
        Ok((200, json!({ "added": added })))
    }

    async fn revoke(&self, body: KeyIds) -> Answer {
        for id in &body.access_key_ids {
            text("an access key id", id)?;
        }
        let revoked = change!(&self.pool, |tx| revoke(&tx, &body.access_key_ids).await?)?;
        if revoked > 0 {
            let only = if let [id] = &body.access_key_ids[..] { Some(id) } else { None };
            tracing::info!(count = revoked, access_key_id = only, "keys revoked");
        }
        Ok((200, json!({ "revoked": revoked })))
    }

    async fn key_usage(&self, body: KeyIds) -> Answer {
        for id in &body.access_key_ids {
            text("an access key id", id)?;
        }
        let sql =
            "SELECT access_key_id, extract(epoch FROM last_used_at)::float8 FROM keys WHERE access_key_id = ANY ($1)";
        let rows = self.rows(sql, &[&body.access_key_ids]).await?;
        Ok((200, usage(&body.access_key_ids, &rows)))
    }

    async fn grant_usage(&self, body: GrantIds) -> Answer {
        text("tenant", &body.tenant)?;
        for id in &body.ids {
            text("a grant's id", id)?;
        }
        let sql = "SELECT id, extract(epoch FROM last_used_at)::float8 FROM grants WHERE tenant = $1 AND id = ANY ($2)";
        let rows = self.rows(sql, &[&body.tenant, &body.ids]).await?;
        Ok((200, usage(&body.ids, &rows)))
    }
}

fn response(status: u16, body: &Value) -> Response<Full<Bytes>> {
    let mut response = Response::new(Full::new(Bytes::from(body.to_string())));
    *response.status_mut() = StatusCode::from_u16(status).expect("a valid status");
    response.headers_mut().insert(header::CONTENT_TYPE, header::HeaderValue::from_static("application/json"));
    response
}

/// The answer to everything until the database is there.
pub fn waiting() -> Response<Full<Bytes>> {
    response(503, &json!({ "error": "unavailable", "message": "the database isn't there yet" }))
}

async fn read<B>(body: B) -> Result<Bytes, Refusal>
where
    B: http_body::Body<Data = Bytes>,
    B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
{
    let large = || Refusal(413, "too_large", format!("the body is over {MAX_BODY} bytes"));
    if body.size_hint().lower() > MAX_BODY as u64 {
        return Err(large());
    }
    let body = std::pin::pin!(Limited::new(body, MAX_BODY));
    match tokio::time::timeout(TIMEOUT, body.collect()).await {
        Ok(Ok(body)) => Ok(body.to_bytes()),
        Ok(Err(e)) if e.is::<LengthLimitError>() => Err(large()),
        Ok(Err(e)) => Err(Refusal(400, "bad_body", format!("reading the body failed: {e}"))),
        Err(_) => Err(Refusal(408, "timeout", "the body took too long".into())),
    }
}

fn parse<T: DeserializeOwned>(body: &[u8]) -> Result<T, Refusal> {
    serde_json::from_slice(body)
        .map_err(|e| if e.is_data() { invalid(e.to_string()) } else { Refusal(400, "invalid_json", e.to_string()) })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn new_ids_look_like_flocks() {
        let id = new_access_key_id();
        assert_eq!(id.len(), 20);
        assert!(id.starts_with("FLK") && id.bytes().all(|b| ALPHABET.contains(&b)));
        assert_ne!(id, new_access_key_id());
    }

    #[test]
    fn what_a_tenant_needs() {
        let parsed = |edit: fn(&mut Value)| {
            let mut state = json!({
                "tenant": "org:1", "version": 1, "deleted": false, "key_max_ttl": null, "principals": ["u"],
                "buckets": [{"name": "b", "upstream_name": "u", "alias": null, "created_at": 1.0,
                             "guards": [{"prefix": "a/", "allow_delete": true, "message": ""}]}],
                "grants": [{"id": "g", "principal": null, "bucket": "b", "prefix": "a/b/"}],
            });
            edit(&mut state);
            parse::<TenantState>(state.to_string().as_bytes()).and_then(|s| s.check())
        };
        assert!(parsed(|_| {}).is_ok());
        let bad: [fn(&mut Value); 12] = [
            |s| s["tenant"] = json!(""),
            |s| s["version"] = json!(0),
            |s| s["version"] = json!("1"),
            |s| drop(s.as_object_mut().unwrap().remove("key_max_ttl")),
            |s| drop(s.as_object_mut().unwrap().remove("principals")),
            |s| drop(s["grants"][0].as_object_mut().unwrap().remove("principal")),
            |s| s["grants"][0]["prefix"] = json!("a/b"),
            |s| s["grants"][0]["prefix"] = json!("/"),
            |s| s["buckets"][0]["guards"][0]["prefix"] = json!("a"),
            |s| s["buckets"][0]["created_at"] = json!(1e300),
            |s| s["buckets"] = json!([s["buckets"][0], s["buckets"][0]]),
            |s| s["principals"] = json!(["a\u{0}"]),
        ];
        for (i, edit) in bad.into_iter().enumerate() {
            assert_eq!(parsed(edit).unwrap_err().0, 422, "{i}");
        }
        assert_eq!(parse::<TenantState>(b"{").err().unwrap().0, 400);
    }
}
