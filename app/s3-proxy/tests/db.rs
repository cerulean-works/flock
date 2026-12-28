//! The directory, the admin API and the migrations against a real PostgreSQL:
//! `FLOCK_S3_TEST_DATABASE_URL=postgresql://postgres:…@…/postgres cargo test --release --test db`.
//! Each test makes a database of its own on that server.

use std::sync::Arc;
use std::sync::atomic::{AtomicU8, Ordering::SeqCst};
use std::time::{Duration, Instant};

use bytes::Bytes;
use deadpool_postgres::Pool;
use flock_s3_proxy::admin::{self, Admin};
use flock_s3_proxy::bus::Bus;
use flock_s3_proxy::db;
use flock_s3_proxy::directory::{Caller, Directory, Limits};
use flock_s3_proxy::error::Failure;
use flock_s3_proxy::sigv4::{self, EMPTY_SHA256, SignedRequest, Signer};
use http::Request;
use http_body_util::{BodyExt, Full};
use serde_json::{Value, json};
use tokio::net::{TcpListener, TcpStream};

const ORG: &str = "org:1";
const ME: &str = "org:1/user:7";

macro_rules! server {
    () => {
        match std::env::var("FLOCK_S3_TEST_DATABASE_URL") {
            Ok(url) if !url.is_empty() => url,
            _ => {
                eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
                return;
            }
        }
    };
}

fn unix_now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64()
}

/// A database of its own, not migrated yet.
async fn database(server: &str) -> String {
    let name = format!("t{:016x}", rand::random::<u64>());
    let pool = db::pool(server, 1).unwrap();
    pool.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();
    let mut url = reqwest::Url::parse(server).unwrap();
    url.set_path(&name);
    url.into()
}

struct Env {
    url: String,
    pool: Pool,
    admin: Arc<Admin>,
}

impl Env {
    /// Filled with one tenant, and ready.
    async fn new(server: &str) -> Self {
        let url = database(server).await;
        let pool = db::pool(&url, 16).unwrap();
        db::prepare(&pool).await;
        let env = Self { admin: Arc::new(Admin::new(pool.clone(), "token")), url, pool };
        env.ok("PUT", "/v1/key-secret", json!({"secret": "s"})).await;
        env.put(1, |_| {}).await;
        env.ok("POST", "/v1/ready", json!(null)).await;
        env
    }

    async fn call(&self, method: &str, path: &str, body: Value) -> (u16, Value) {
        self.call_as("Bearer token", method, path, body.to_string()).await
    }

    async fn call_as(&self, token: &str, method: &str, path: &str, body: String) -> (u16, Value) {
        let request = Request::builder().method(method).uri(path).header("authorization", token);
        let response = self.admin.clone().handle(request.body(Full::new(Bytes::from(body))).unwrap()).await;
        let status = response.status().as_u16();
        (status, serde_json::from_slice(&response.into_body().collect().await.unwrap().to_bytes()).unwrap())
    }

    async fn ok(&self, method: &str, path: &str, body: Value) -> Value {
        let (status, answer) = self.call(method, path, body).await;
        assert!(status < 300, "{method} {path}: {status} {answer}");
        answer
    }

    async fn put(&self, version: i64, edit: impl FnOnce(&mut Value)) -> Value {
        let mut state = state(version);
        edit(&mut state);
        self.ok("PUT", "/v1/tenant", state).await
    }

    async fn issue(&self) -> (String, String) {
        let key = json!({"tenant": ORG, "principal": ME, "name": "k", "read_only": false, "expires_at": null});
        let made = self.ok("POST", "/v1/keys", key).await;
        (made["access_key_id"].as_str().unwrap().into(), made["secret_access_key"].as_str().unwrap().into())
    }

    async fn sql(&self, sql: &str) {
        self.pool.get().await.unwrap().batch_execute(sql).await.unwrap();
    }

    async fn one<T: for<'a> tokio_postgres::types::FromSql<'a>>(&self, sql: &str) -> T {
        self.pool.get().await.unwrap().query_one(sql, &[]).await.unwrap().get(0)
    }

    /// A directory that reaches the database through `wire`, if given, and listens.
    async fn directory(&self, limits: Limits, wire: Option<&Wire>) -> (Arc<Directory>, Arc<Bus>) {
        let url = wire.map_or_else(|| self.url.clone(), |w| w.url(&self.url));
        let directory = Directory::new(db::pool(&url, 16).unwrap(), limits);
        assert!(directory.check_ready().await.unwrap());
        let bus = Bus::new(url, directory.clone(), true);
        bus.start().await;
        assert!(directory.is_listening());
        (directory, bus)
    }
}

fn state(version: i64) -> Value {
    json!({
        "tenant": ORG, "version": version, "deleted": false, "key_max_ttl": null, "principals": [ME],
        "buckets": [{"name": "b", "upstream_name": "1-b", "alias": "other", "created_at": 1.25,
                     "guards": [{"prefix": "p/", "allow_delete": true, "message": "no {folder}"}]}],
        "grants": [{"id": "g1", "principal": null, "bucket": "b", "prefix": "p/1/"}],
    })
}

fn signed(id: &str, secret: &str) -> SignedRequest {
    let now = unix_now();
    let signer = Signer::new(id.into(), secret.into(), "us-east-1".into());
    let headers = signer.sign("GET", "h", "/b/k", &[], vec![], EMPTY_SHA256, now);
    let mut headers: Vec<(String, String)> = headers;
    if !headers.iter().any(|(n, _)| n == "host") {
        headers.push(("host".into(), "h".into()));
    }
    sigv4::parse_request("GET", "/b/k", "", &headers, now).unwrap()
}

async fn auth(directory: &Arc<Directory>, key: &(String, String)) -> Result<Caller, Failure> {
    directory.authenticate(&signed(&key.0, &key.1), unix_now()).await
}

/// The S3 error code a request with `key` is refused with, or "ok".
async fn code(directory: &Arc<Directory>, key: &(String, String)) -> String {
    match auth(directory, key).await {
        Ok(_) => "ok".into(),
        Err(Failure::S3(e)) => e.code.into(),
        Err(Failure::Unavailable(_)) => "unavailable".into(),
        Err(Failure::Busy) => "busy".into(),
        Err(e) => format!("{e:?}"),
    }
}

async fn until(what: &str, mut check: impl AsyncFnMut() -> bool) {
    let started = Instant::now();
    while !check().await {
        assert!(started.elapsed() < Duration::from_secs(10), "never: {what}");
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
}

const OPEN: u8 = 0;
const REFUSING: u8 = 1;
const SILENT: u8 = 2;

/// A network between the directory and PostgreSQL that can break.
struct Wire {
    port: u16,
    mode: Arc<AtomicU8>,
}

impl Wire {
    async fn new(url: &str) -> Self {
        let url = reqwest::Url::parse(url).unwrap();
        let to = (url.host_str().unwrap().to_owned(), url.port().unwrap_or(5432));
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let mode = Arc::new(AtomicU8::new(OPEN));
        let state = mode.clone();
        tokio::spawn(async move {
            loop {
                let (mut from, _) = listener.accept().await.unwrap();
                let (to, state) = (to.clone(), state.clone());
                tokio::spawn(async move {
                    if state.load(SeqCst) == REFUSING {
                        return;
                    }
                    let mut to = TcpStream::connect(to).await.unwrap();
                    let (mut a, mut b) = (vec![0; 65536], vec![0; 65536]);
                    use tokio::io::{AsyncReadExt, AsyncWriteExt};
                    loop {
                        let (n, up) = tokio::select! {
                            n = from.read(&mut a) => (n.unwrap_or(0), true),
                            n = to.read(&mut b) => (n.unwrap_or(0), false),
                            _ = tokio::time::sleep(Duration::from_millis(5)) => {
                                if state.load(SeqCst) == REFUSING {
                                    return;
                                }
                                continue;
                            }
                        };
                        // Silent: what was sent arrives once the network is back.
                        while state.load(SeqCst) == SILENT {
                            tokio::time::sleep(Duration::from_millis(5)).await;
                        }
                        let sent = if up { to.write_all(&a[..n]).await } else { from.write_all(&b[..n]).await };
                        if n == 0 || sent.is_err() {
                            return;
                        }
                    }
                });
            }
        });
        Self { port, mode }
    }

    fn url(&self, url: &str) -> String {
        let mut url = reqwest::Url::parse(url).unwrap();
        url.set_host(Some("127.0.0.1")).unwrap();
        url.set_port(Some(self.port)).unwrap();
        url.into()
    }

    fn set(&self, mode: u8) {
        self.mode.store(mode, SeqCst);
    }
}

// ---------------------------------------------------------------------- migrations

#[tokio::test(flavor = "multi_thread")]
async fn migrations_apply_once_however_many_start() {
    let server = server!();
    let url = database(&server).await;
    let starts = (0..12).map(|_| {
        let url = url.clone();
        tokio::spawn(async move { db::migrate(&db::pool(&url, 2).unwrap()).await })
    });
    for start in starts.collect::<Vec<_>>() {
        start.await.unwrap().unwrap();
    }
    let pool = db::pool(&url, 1).unwrap();
    let row = pool.get().await.unwrap().query_one("SELECT count(*) FROM migrations", &[]).await.unwrap();
    assert_eq!(row.get::<_, i64>(0), db::MIGRATIONS.len() as i64);
}

#[tokio::test(flavor = "multi_thread")]
async fn starting_waits_for_flock_to_create_the_database() {
    let server = server!();
    let mut url = reqwest::Url::parse(&server).unwrap();
    let name = format!("t{:016x}", rand::random::<u64>());
    url.set_path(&name);
    let pool = db::pool(url.as_str(), 1).unwrap();
    let start = tokio::spawn(async move { db::prepare(&pool).await });
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert!(!start.is_finished());
    let owner = db::pool(&server, 1).unwrap();
    owner.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();
    start.await.unwrap();
}

// ---------------------------------------------------------------------- admin API

#[tokio::test(flavor = "multi_thread")]
async fn setting_up() {
    let server = server!();
    let url = database(&server).await;
    let pool = db::pool(&url, 4).unwrap();
    db::prepare(&pool).await;
    let env = Env { admin: Arc::new(Admin::new(pool.clone(), "token")), url, pool };
    let empty = json!({"ready": false, "has_key_secret": false, "tenants": 0, "keys": 0});
    assert_eq!(env.ok("GET", "/v1/status", json!(null)).await, empty);
    let directory = Directory::new(env.pool.clone(), Limits::default());
    assert!(!directory.check_ready().await.unwrap());
    assert_eq!(code(&directory, &("FLKA".into(), "x".into())).await, "unavailable");

    let error = |(status, body): (u16, Value)| (status, body["error"].as_str().unwrap_or_default().to_owned());
    env.put(1, |_| {}).await;
    let key = json!({"tenant": ORG, "principal": ME, "name": "", "read_only": true, "expires_at": null});
    assert_eq!(error(env.call("POST", "/v1/keys", key).await), (409, "no_key_secret".into()));
    assert_eq!(error(env.call("POST", "/v1/ready", json!(null)).await), (409, "no_key_secret".into()));
    env.ok("PUT", "/v1/key-secret", json!({"secret": "s"})).await;
    env.ok("PUT", "/v1/key-secret", json!({"secret": "s"})).await;
    let other = env.call("PUT", "/v1/key-secret", json!({"secret": "t"})).await;
    assert_eq!(error(other), (409, "secret_differs".into()));
    assert!(!directory.check_ready().await.unwrap());
    env.ok("POST", "/v1/ready", json!(null)).await;
    let at: Option<std::time::SystemTime> = env.one("SELECT ready_at FROM settings").await;
    env.ok("POST", "/v1/ready", json!(null)).await;
    assert!(at < env.one("SELECT ready_at FROM settings").await, "each call confirms the data anew");
    assert!(directory.check_ready().await.unwrap());
    let full = json!({"ready": true, "has_key_secret": true, "tenants": 1, "keys": 0});
    assert_eq!(env.ok("GET", "/v1/status", json!(null)).await, full);

    for token in ["", "token", "Bearer ", "Bearer tokem", "Bearer token ", "Basic token"] {
        assert_eq!(error(env.call_as(token, "GET", "/v1/status", "".into()).await), (401, "unauthorized".into()));
    }
    assert_eq!(env.call_as("", "GET", "/healthz", "".into()).await.0, 200);
    assert_eq!(error(env.call("GET", "/v1/nothing", json!(null)).await), (404, "not_found".into()));
    assert_eq!(error(env.call("POST", "/v1/tenant", json!(null)).await), (405, "method_not_allowed".into()));
    let bad = env.call_as("Bearer token", "PUT", "/v1/tenant", "{".into()).await;
    assert_eq!(error(bad), (400, "invalid_json".into()));
    assert_eq!(error(env.call("PUT", "/v1/tenant", json!({})).await), (422, "invalid".into()));
    let large = env.call_as("Bearer token", "PUT", "/v1/tenant", " ".repeat(33 << 20)).await;
    assert_eq!(error(large), (413, "too_large".into()));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_tenant_only_moves_forward() {
    let server = server!();
    let env = Env::new(&server).await;
    let (_directory, bus) = env.directory(Limits::default(), None).await;
    let heard = || std::mem::take(&mut *bus.log.as_ref().unwrap().lock());
    // Same version, older version, same state: nothing to do.
    let ignored = json!({"applied": false, "changed": {}});
    assert_eq!(env.put(1, |s| s["principals"] = json!([])).await, ignored);
    assert_eq!(env.put(5, |_| {}).await, json!({"applied": true, "changed": {}}));
    assert_eq!(env.put(4, |s| s["principals"] = json!([])).await, ignored);
    assert_eq!(env.one::<i64>("SELECT version FROM tenants").await, 5);

    env.sql("UPDATE grants SET last_used_at = to_timestamp(5)").await;
    let answer = env
        .put(6, |s| {
            s["key_max_ttl"] = json!(3600);
            s["principals"] = json!(["a", "b", ME]);
            s["buckets"][0]["guards"][0]["message"] = json!("other");
            s["grants"] = json!([
                {"id": "g1", "principal": ME, "bucket": "b", "prefix": "p/2/"},
                {"id": "g2", "principal": null, "bucket": "b", "prefix": "p/3/"},
            ]);
        })
        .await;
    let changed = json!({"tenant": 1, "principals": 2, "buckets": 1, "grants": 2});
    assert_eq!(answer, json!({"applied": true, "changed": changed}));
    let usage = env.ok("POST", "/v1/grants/usage", json!({"tenant": ORG, "ids": ["g1", "g2", "g3"]})).await;
    assert_eq!(usage, json!({"usage": {"g1": 5.0, "g2": null, "g3": null}}));
    // One notification, for the one call that changed something.
    env.sql("SELECT pg_notify('flock_s3', 'end')").await;
    let mut all = Vec::new();
    until("the notifications", async || {
        all.extend(heard());
        all.last().is_some_and(|(_, p)| p == "end")
    })
    .await;
    assert_eq!(all, [("flock_s3".into(), format!("tenant:{ORG}")), ("flock_s3".to_owned(), "end".to_owned())]);
}

#[tokio::test(flavor = "multi_thread")]
async fn concurrent_states_end_with_the_newest() {
    let server = server!();
    let env = Arc::new(Env::new(&server).await);
    let mut versions: Vec<i64> = (2..200).collect();
    rand::seq::SliceRandom::shuffle(&mut versions[..], &mut rand::thread_rng());
    let calls = versions.into_iter().map(|version| {
        let env = env.clone();
        tokio::spawn(async move {
            env.put(version, |s| {
                s["principals"] = json!([format!("p{version}"), format!("p{}", version % 7)]);
                s["grants"][0]["prefix"] = json!(format!("p/{version}/"));
            })
            .await
        })
    });
    for call in calls.collect::<Vec<_>>() {
        call.await.unwrap();
    }
    assert_eq!(env.one::<i64>("SELECT version FROM tenants").await, 199);
    assert_eq!(env.one::<String>("SELECT string_agg(id, ' ' ORDER BY id) FROM principals").await, "p199 p3");
    assert_eq!(env.one::<String>("SELECT prefix FROM grants").await, "p/199/");
}

#[tokio::test(flavor = "multi_thread")]
async fn keys_issued_imported_and_revoked() {
    let server = server!();
    let env = Env::new(&server).await;
    let now = unix_now();
    let request = |tenant: &str, expires_at: Value| json!({"tenant": tenant, "principal": "new", "name": "n", "read_only": false, "expires_at": expires_at});
    let (status, answer) = env.call("POST", "/v1/keys", request("org:2", json!(null))).await;
    assert_eq!((status, &answer["error"]), (404, &json!("unknown_tenant")));
    env.put(2, |s| s["key_max_ttl"] = json!(3600)).await;
    for expires_at in [json!(null), json!(now + 7200.0)] {
        let (status, answer) = env.call("POST", "/v1/keys", request(ORG, expires_at)).await;
        assert_eq!((status, &answer["error"]), (422, &json!("expiry_too_long")));
    }
    let (status, made) = env.call("POST", "/v1/keys", request(ORG, json!(now + 3600.0))).await;
    assert_eq!(status, 201);
    assert!((made["created_at"].as_f64().unwrap() - now).abs() < 60.0);
    assert!((made["expires_at"].as_f64().unwrap() - now - 3600.0).abs() < 0.001);
    assert!(env.one::<bool>("SELECT EXISTS (SELECT FROM principals WHERE id = 'new')").await);

    let imported = |id: &str, expires_at: Value| json!({"access_key_id": id, "tenant": ORG, "principal": ME, "name": "", "read_only": false, "created_at": now - 5000.0, "expires_at": expires_at});
    let issued = made["access_key_id"].as_str().unwrap().to_owned();
    // A revocation that overtakes the import wins.
    let ids = json!({"access_key_ids": ["FLKLATE", &issued, "FLKLATE"]});
    assert_eq!(env.ok("POST", "/v1/keys/revoke", ids.clone()).await, json!({"revoked": 2}));
    assert_eq!(env.ok("POST", "/v1/keys/revoke", ids).await, json!({"revoked": 0}));
    let keys = json!([
        imported("FLKLATE", json!(null)),
        imported(&issued, json!(null)),
        imported("FLKOLD", json!(null)),
        imported("FLKLONGGONE", json!(now - 90.0 * 86400.0)),
        imported("FLKOLD", json!(null)),
    ]);
    assert_eq!(env.ok("POST", "/v1/keys/import", json!({"keys": keys})).await, json!({"added": 1}));
    assert_eq!(env.ok("POST", "/v1/keys/import", json!({"keys": keys})).await, json!({"added": 0}));
    let live = "SELECT string_agg(access_key_id, ' ') FROM keys WHERE revoked_at IS NULL";
    assert_eq!(env.one::<String>(live).await, "FLKOLD");
    // Every key that should work: FLKOLD isn't there, and an issued one is too new to tell.
    env.put(3, |_| {}).await;
    let (young, _) = env.issue().await;
    assert_eq!(env.put(4, |s| s["keys"] = json!(["FLKOLD"])).await["changed"], json!({}));
    assert_eq!(env.put(5, |s| s["keys"] = json!([])).await["changed"], json!({"keys": 1}));
    assert_eq!(env.one::<String>(live).await, young);
    env.sql("UPDATE keys SET created_at = now() - interval '11 minutes'").await;
    assert_eq!(env.put(6, |s| s["keys"] = json!([])).await["changed"], json!({"keys": 1}));

    // Tombstones outlive the key, and a day.
    env.sql(
        "TRUNCATE keys;
         INSERT INTO keys (access_key_id, tenant, principal, created_at, expires_at, revoked_at)
         SELECT id, 't', 'p', now(), now() + e::interval, now() + r::interval FROM (VALUES
             ('keep live', '1 day', NULL), ('keep forever', NULL, NULL), ('keep expired', '-29 days', NULL),
             ('gone expired', '-31 days', NULL), ('keep revoked', '1 day', '-9 days'),
             ('keep revoked forever', NULL, '-900 days'), ('keep new', '-1 hour', '-1 hour'),
             ('gone revoked', '-1 hour', '-25 hours')) v (id, e, r);
         INSERT INTO keys (access_key_id, revoked_at) VALUES
             ('keep unknown', now() - interval '29 days'), ('gone unknown', now() - interval '31 days')",
    )
    .await;
    assert_eq!(admin::clean(&env.pool).await.unwrap(), 3);
    assert_eq!(env.one::<i64>("SELECT count(*) FROM keys WHERE access_key_id LIKE 'gone%'").await, 0);
}

/// The first fill, at several times production's size.
#[tokio::test(flavor = "multi_thread")]
async fn thousands_of_keys_at_once() {
    let server = server!();
    let env = Env::new(&server).await;
    let ids: Vec<String> = (0..20_000).map(|i| format!("FLK{i:017}")).collect();
    let keys: Vec<Value> = ids
        .iter()
        .map(|id| json!({"access_key_id": id, "tenant": ORG, "principal": ME, "name": "a key", "read_only": false, "created_at": 1.5, "expires_at": null}))
        .collect();
    let started = Instant::now();
    assert_eq!(env.ok("POST", "/v1/keys/import", json!({"keys": keys})).await["added"], 20_000);
    assert_eq!(env.put(2, |s| s["keys"] = json!(ids)).await["changed"], json!({}));
    assert_eq!(env.put(3, |s| s["keys"] = json!(ids[..10])).await["changed"], json!({"keys": 19_990}));
    assert!(started.elapsed() < Duration::from_secs(10), "{:?}", started.elapsed());
}

/// Bulk calls that touch the same keys in different orders don't fail each other.
#[tokio::test(flavor = "multi_thread")]
async fn revoking_and_importing_at_once() {
    let server = server!();
    let env = Arc::new(Env::new(&server).await);
    let ids: Vec<String> = (0..300).map(|i| format!("FLK{i:017}")).collect();
    let calls = (0..24).map(|i| {
        let (env, mut ids) = (env.clone(), ids.clone());
        tokio::spawn(async move {
            rand::seq::SliceRandom::shuffle(&mut ids[..], &mut rand::thread_rng());
            match i % 3 {
                0 => env.ok("POST", "/v1/keys/revoke", json!({"access_key_ids": ids})).await,
                1 => {
                    let keys: Vec<Value> = ids.iter().map(|id| json!({"access_key_id": id, "tenant": ORG, "principal": ME, "read_only": false, "created_at": 1, "expires_at": null})).collect();
                    env.ok("POST", "/v1/keys/import", json!({"keys": keys})).await
                }
                _ => env.put(i + 2, |s| s["keys"] = json!([])).await,
            }
        })
    });
    for call in calls.collect::<Vec<_>>() {
        call.await.unwrap();
    }
    assert_eq!(env.one::<i64>("SELECT count(*) FROM keys WHERE revoked_at IS NOT NULL").await, 300);
}

// ---------------------------------------------------------------------- the directory

#[tokio::test(flavor = "multi_thread")]
async fn who_may_do_what() {
    let server = server!();
    let env = Env::new(&server).await;
    let (directory, _bus) = env.directory(Limits::default(), None).await;
    let key = env.issue().await;
    assert_eq!(code(&directory, &key).await, "ok");
    assert_eq!(code(&directory, &(key.0.clone(), "wrong".into())).await, "SignatureDoesNotMatch");
    assert_eq!(code(&directory, &("FLKNOPE".into(), key.1.clone())).await, "InvalidAccessKeyId");
    // Each change is heard of at once.
    let told = async |expected: &str| until(expected, async || code(&directory, &key).await == expected).await;
    env.sql("UPDATE keys SET created_at = now() - interval '1 hour'").await;
    env.sql(&format!("SELECT pg_notify('flock_s3', 'key:{}')", key.0)).await;
    env.put(2, |s| s["key_max_ttl"] = json!(3000)).await;
    told("ExpiredToken").await;
    env.put(3, |s| s["principals"] = json!([])).await;
    told("AccessDenied").await;
    env.put(4, |s| s["deleted"] = json!(true)).await;
    told("InvalidAccessKeyId").await;
    env.put(5, |_| {}).await;
    told("ok").await;
    env.ok("POST", "/v1/keys/revoke", json!({"access_key_ids": [key.0]})).await;
    told("InvalidAccessKeyId").await;
    directory.sweep(unix_now());
    assert_eq!(directory.cached_entries(), 1); // the tenant
}

#[tokio::test(flavor = "multi_thread")]
async fn one_lookup_for_many_requests() {
    let server = server!();
    let env = Env::new(&server).await;
    let (directory, _bus) = env.directory(Limits::default(), None).await;
    let key = env.issue().await;
    let requests: Vec<_> = (0..2000)
        .map(|_| {
            let (directory, key) = (directory.clone(), key.clone());
            tokio::spawn(async move { code(&directory, &key).await })
        })
        .collect();
    for request in requests {
        assert_eq!(request.await.unwrap(), "ok");
    }
    // The key and its tenant.
    assert_eq!(directory.counters.lookups.load(SeqCst), 2);
}

#[tokio::test(flavor = "multi_thread")]
async fn lookups_are_capped() {
    let server = server!();
    let env = Env::new(&server).await;
    let keys: Vec<Value> = (0..2000)
        .map(|i| json!({"access_key_id": format!("FLK{i:017}"), "tenant": ORG, "principal": ME, "read_only": false, "created_at": 1, "expires_at": null}))
        .collect();
    env.ok("POST", "/v1/keys/import", json!({"keys": keys})).await;
    let limits = Limits { lookups: 4, ..Default::default() };
    let (directory, _bus) = env.directory(limits, None).await;
    let burst = |directory: &Arc<Directory>, n: usize| -> Vec<_> {
        (0..n)
            .map(|i| {
                let id = format!("FLK{i:017}");
                let key = (id.clone(), flock_s3_proxy::directory::secret_for(b"s", &id));
                let directory = directory.clone();
                tokio::spawn(async move { code(&directory, &key).await })
            })
            .collect()
    };
    let requests = burst(&directory, 2000);
    let mut most = 0;
    while requests.iter().any(|r| !r.is_finished()) {
        let active = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND query LIKE '%revoked_at IS NULL' AND state = 'active'";
        most = most.max(env.one::<i64>(active).await);
    }
    for request in requests {
        assert_eq!(request.await.unwrap(), "ok");
    }
    assert!(most <= 4, "{most}");

    // With the database too slow for them, the rest are told to slow down, soon.
    let limits = Limits {
        lookups: 4,
        lookup_wait: Duration::from_millis(200),
        query: Duration::from_secs(30),
        ..Default::default()
    };
    let (directory, _bus) = env.directory(limits, None).await;
    let mut client = env.pool.get().await.unwrap();
    let lock = client.transaction().await.unwrap();
    lock.batch_execute("LOCK TABLE keys").await.unwrap();
    let requests = burst(&directory, 100);
    until("the rest are refused", async || requests.iter().filter(|r| r.is_finished()).count() == 96).await;
    lock.rollback().await.unwrap();
    let mut answers = Vec::new();
    for request in requests {
        answers.push(request.await.unwrap());
    }
    assert_eq!(answers.iter().filter(|a| *a == "busy").count(), 96);
    assert_eq!(answers.iter().filter(|a| *a == "ok").count(), 4);
    assert_eq!(directory.counters.refused.load(SeqCst), 96);
}

/// A key revoked while it's being looked up: the answer from before isn't kept, nor used.
#[tokio::test(flavor = "multi_thread")]
async fn a_notification_during_a_lookup() {
    let server = server!();
    let env = Env::new(&server).await;
    // A slow network gives the revocation time to overtake the answer.
    let wire = Wire::new(&env.url).await;
    let limits = Limits { query: Duration::from_secs(20), young: Duration::ZERO, ..Default::default() };
    let directory = Directory::new(db::pool(&wire.url(&env.url), 4).unwrap(), limits);
    assert!(directory.check_ready().await.unwrap());
    let bus = Bus::new(env.url.clone(), directory.clone(), true); // not through the wire
    bus.start().await;
    let key = env.issue().await;
    for _ in 0..5 {
        env.sql("UPDATE keys SET revoked_at = NULL").await;
        directory.changed(&format!("key:{}", key.0));
        let lookups = directory.counters.lookups.load(SeqCst);
        wire.set(SILENT);
        let request = {
            let (directory, key) = (directory.clone(), key.clone());
            tokio::spawn(async move { code(&directory, &key).await })
        };
        until("the lookup", async || directory.counters.lookups.load(SeqCst) > lookups).await;
        bus.log.as_ref().unwrap().lock().clear();
        env.ok("POST", "/v1/keys/revoke", json!({"access_key_ids": [key.0]})).await;
        until("the notification", async || !bus.log.as_ref().unwrap().lock().is_empty()).await;
        wire.set(OPEN);
        assert_eq!(request.await.unwrap(), "InvalidAccessKeyId");
        assert_eq!(directory.counters.lookups.load(SeqCst), lookups + 2); // the first one didn't count
        assert_eq!(code(&directory, &key).await, "InvalidAccessKeyId");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn an_outage() {
    let server = server!();
    for mode in [REFUSING, SILENT] {
        let env = Env::new(&server).await;
        let wire = Wire::new(&env.url).await;
        let limits = Limits {
            fresh_deaf: Duration::from_millis(100),
            stale: Duration::from_millis(4000),
            query: Duration::from_millis(300),
            probe: Duration::from_millis(200),
            ..Default::default()
        };
        let (directory, _bus) = env.directory(limits, Some(&wire)).await;
        let (known, unknown, revoked) = (env.issue().await, env.issue().await, env.issue().await);
        assert_eq!(code(&directory, &known).await, "ok");
        assert_eq!(code(&directory, &revoked).await, "ok");
        let confirmed = Instant::now();
        wire.set(mode);
        if mode == SILENT {
            directory.deaf(); // sooner than the bus finds out: a_silent_network_is_noticed
        }
        until("deaf", async || !directory.is_listening()).await;
        // Revoked behind the outage: it can't be known until the end of it.
        env.ok("POST", "/v1/keys/revoke", json!({"access_key_ids": [revoked.0]})).await;
        tokio::time::sleep(Duration::from_millis(150)).await;
        for _ in 0..20 {
            let started = Instant::now();
            assert_eq!(code(&directory, &known).await, "ok");
            assert!(started.elapsed() < Duration::from_millis(700));
        }
        assert_eq!(code(&directory, &revoked).await, "ok");
        assert!(directory.counters.stale.load(SeqCst) >= 20);
        assert_eq!(code(&directory, &unknown).await, "unavailable");
        // What a tenant lacks can't be confirmed either.
        let mut caller = auth(&directory, &known).await.unwrap();
        let found = directory.find(&mut caller, |t| t.bucket("new").cloned()).await;
        assert!(matches!(found, Err(Failure::Unavailable(_))), "{found:?}");
        // An explicit revocation counts at once, and can't be undone by the outage.
        directory.changed(&format!("key:{}", known.0));
        assert_eq!(code(&directory, &known).await, "unavailable");
        assert_eq!(code(&directory, &revoked).await, "ok");
        // The database answers again: no more of that.
        wire.set(OPEN);
        until("the revocation", async || code(&directory, &revoked).await == "InvalidAccessKeyId").await;
        until("the known key", async || code(&directory, &known).await == "ok").await;
        assert!(confirmed.elapsed() < Duration::from_secs(4), "too slow to test this");
        let confirmed = Instant::now();
        // Until it's been too long.
        wire.set(mode);
        until("too long", async || code(&directory, &known).await == "unavailable").await;
        assert!((3500..5500).contains(&confirmed.elapsed().as_millis()), "{:?}", confirmed.elapsed());
        directory.sweep(unix_now());
        assert_eq!(directory.cached_entries(), 0);
    }
}

/// The database answering with an error isn't an outage.
#[tokio::test(flavor = "multi_thread")]
async fn an_error_is_no_outage() {
    let server = server!();
    let env = Env::new(&server).await;
    let limits = Limits { fresh: Duration::ZERO, ..Default::default() };
    let (directory, _bus) = env.directory(limits, None).await;
    let key = env.issue().await;
    assert_eq!(code(&directory, &key).await, "ok");
    env.sql("ALTER TABLE keys RENAME TO elsewhere").await;
    assert!(code(&directory, &key).await.contains("Internal"));
    assert_eq!(directory.counters.stale.load(SeqCst), 0);
}

#[tokio::test(flavor = "multi_thread")]
async fn reconnecting_checks_everything_again() {
    let server = server!();
    let env = Env::new(&server).await;
    let (directory, bus) = env.directory(Limits { young: Duration::ZERO, ..Default::default() }, None).await;
    let key = env.issue().await;
    let missed = env.issue().await;
    assert_eq!(code(&directory, &key).await, "ok");
    assert_eq!(code(&directory, &missed).await, "ok");
    let before = directory.counters.lookups.load(SeqCst);
    // Revoked without a word, as if the notification was missed.
    env.sql(&format!("UPDATE keys SET revoked_at = now() WHERE access_key_id = '{}'", missed.0)).await;
    assert_eq!(code(&directory, &missed).await, "ok");
    env.sql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND query LIKE 'LISTEN%'").await;
    until("deaf", async || !directory.is_listening()).await;
    until("listening", async || directory.is_listening()).await;
    assert_eq!(directory.cached_entries(), 3);
    assert_eq!(code(&directory, &missed).await, "InvalidAccessKeyId");
    assert_eq!(code(&directory, &key).await, "ok");
    assert_eq!(directory.counters.lookups.load(SeqCst), before + 3);
    drop(bus);
}

/// What was just created works on the first request, and refusals don't hammer the database.
#[tokio::test(flavor = "multi_thread")]
async fn a_new_bucket_works_at_once() {
    let server = server!();
    let env = Env::new(&server).await;
    let directory = Directory::new(db::pool(&env.url, 16).unwrap(), Limits::default());
    assert!(directory.check_ready().await.unwrap());
    let listening = Bus::new(env.url.clone(), directory.clone(), true).start().await;
    let key = env.issue().await;
    let has = async |bucket: &str| {
        let mut caller = auth(&directory, &key).await.unwrap();
        directory.find(&mut caller, |t| t.bucket(bucket).cloned()).await.unwrap().is_some()
    };
    assert!(has("b").await && has("other").await);
    for i in 0..30 {
        // Refused just before, so the tenant was read a moment ago.
        assert!(!has("new").await);
        env.put(i + 2, |s| s["buckets"][0]["name"] = json!("new")).await;
        assert!(has("new").await, "{i}");
        env.put(i + 100, |_| {}).await;
        until("gone", async || !has("new").await).await;
        env.sql(&format!("UPDATE tenants SET version = {}", i + 2)).await;
    }
    until("quiet", async || has("b").await).await;
    let before = directory.counters.lookups.load(SeqCst);
    let started = Instant::now();
    while started.elapsed() < Duration::from_millis(900) {
        let asks = (0..50).map(|_| has("new"));
        assert!(futures_util::future::join_all(asks).await.iter().all(|found| !found));
    }
    assert!(directory.counters.lookups.load(SeqCst) - before <= 2);

    // Without notifications too, if up to a second later.
    listening.abort();
    let _ = listening.await;
    directory.deaf();
    assert!(!has("new").await);
    let before = directory.counters.invalidations.load(SeqCst);
    env.put(1000, |s| s["buckets"][0]["name"] = json!("new")).await;
    assert!(has("new").await);
    assert_eq!(directory.counters.invalidations.load(SeqCst), before);
}

/// Nothing closes the connection: the keepalive has to miss its answer.
#[tokio::test(flavor = "multi_thread")]
async fn a_silent_network_is_noticed() {
    let server = server!();
    let env = Env::new(&server).await;
    let wire = Wire::new(&env.url).await;
    let (directory, _bus) = env.directory(Limits::default(), Some(&wire)).await;
    wire.set(SILENT);
    let started = Instant::now();
    while directory.is_listening() {
        assert!(started.elapsed() < Duration::from_secs(15), "never");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    wire.set(OPEN);
    until("listening again", async || directory.is_listening()).await;
}

/// A tenant read again during a request may no longer let its caller in.
#[tokio::test(flavor = "multi_thread")]
async fn a_caller_is_checked_again_with_a_newer_tenant() {
    let server = server!();
    let env = Env::new(&server).await;
    // Nobody listens: the test says when something changed.
    let limits = Limits { reread: Duration::ZERO, ..Default::default() };
    let directory = Directory::new(db::pool(&env.url, 16).unwrap(), limits);
    assert!(directory.check_ready().await.unwrap());
    let key = env.issue().await;
    env.sql("UPDATE keys SET created_at = now() - interval '1 hour'").await;
    type Change = fn(&mut Value);
    let changes: [(&str, Change); 3] = [
        ("AccessDenied", |s| s["principals"] = json!([])),
        ("ExpiredToken", |s| s["key_max_ttl"] = json!(60)),
        ("ok", |_| {}),
    ];
    for (i, (expected, change)) in changes.into_iter().enumerate() {
        let version = 10 * i as i64 + 10;
        env.put(version, |_| {}).await;
        directory.changed(&format!("tenant:{ORG}"));
        assert_eq!(code(&directory, &key).await, "ok");
        // From memory, so read before this request came.
        let mut caller = auth(&directory, &key).await.unwrap();
        env.put(version + 1, |s| {
            s["buckets"][0]["name"] = json!("new");
            change(s);
        })
        .await;
        // Not from the tenant it already has, but from the one with the bucket.
        directory.changed(&format!("tenant:{ORG}"));
        match directory.find(&mut caller, |t| t.bucket("new").cloned()).await {
            Ok(Some(_)) => assert_eq!(expected, "ok"),
            Err(Failure::S3(e)) => assert_eq!(e.code, expected),
            other => panic!("{expected}: {other:?}"),
        }
    }
}

/// Anyone can send ids of keys that don't exist: those lookups leave room for the others.
#[tokio::test(flavor = "multi_thread")]
async fn wrong_signatures_hold_up_nobody() {
    let server = server!();
    let env = Env::new(&server).await;
    let (directory, _bus) = env.directory(Limits { query: Duration::from_secs(30), ..Default::default() }, None).await;
    let key = env.issue().await;
    let forged = |i: usize| (format!("FLK{i:017}"), "x".repeat(43));
    assert_eq!(code(&directory, &forged(0)).await, "InvalidAccessKeyId");
    assert_eq!(code(&directory, &(key.0.clone(), "x".repeat(43))).await, "SignatureDoesNotMatch");
    directory.changed(&format!("key:{}", key.0));

    let mut client = env.pool.get().await.unwrap();
    let lock = client.transaction().await.unwrap();
    lock.batch_execute("LOCK TABLE keys").await.unwrap();
    let before = directory.counters.lookups.load(SeqCst);
    let flood: Vec<_> = (1..=200)
        .map(|i| {
            let (directory, forged) = (directory.clone(), forged(i));
            tokio::spawn(async move { code(&directory, &forged).await })
        })
        .collect();
    until("the flood is refused", async || flood.iter().filter(|r| r.is_finished()).count() == 197).await;
    assert_eq!(directory.counters.lookups.load(SeqCst) - before, 3);
    // Hanging up makes no room for more.
    for request in flood {
        request.abort();
        let _ = request.await;
    }
    for i in 201..=250 {
        assert_eq!(code(&directory, &forged(i)).await, "SignatureDoesNotMatch");
    }
    assert_eq!(directory.counters.lookups.load(SeqCst) - before, 3);
    let honest = tokio::spawn({
        let (directory, key) = (directory.clone(), key.clone());
        async move { code(&directory, &key).await }
    });
    until("its lookup", async || directory.counters.lookups.load(SeqCst) - before == 4).await;
    lock.rollback().await.unwrap();
    assert_eq!(honest.await.unwrap(), "ok");
    assert_eq!(directory.counters.refused.load(SeqCst), 0);
}

/// A lookup from before the reconnect may have missed a change: nobody uses its answer.
#[tokio::test(flavor = "multi_thread")]
async fn a_reconnect_during_a_lookup() {
    let server = server!();
    let env = Env::new(&server).await;
    let limits = Limits { query: Duration::from_secs(30), ..Default::default() };
    let (directory, _bus) = env.directory(limits, None).await;
    let key = env.issue().await;
    let mut client = env.pool.get().await.unwrap();
    let lock = client.transaction().await.unwrap();
    lock.batch_execute("LOCK TABLE keys").await.unwrap();
    let before = directory.counters.lookups.load(SeqCst);
    let ask = || {
        let (directory, key) = (directory.clone(), key.clone());
        tokio::spawn(async move { code(&directory, &key).await })
    };
    let first = ask();
    until("a lookup", async || directory.counters.lookups.load(SeqCst) - before == 1).await;
    directory.deaf();
    directory.listening();
    let second = ask();
    until("another", async || directory.counters.lookups.load(SeqCst) - before == 2).await;
    lock.rollback().await.unwrap();
    assert_eq!(first.await.unwrap(), "ok");
    assert_eq!(second.await.unwrap(), "ok");
}

#[tokio::test(flavor = "multi_thread")]
async fn last_used_is_written_together() {
    let server = server!();
    let env = Env::new(&server).await;
    let wire = Wire::new(&env.url).await;
    let (directory, _bus) = env.directory(Limits::default(), Some(&wire)).await;
    let key = env.issue().await;
    let used = async || {
        let keys = env.ok("POST", "/v1/keys/usage", json!({"access_key_ids": [key.0, "FLKNOPE"]})).await;
        assert_eq!(keys["usage"]["FLKNOPE"], json!(null));
        let grants = env.ok("POST", "/v1/grants/usage", json!({"tenant": ORG, "ids": ["g1"]})).await;
        (keys["usage"][&key.0].as_f64(), grants["usage"]["g1"].as_f64())
    };
    let now = unix_now();
    assert_eq!(code(&directory, &key).await, "ok");
    directory.used_grants(ORG, vec!["g1".into(), "gone".into()], now);
    assert_eq!(used().await, (None, None));
    // Kept when it can't be written.
    wire.set(REFUSING);
    tokio::time::sleep(Duration::from_millis(20)).await;
    assert!(directory.flush().await.is_err());
    wire.set(OPEN);
    directory.flush().await.unwrap();
    let (at_key, at_grant) = used().await;
    assert!((at_key.unwrap() - now).abs() < 5.0 && (at_grant.unwrap() - now).abs() < 0.001);
    // An older time, from another proxy, doesn't replace it.
    directory.used_grants(ORG, vec!["g1".into()], now - 50.0);
    directory.flush().await.unwrap();
    assert_eq!(used().await, (at_key, at_grant));
}

#[tokio::test(flavor = "multi_thread")]
async fn old_data_waits_for_flock_to_confirm_it_but_not_for_ever() {
    let server = server!();
    let env = Env::new(&server).await;
    env.sql("UPDATE settings SET ready_at = now() - interval '1 hour'").await;
    let patient = Directory::new(db::pool(&env.url, 4).unwrap(), Limits::default());
    assert!(!patient.check_ready().await.unwrap());
    env.ok("POST", "/v1/ready", json!(null)).await;
    assert!(patient.check_ready().await.unwrap());

    env.sql("UPDATE settings SET ready_at = now() - interval '1 hour'").await;
    assert!(patient.check_ready().await.unwrap(), "ready is for good");
    let limits = Limits { confirm_wait: Duration::from_millis(100), ..Default::default() };
    let hasty = Directory::new(db::pool(&env.url, 4).unwrap(), limits);
    assert!(!hasty.check_ready().await.unwrap());
    until("served unconfirmed", async || hasty.check_ready().await.unwrap()).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_young_proxy_looks_again_for_an_unknown_key() {
    let server = server!();
    let env = Env::new(&server).await;
    let key = env.issue().await;
    // As a key of the release before, on its way.
    env.sql("CREATE TABLE later AS SELECT * FROM keys; DELETE FROM keys").await;
    let arrive = async || {
        tokio::time::sleep(Duration::from_millis(30)).await;
        env.sql("INSERT INTO keys SELECT * FROM later").await;
    };
    let (young, _bus) = env.directory(Limits::default(), None).await;
    assert_eq!(tokio::join!(code(&young, &key), arrive()).0, "ok");
    env.sql("DELETE FROM keys").await;
    let (old, _bus) = env.directory(Limits { young: Duration::ZERO, ..Default::default() }, None).await;
    assert_eq!(tokio::join!(code(&old, &key), arrive()).0, "InvalidAccessKeyId");
}
