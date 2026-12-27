//! The binary as it's deployed: `admin` and the proxy as two processes, on a real PostgreSQL
//! (`FLOCK_S3_TEST_DATABASE_URL`, as in `db.rs`) and in front of an S3 server that says yes.

use std::convert::Infallible;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

use flock_s3_proxy::db;
use flock_s3_proxy::sigv4::{Signer, UNSIGNED_PAYLOAD};
use http_body_util::{BodyExt, Full};
use hyper::service::service_fn;
use hyper_util::rt::TokioIo;
use opentelemetry_proto::tonic::collector::metrics::v1::ExportMetricsServiceRequest;
use opentelemetry_proto::tonic::collector::trace::v1::ExportTraceServiceRequest;
use opentelemetry_proto::tonic::metrics::v1::ResourceMetrics;
use opentelemetry_proto::tonic::trace::v1::Span;
use parking_lot::Mutex;
use prost::Message;
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

const BINARY: &str = env!("CARGO_BIN_EXE_flock-s3-proxy");
const ULID: &str = "01JD3KQ8000000000000000000";

/// A process that ends with the test.
struct Process(Child);

impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port()
}

fn start(args: &[&str], env: &[(&str, String)]) -> Process {
    start_to(args, env, Stdio::inherit())
}

fn start_to(args: &[&str], env: &[(&str, String)], out: Stdio) -> Process {
    let mut command = Command::new(BINARY);
    command.args(args).env_clear().env("FLOCK_S3_HOST", "127.0.0.1").envs(env.iter().map(|(k, v)| (k, v)));
    Process(command.stdout(out).spawn().unwrap())
}

fn healthy(args: &[&str], name: &str, port: u16) -> bool {
    let mut command = Command::new(BINARY);
    command.arg("healthcheck").args(args).env_clear().env(name, port.to_string());
    command.status().unwrap().success()
}

async fn until(what: &str, mut check: impl AsyncFnMut() -> bool) {
    let started = Instant::now();
    while !check().await {
        assert!(started.elapsed() < Duration::from_secs(20), "never: {what}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

type Seen = Arc<Mutex<Vec<(String, String, Option<String>)>>>;

/// An S3 server that answers everything with 200, except 404 for keys named `missing`, and notes the
/// method, path and copy source.
async fn upstream() -> (String, Seen) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let seen = Seen::default();
    let log = seen.clone();
    tokio::spawn(async move {
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            let log = log.clone();
            let service = service_fn(move |request: http::Request<hyper::body::Incoming>| {
                let source = request.headers().get("x-amz-copy-source").map(|v| v.to_str().unwrap().to_owned());
                log.lock().push((request.method().to_string(), request.uri().to_string(), source));
                let missing = request.uri().path().ends_with("/missing");
                async move {
                    let mut response = http::Response::new(Full::new(bytes::Bytes::from("<Result/>")));
                    if missing {
                        *response.status_mut() = http::StatusCode::NOT_FOUND;
                    }
                    Ok::<_, Infallible>(response)
                }
            });
            tokio::spawn(hyper::server::conn::http1::Builder::new().serve_connection(TokioIo::new(stream), service));
        }
    });
    (url, seen)
}

struct Client {
    http: reqwest::Client,
    host: String,
    signer: Signer,
}

impl Client {
    fn new(port: u16, key: &Value) -> Self {
        let part = |name: &str| key[name].as_str().unwrap().to_owned();
        let signer = Signer::new(part("access_key_id"), part("secret_access_key"), "us-east-1".into());
        Self { http: reqwest::Client::new(), host: format!("127.0.0.1:{port}"), signer }
    }

    /// The whole answer to a request for `path` with its dots, which HTTP clients resolve.
    async fn send_as_is(&self, method: &str, path: &str) -> String {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
        let mut request = format!("{method} {path} HTTP/1.1\r\nconnection: close\r\n");
        let headers = self.signer.sign(method, &self.host, path, &[], vec![], UNSIGNED_PAYLOAD, now);
        if !headers.iter().any(|(name, _)| name == "host") {
            request += &format!("host: {}\r\n", self.host);
        }
        for (name, value) in headers {
            request += &format!("{name}: {value}\r\n");
        }
        let mut stream = tokio::net::TcpStream::connect(&self.host).await.unwrap();
        stream.write_all(format!("{request}\r\n").as_bytes()).await.unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).await.unwrap();
        answer
    }

    /// The status, and the error's code and message ("" for none).
    async fn send(&self, method: &str, path: &str, query: &[(&str, &str)], copy: Option<&str>) -> (u16, String) {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
        let params: Vec<(String, String)> = query.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        let headers = copy.map(|source| ("x-amz-copy-source".to_owned(), source.to_owned())).into_iter().collect();
        let headers = self.signer.sign(method, &self.host, path, &params, headers, UNSIGNED_PAYLOAD, now);
        let query: Vec<String> = query.iter().map(|(k, v)| format!("{k}={v}")).collect();
        let url = format!("http://{}{path}?{}", self.host, query.join("&"));
        let mut request = self.http.request(method.parse().unwrap(), url).body("");
        for (name, value) in headers {
            request = request.header(name, value);
        }
        let response = request.header("content-length", "0").send().await.unwrap();
        let status = response.status().as_u16();
        let body = response.text().await.unwrap();
        let part = |tag: &str| {
            let rest = body.split_once(&format!("<{tag}>"))?.1;
            Some(rest.split_once("</")?.0.replace("&#39;", "'").replace("&apos;", "'"))
        };
        let error = part("Code").map(|code| format!("{code}: {}", part("Message").unwrap_or_default()));
        (status, error.unwrap_or_default())
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn both_processes() {
    let Some(server) = std::env::var("FLOCK_S3_TEST_DATABASE_URL").ok().filter(|url| !url.is_empty()) else {
        eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
        return;
    };
    let name = format!("t{:016x}", rand::random::<u64>());
    let mut url = reqwest::Url::parse(&server).unwrap();
    url.set_path(&name);
    let owner = db::pool(&server, 1).unwrap();
    owner.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();

    let (upstream, seen) = upstream().await;
    let (port, admin_port) = (free_port(), free_port());
    let database = ("FLOCK_S3_DATABASE_URL", url.to_string());
    let _admin = start(
        &["admin"],
        &[database.clone(), ("FLOCK_S3_ADMIN_TOKEN", "token".into()), ("FLOCK_S3_ADMIN_PORT", admin_port.to_string())],
    );
    let mut proxy = start(
        &[],
        &[
            database,
            ("FLOCK_S3_PORT", port.to_string()),
            ("FLOCK_S3_UPSTREAM_ENDPOINT", upstream),
            ("FLOCK_S3_UPSTREAM_ACCESS_KEY_ID", "global".into()),
            ("FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY", "secret".into()),
            ("FLOCK_S3_TEST_HOOKS", "true".into()),
        ],
    );
    until("a healthy admin API", async || healthy(&["--admin"], "FLOCK_S3_ADMIN_PORT", admin_port)).await;
    let http = reqwest::Client::new();
    let admin = async |method: &str, path: &str, body: Value| -> Value {
        let url = format!("http://127.0.0.1:{admin_port}/v1/{path}");
        let request = http.request(method.parse().unwrap(), url).bearer_auth("token").body(body.to_string());
        let response = request.send().await.unwrap();
        assert!(response.status().is_success(), "{method} {path}: {}", response.status());
        serde_json::from_str(&response.text().await.unwrap()).unwrap()
    };
    let state = |version: i64, project: i64, models: &str| {
        json!({
            "tenant": "org:1", "version": version, "deleted": false, "key_max_ttl": null, "principals": ["u7", "u8"],
            "buckets": [
                {"name": "flock-models", "upstream_name": "1-models", "alias": null, "created_at": 1,
                 "guards": [{"prefix": "", "allow_delete": false, "message": "use push"}]},
                {"name": "flock-datasets", "upstream_name": "1-datasets", "alias": "1-datasets", "created_at": 1,
                 "guards": [{"prefix": "-projects/", "allow_delete": true, "message": "{folder}/ isn't a project"}]},
            ],
            "grants": [
                {"id": "upload", "principal": "u7", "bucket": "flock-models", "prefix": models},
                {"id": "project", "principal": null, "bucket": "flock-datasets", "prefix": format!("-projects/{project}/")},
            ],
        })
    };
    let folder = format!("m/u/{ULID}/");
    admin("PUT", "key-secret", json!({"secret": "s"})).await;
    admin("PUT", "tenant", state(1, 5, &folder)).await;
    let request = |principal: &str| json!({"tenant": "org:1", "principal": principal, "name": "", "read_only": false, "expires_at": null});
    let key = admin("POST", "keys", request("u7")).await;
    let other = admin("POST", "keys", request("u8")).await;
    let (client, other) = (Client::new(port, &key), Client::new(port, &other));

    // Not before the first fill is complete.
    let healthz = async || match http.get(format!("http://127.0.0.1:{port}/healthz")).send().await {
        Ok(response) => response.status().as_u16(),
        Err(_) => 0,
    };
    until("the proxy", async || healthz().await == 503).await;
    assert!(!healthy(&[], "FLOCK_S3_PORT", port));
    assert_eq!(client.send("GET", "/flock-models/x", &[], None).await.0, 503);
    admin("POST", "ready", json!(null)).await;
    until("readiness", async || healthy(&[], "FLOCK_S3_PORT", port)).await;

    let ok = (200, String::new());
    let refused = |message: &str| (403, format!("AccessDenied: {message}"));
    let mine = format!("/flock-models/{folder}x");
    let (upload, new) = ([("uploadId", "1")], [("uploads", "")]);
    let part = [("partNumber", "1"), ("uploadId", "1")];

    // Into an upload's folder: every upload call, by its user only, and nothing else.
    for (method, query) in [("PUT", &[][..]), ("POST", &new), ("PUT", &part), ("POST", &upload), ("DELETE", &upload)] {
        assert_eq!(client.send(method, &mine, query, None).await, ok, "{method} {query:?}");
        assert_eq!(other.send(method, &mine, query, None).await, refused("use push"), "{method} {query:?}");
        let outside = client.send(method, "/flock-models/m/x", query, None).await;
        assert_eq!(outside, refused("use push"), "{method} {query:?}");
    }
    assert_eq!(client.send("DELETE", &mine, &[], None).await, refused("use push"));
    assert_eq!(client.send("POST", "/flock-models", &[("delete", "")], None).await, refused("use push"));
    assert_eq!(client.send("PUT", &mine, &[], Some("/flock-datasets/a")).await, refused("use push"));
    assert_eq!(client.send("PUT", &mine, &part, Some("/flock-datasets/a")).await, refused("use push"));
    assert_eq!(client.send("GET", "/flock-models/m/x", &[], None).await, ok);

    // Projects: by anyone in the tenant, copies too. Deletes go through.
    let no = refused("-projects/6/ isn't a project");
    for (method, query, copy) in [
        ("PUT", &[][..], None),
        ("PUT", &part, None),
        ("POST", &new, None),
        ("POST", &upload, None),
        ("PUT", &[], Some("/flock-models/m/x")),
        ("PUT", &part, Some("/1-datasets/a")),
    ] {
        assert_eq!(other.send(method, "/flock-datasets/-projects/5/x", query, copy).await, ok, "{method} {query:?}");
        assert_eq!(other.send(method, "/flock-datasets/-projects/6/x", query, copy).await, no, "{method} {query:?}");
        // By its alias, and with the slashes encoded.
        assert_eq!(other.send(method, "/1-datasets/-projects%2F6%2Fx", query, copy).await, no, "{method} {query:?}");
    }
    // Dots that a URL parser would resolve into another key, also as part of a copy.
    let before = seen.lock().len();
    for key in ["-projects/5/../6/x", "-projects/5/%2E%2E/6/x", "a/./b", "..", ".", "a/.."] {
        for method in ["GET", "HEAD", "PUT", "DELETE"] {
            let answer = other.send_as_is(method, &format!("/flock-datasets/{key}")).await;
            assert!(answer.starts_with("HTTP/1.1 400"), "{method} {key}: {answer}");
            assert!(method == "HEAD" || answer.contains("<Code>InvalidArgument</Code>"), "{method} {key}: {answer}");
        }
        let from = format!("/flock-datasets/{key}");
        assert_eq!(other.send("PUT", "/flock-datasets/copy", &[], Some(&from)).await.0, 400, "{key}");
    }
    assert_eq!(seen.lock().len(), before);
    for key in ["a/...", "a..b", ".a/b.", "-projects/5/%252E%252E/6/x"] {
        assert_eq!(other.send("GET", &format!("/flock-datasets/{key}"), &[], None).await, ok, "{key}");
    }
    assert_eq!(client.send("DELETE", "/flock-datasets/-projects/6/x", &[], None).await, ok);
    assert_eq!(client.send("DELETE", "/flock-datasets/-projects/6/x", &upload, None).await, ok);
    assert_eq!(client.send("POST", "/flock-datasets", &[("delete", "")], None).await, ok);
    assert_eq!(client.send("PUT", "/flock-datasets/-projectsx/6/x", &[], None).await, ok);

    // Copies name the upstream's buckets, and only from the tenant's own.
    seen.lock().clear();
    assert_eq!(client.send("PUT", "/1-datasets/x", &[], Some("/flock-models/m/x")).await, ok);
    let copied = ("PUT".to_owned(), "/1-datasets/x".to_owned(), Some("/1-models/m/x".to_owned()));
    assert_eq!(*seen.lock(), [copied]);
    let nothing = (404, "NoSuchBucket: The specified bucket does not exist".to_owned());
    assert_eq!(client.send("PUT", "/flock-datasets/x", &[], Some("/2-models/m/x")).await, nothing);
    assert_eq!(client.send("GET", "/2-models/x", &[], None).await, nothing);

    // Changes apply to the next request.
    admin("PUT", "tenant", state(2, 6, "m/u/01JD3KQ8000000000000000001/")).await;
    assert_eq!(client.send("PUT", "/flock-datasets/-projects/6/x", &[], None).await, ok);
    until("the folder closes", async || client.send("PUT", &mine, &[], None).await == refused("use push")).await;

    // The hooks tests use.
    let hook = async |name: &str| {
        let response = http.get(format!("http://127.0.0.1:{port}/_flock/{name}")).send().await.unwrap();
        response.text().await.unwrap()
    };
    assert!(hook("notifications").await.contains(r#"["flock_s3","tenant:org:1"]"#));
    assert_eq!(hook("flush").await, "flushed");
    let usage = admin("POST", "grants/usage", json!({"tenant": "org:1", "ids": ["upload", "project"]})).await;
    assert!(usage["usage"]["upload"].is_f64() && usage["usage"]["project"].is_f64(), "{usage}");

    // What was used since is written on the way out.
    let ids = json!({"access_key_ids": [key["access_key_id"]]});
    let before = admin("POST", "keys/usage", ids.clone()).await;
    assert_eq!(client.send("GET", "/flock-models/x", &[], None).await, ok);
    // SAFETY: a signal to a child this test started and hasn't waited for.
    assert_eq!(unsafe { libc::kill(proxy.0.id() as i32, libc::SIGTERM) }, 0);
    drop(client);
    drop(other);
    drop(http);
    assert!(proxy.0.wait().unwrap().success());
    let http = reqwest::Client::new();
    let url = format!("http://127.0.0.1:{admin_port}/v1/keys/usage");
    let after = http.post(url).bearer_auth("token").body(ids.to_string()).send().await.unwrap().text().await.unwrap();
    assert_ne!(before, serde_json::from_str::<Value>(&after).unwrap());

    // Without settings it says what is missing.
    let missing: std::process::Output = Command::new(BINARY).env_clear().output().unwrap();
    assert_eq!(missing.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&missing.stderr).contains("FLOCK_S3_DATABASE_URL must be set"));
}

/// The server's URL as `user`, for the database `name`.
fn url_as(server: &str, user: &str, password: &str, name: &str) -> String {
    let mut url = reqwest::Url::parse(server).unwrap();
    url.set_username(user).unwrap();
    url.set_password(Some(password)).unwrap();
    url.set_path(name);
    url.to_string()
}

fn proxy_env(database: String, port: u16) -> Vec<(&'static str, String)> {
    vec![
        ("FLOCK_S3_DATABASE_URL", database),
        ("FLOCK_S3_PORT", port.to_string()),
        ("FLOCK_S3_UPSTREAM_ENDPOINT", "http://127.0.0.1:9".into()),
        ("FLOCK_S3_UPSTREAM_ACCESS_KEY_ID", "global".into()),
        ("FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY", "secret".into()),
    ]
}

/// The status and body of a request without a signature; status 0 if nothing listens.
async fn get(port: u16, path: &str) -> (u16, String) {
    match reqwest::get(format!("http://127.0.0.1:{port}{path}")).await {
        Ok(response) => (response.status().as_u16(), response.text().await.unwrap()),
        Err(_) => (0, String::new()),
    }
}

fn terminate(process: &mut Process) -> Duration {
    let started = Instant::now();
    // SAFETY: a signal to a child this test started and hasn't waited for.
    assert_eq!(unsafe { libc::kill(process.0.id() as i32, libc::SIGTERM) }, 0);
    assert!(process.0.wait().unwrap().success());
    started.elapsed()
}

/// The proxy outlives every reason its database isn't there yet, and says which, now and then
/// (047, section 5). Migrations of a later release don't bother it.
#[tokio::test(flavor = "multi_thread")]
async fn the_proxy_waits_for_its_database() {
    let Some(server) = std::env::var("FLOCK_S3_TEST_DATABASE_URL").ok().filter(|url| !url.is_empty()) else {
        eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
        return;
    };
    let name = format!("t{:016x}", rand::random::<u64>());
    let sql = async |database: &str, sql: &str| {
        let pool = db::pool(&url_as_owner(&server, database), 1).unwrap();
        pool.get().await.unwrap().batch_execute(sql).await.unwrap();
    };

    // Nothing listens at the database's address.
    let (port, nowhere) = (free_port(), free_port());
    let mut env = proxy_env(format!("postgresql://u:hunter2@127.0.0.1:{nowhere}/x"), port);
    env.push(("FLOCK_S3_DRAIN_SECONDS", "30".into()));
    let mut proxy = start(&[], &env);
    until("an answer", async || get(port, "/healthz").await.0 != 0).await;
    assert_eq!(get(port, "/healthz").await.0, 503);
    let (status, body) = get(port, "/bucket/key").await;
    assert!(status == 503 && body.contains("<Code>ServiceUnavailable</Code>"), "{status} {body}");
    // No client was sent here yet, so there's nothing to drain.
    assert!(terminate(&mut proxy) < Duration::from_secs(5));

    // No role, then another password, then no database, then no rights in it.
    let port = free_port();
    let log = std::env::temp_dir().join(format!("flock-s3-proxy-{name}.log"));
    let mut command = Command::new(BINARY);
    command.env_clear().env("FLOCK_S3_HOST", "127.0.0.1");
    command.envs(proxy_env(url_as(&server, &name, "hunter2", &name), port));
    let mut proxy = Process(command.stdout(std::fs::File::create(&log).unwrap()).spawn().unwrap());
    let logged = || std::fs::read_to_string(&log).unwrap();
    until("the reason in the log", async || logged().contains("the database isn't ready")).await;
    sql("", &format!("CREATE ROLE {name} LOGIN PASSWORD 'other'")).await;
    tokio::time::sleep(Duration::from_millis(500)).await;
    sql("", &format!("ALTER ROLE {name} PASSWORD 'hunter2'")).await;
    until("the next reason", async || logged().contains("does not exist")).await;
    sql("", &format!("CREATE DATABASE {name}")).await;
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert!(proxy.0.try_wait().unwrap().is_none());
    assert_eq!(get(port, "/healthz").await.0, 503);

    // Migrated by a later release, whose migrations this one doesn't know.
    let pool = db::pool(&url_as_owner(&server, &name), 1).unwrap();
    db::migrate(&pool).await.unwrap();
    sql(
        &name,
        &format!(
            "INSERT INTO migrations VALUES ('9999_later', now());
             ALTER TABLE keys ADD COLUMN later text; ALTER TABLE tenants ADD COLUMN later text;
             GRANT ALL ON ALL TABLES IN SCHEMA public TO {name}"
        ),
    )
    .await;
    until("the wait for Flock", async || logged().contains("waiting for Flock to fill the database")).await;
    assert_eq!(get(port, "/healthz").await.0, 503);
    sql(&name, "UPDATE settings SET key_secret = 's', ready_at = now()").await;
    until("readiness", async || get(port, "/healthz").await.0 == 200).await;
    assert_eq!(get(port, "/bucket/key").await.0, 403);

    let logged = logged();
    assert!(!logged.contains("hunter2"), "{logged}");
    // Dozens of attempts, and a line for some.
    assert!(logged.matches("the database isn't ready").count() <= 5, "{logged}");
    terminate(&mut proxy);
    let _ = std::fs::remove_file(&log);
}

fn url_as_owner(server: &str, database: &str) -> String {
    let mut url = reqwest::Url::parse(server).unwrap();
    if !database.is_empty() {
        url.set_path(database);
    }
    url.to_string()
}

/// `admin` and proxies may all migrate a new database at once.
#[tokio::test(flavor = "multi_thread")]
async fn everyone_may_migrate_at_once() {
    let Some(server) = std::env::var("FLOCK_S3_TEST_DATABASE_URL").ok().filter(|url| !url.is_empty()) else {
        eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
        return;
    };
    let name = format!("t{:016x}", rand::random::<u64>());
    let url = url_as_owner(&server, &name);
    let ports: Vec<u16> = (0..4).map(|_| free_port()).collect();
    let _proxies: Vec<Process> = ports.iter().map(|port| start(&[], &proxy_env(url.clone(), *port))).collect();
    let admin_port = free_port();
    let admin = [
        ("FLOCK_S3_DATABASE_URL", url.clone()),
        ("FLOCK_S3_ADMIN_TOKEN", "token".into()),
        ("FLOCK_S3_ADMIN_PORT", admin_port.to_string()),
    ];
    let mut process = start(&["admin"], &admin);
    // It waits too, and says so.
    until("an answer", async || get(admin_port, "/healthz").await.0 != 0).await;
    let (status, body) = get(admin_port, "/v1/status").await;
    assert!(status == 503 && body.contains("unavailable"), "{status} {body}");
    assert!(terminate(&mut process) < Duration::from_secs(5));
    let _admin = start(&["admin"], &admin);
    until("an answer", async || get(admin_port, "/healthz").await.0 == 503).await;
    let owner = db::pool(&server, 1).unwrap();
    owner.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();
    until("a healthy admin API", async || healthy(&["--admin"], "FLOCK_S3_ADMIN_PORT", admin_port)).await;
    let pool = db::pool(&url, 1).unwrap();
    let client = pool.get().await.unwrap();
    client.batch_execute("UPDATE settings SET key_secret = 's', ready_at = now()").await.unwrap();
    for port in ports {
        until("readiness", async || healthy(&[], "FLOCK_S3_PORT", port)).await;
    }
    let row = client.query_one("SELECT count(*) FROM migrations", &[]).await.unwrap();
    assert_eq!(row.get::<_, i64>(0), db::MIGRATIONS.len() as i64);
}

type Sent = Arc<Mutex<Vec<(String, Span)>>>;
type Measured = Arc<Mutex<Vec<ResourceMetrics>>>;

/// A collector: each span it's sent, with its service, and the metrics. It wants a header, as real ones do.
async fn collector() -> (String, Sent, Measured) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let sent = Sent::default();
    let measured = Measured::default();
    let (spans, metrics) = (sent.clone(), measured.clone());
    tokio::spawn(async move {
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            let (spans, metrics) = (spans.clone(), metrics.clone());
            let service = service_fn(move |request: http::Request<hyper::body::Incoming>| {
                let (spans, metrics) = (spans.clone(), metrics.clone());
                async move {
                    assert_eq!(request.headers()["x-token"], "abc");
                    let path = request.uri().path().to_owned();
                    let body = request.into_body().collect().await.unwrap().to_bytes();
                    if path == "/v1/metrics" {
                        metrics.lock().extend(ExportMetricsServiceRequest::decode(body).unwrap().resource_metrics);
                        return Ok::<_, Infallible>(http::Response::new(Full::new(bytes::Bytes::new())));
                    }
                    assert_eq!(path, "/v1/traces");
                    for batch in ExportTraceServiceRequest::decode(body).unwrap().resource_spans {
                        let attributes = batch.resource.unwrap().attributes;
                        let service = attributes.into_iter().find(|a| a.key == "service.name").unwrap().value;
                        let service = format!("{:?}", service.unwrap().value.unwrap());
                        let new = batch.scope_spans.into_iter().flat_map(|s| s.spans);
                        spans.lock().extend(new.map(|span| (service.clone(), span)));
                    }
                    Ok(http::Response::new(Full::new(bytes::Bytes::new())))
                }
            });
            tokio::spawn(hyper::server::conn::http1::Builder::new().serve_connection(TokioIo::new(stream), service));
        }
    });
    (url, sent, measured)
}

/// A collector that takes requests and never answers doesn't hold up the exit.
#[tokio::test(flavor = "multi_thread")]
async fn a_hanging_collector() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = free_port();
    let env = [
        ("FLOCK_S3_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none".to_owned()),
        ("FLOCK_S3_ADMIN_TOKEN", "admin-token".into()),
        ("FLOCK_S3_ADMIN_PORT", port.to_string()),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", format!("http://{}", listener.local_addr().unwrap())),
    ];
    let mut admin = start(&["admin"], &env);
    let url = format!("http://127.0.0.1:{port}/v1/keys");
    until("an answer to measure", async || reqwest::get(&url).await.is_ok()).await;
    let stopping = std::time::Instant::now();
    terminate(&mut admin);
    let took = stopping.elapsed();
    assert!(took < Duration::from_secs(8), "{took:?}");
}

/// Each send to the collector has a connection of its own: the collector may close an idle one just
/// as it's used again, and what was sent is lost.
#[tokio::test(flavor = "multi_thread")]
async fn a_connection_per_send() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let mut env = proxy_env("postgresql://nobody@127.0.0.1:1/none".into(), free_port());
    env.extend([
        ("OTEL_EXPORTER_OTLP_ENDPOINT", format!("http://{}", listener.local_addr().unwrap())),
        ("OTEL_METRIC_EXPORT_INTERVAL", "100".into()),
    ]);
    let requests: Arc<Mutex<Vec<usize>>> = Arc::default(); // of each connection
    let counts = requests.clone();
    tokio::spawn(async move {
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            let connection = counts.lock().len();
            counts.lock().push(0);
            let counts = counts.clone();
            let service = service_fn(move |request: http::Request<hyper::body::Incoming>| {
                let counts = counts.clone();
                async move {
                    request.into_body().collect().await.unwrap();
                    counts.lock()[connection] += 1;
                    Ok::<_, Infallible>(http::Response::new(Full::new(bytes::Bytes::new())))
                }
            });
            tokio::spawn(hyper::server::conn::http1::Builder::new().serve_connection(TokioIo::new(stream), service));
        }
    });
    let _proxy = start(&[], &env);
    until("several sends", async || requests.lock().iter().sum::<usize>() >= 5).await;
    let requests = requests.lock().clone();
    assert!(requests.iter().all(|&n| n <= 1), "{requests:?}");
}

/// What both processes log, trace (052) and measure (053), and that no secret is in it.
#[tokio::test(flavor = "multi_thread")]
async fn logs_and_spans() {
    let Some(server) = std::env::var("FLOCK_S3_TEST_DATABASE_URL").ok().filter(|url| !url.is_empty()) else {
        eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
        return;
    };
    let name = format!("t{:016x}", rand::random::<u64>());
    let owner = db::pool(&server, 1).unwrap();
    owner.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();
    let database = url_as_owner(&server, &name);
    let ((upstream, _), (endpoint, sent, measured)) = (upstream().await, collector().await);
    let (port, admin_port) = (free_port(), free_port());
    let otel = [
        ("FLOCK_LOG_LEVEL", "debug".to_owned()),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint),
        ("OTEL_EXPORTER_OTLP_HEADERS", "x-token=abc".into()),
        ("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "".into()),
        ("OTEL_SERVICE_NAME", "".into()),
        ("OTEL_TRACES_SAMPLER", "".into()),
    ];
    let logs = std::env::temp_dir().join(format!("flock-s3-proxy-{name}.log"));
    let out = || std::fs::File::options().create(true).append(true).open(&logs).unwrap().into();
    let mut env = proxy_env(database.clone(), port);
    env[2].1 = upstream;
    env[4].1 = "upstream-secret".into();
    env.extend(otel.clone());
    let mut proxy = start_to(&[], &env, out());
    let mut env = vec![("FLOCK_S3_DATABASE_URL", database), ("FLOCK_S3_ADMIN_TOKEN", "admin-token".into())];
    env.push(("FLOCK_S3_ADMIN_PORT", admin_port.to_string()));
    env.extend(otel);
    let mut admin_process = start_to(&["admin"], &env, out());
    until("a healthy admin API", async || healthy(&["--admin"], "FLOCK_S3_ADMIN_PORT", admin_port)).await;

    let http = reqwest::Client::new();
    let theirs = "0af7651916cd43dd8448eb211c80319c";
    let traceparent = format!("00-{theirs}-b7ad6b7169203331-01");
    let admin = async |method: &str, path: &str, body: Value| -> Value {
        let url = format!("http://127.0.0.1:{admin_port}/v1/{path}");
        let request = http.request(method.parse().unwrap(), url).bearer_auth("admin-token");
        let response = request.header("traceparent", &traceparent).body(body.to_string()).send().await.unwrap();
        serde_json::from_str(&response.text().await.unwrap()).unwrap()
    };
    admin("PUT", "key-secret", json!("key-secret")).await; // malformed: the error quotes it
    admin("PUT", "key-secret", json!({"secret": "key-secret"})).await;
    let tenant = json!({
        "tenant": "org:1", "version": 1, "key_max_ttl": null, "principals": ["u7"], "grants": [],
        "buckets": [{"name": "data", "upstream_name": "1-data", "created_at": 1}],
    });
    admin("PUT", "tenant", tenant).await;
    let key = json!({"tenant": "org:1", "principal": "u7", "name": "laptop", "read_only": false, "expires_at": null});
    let key = admin("POST", "keys", key).await;
    admin("POST", "ready", json!(null)).await;
    until("readiness", async || healthy(&[], "FLOCK_S3_PORT", port)).await;
    let client = Client::new(port, &key);
    assert_eq!(client.send("GET", "/data/my-object", &[], None).await.0, 200);
    let missing = client.send_as_is("HEAD", "/data/missing").await;
    assert!(missing.starts_with("HTTP/1.1 404") && missing.contains("x-amz-error-code: NotFound"), "{missing}");
    let signed = "X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=hunter2&X%2DAmz%2DSecurity-Token=hunter2";
    let url = format!("http://127.0.0.1:{port}/data/my-object?{signed}&Signature=hunter2");
    assert!(http.get(url).header("traceparent", &traceparent).send().await.unwrap().status().is_client_error());
    drop(client);
    drop(http);
    terminate(&mut proxy);
    terminate(&mut admin_process);

    let text = std::fs::read_to_string(&logs).unwrap();
    let _ = std::fs::remove_file(&logs);
    let lines: Vec<Value> = text.lines().map(|line| serde_json::from_str(line).expect(line)).collect();
    let line = |message: &str, field: &str, value: Value| {
        let mut found = lines.iter().filter(|line| line["message"] == message && line[field] == value);
        found.next().unwrap_or_else(|| panic!("no {message} with {field}={value}: {text}"))
    };
    let got = line("request", "bucket", json!("data"));
    assert_eq!((&got["level"], &got["status"], &got["principal"]), (&json!("debug"), &json!(200), &json!("u7")));
    assert_eq!((&got["access_key_id"], &got["upstream_status"]), (&key["access_key_id"], &json!(200)));
    assert!(got["duration_ms"].is_f64() && got["bytes"].is_u64() && got["request_id"].is_string(), "{got}");
    assert_eq!(line("request", "status", json!(404))["error"], "NotFound: Not Found");
    assert_eq!(line("looked up", "lookup", json!("look up key"))["level"], "debug");
    assert_eq!(line("tenant changed", "buckets", json!(1))["trace_id"], theirs);
    assert_eq!(line("key issued", "access_key_id", key["access_key_id"].clone())["level"], "info");
    assert_eq!(line("listening", "port", json!(port))["logger"], "flock_s3_proxy::server");
    assert_eq!(line("stopped", "level", json!("info"))["logger"], "flock_s3_proxy");

    let spans = sent.lock().clone();
    let named = |service: &str, name: &str| -> Vec<Span> {
        let of = format!("StringValue(\"{service}\")");
        spans
            .iter()
            .filter(|(service, span)| *service == of && span.name == name)
            .map(|(_, span)| span.clone())
            .collect()
    };
    let hex = |id: &[u8]| hex::encode(id);
    let gets = named("flock-s3", "GetObject");
    assert_eq!(gets.len(), 2, "{spans:?}");
    let get = gets.iter().find(|span| got["trace_id"] == hex(&span.trace_id)).expect("the trace of its line");
    assert_eq!(got["span_id"], hex(&get.span_id));
    assert!(gets.iter().all(|span| span.parent_span_id.is_empty() && hex(&span.trace_id) != theirs));
    assert!(format!("{get:?}").contains("\"data\""));
    for (child, kind) in [("look up key", 1), ("look up tenant", 1), ("s3 GET", 3)] {
        let child = named("flock-s3", child);
        assert_eq!((child[0].kind, &child[0].parent_span_id), (kind, &get.span_id));
    }
    let issued = &named("flock-s3-admin", "POST /v1/keys")[0];
    assert_eq!((hex(&issued.trace_id), hex(&issued.parent_span_id)), (theirs.into(), "b7ad6b7169203331".into()));
    assert!(named("flock-s3-admin", "postgres").iter().any(|span| span.parent_span_id == issued.span_id));

    // Sent as the processes stopped.
    let measured = measured.lock().clone();
    let of = |service: &str, name: &str| -> String {
        let service = format!("StringValue(\"{service}\")");
        let mut found = measured.iter().filter(|m| format!("{:?}", m.resource).contains(&service));
        let found = found.find_map(|m| m.scope_metrics.iter().flat_map(|s| &s.metrics).find(|m| m.name == name));
        format!("{:?}", found.unwrap_or_else(|| panic!("no {name} of {service}: {measured:?}")))
    };
    for (service, name, label) in [
        ("flock-s3", "flock.s3.answer.duration", "IntValue(200)"),
        ("flock-s3", "http.client.request.duration", "StringValue(\"s3\")"),
        ("flock-s3", "flock.s3.lookups", "StringValue(\"refused\")"),
        ("flock-s3", "flock.s3.listening", "AsInt(1)"),
        ("flock-s3", "db.client.connection.count", "StringValue(\"idle\")"),
        ("flock-s3-admin", "http.server.request.duration", "StringValue(\"/v1/keys\")"),
    ] {
        let metric = of(service, name);
        assert!(metric.contains(label), "{label} in {metric}");
    }
    assert!(!of("flock-s3", "flock.s3.sent").contains("AsInt(0)"));
    assert!(measured.iter().all(|m| format!("{:?}", m.resource).contains("service.instance.id")));

    let recorded = format!("{spans:?} {measured:?}");
    assert!(!recorded.contains("my-object") && !recorded.contains("healthz"), "{recorded}");
    let signature = regex::Regex::new("[0-9a-f]{64}").unwrap();
    let secret = key["secret_access_key"].as_str().unwrap();
    for text in [text, recorded] {
        for secret in [secret, "admin-token", "upstream-secret", "\"key-secret", "hunter2", "laptop"] {
            assert!(!text.contains(secret), "{secret} in {text}");
        }
        assert!(!signature.is_match(&text), "{text}");
    }
}

/// DeleteObjects' answer is passed on as the storage backend writes it, with its errors: each key's,
/// one instead of the answer, and an answer cut off.
#[tokio::test(flavor = "multi_thread")]
async fn delete_objects_streams() {
    let Some(server) = std::env::var("FLOCK_S3_TEST_DATABASE_URL").ok().filter(|url| !url.is_empty()) else {
        eprintln!("SKIPPED: FLOCK_S3_TEST_DATABASE_URL isn't set, so nothing was tested");
        return;
    };
    const FIRST: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><DeleteResult><Deleted><Key>a</Key></Deleted>";
    const REST: &str =
        "<Error><Key>b</Key><Code>AccessDenied</Code><Message>AccessDenied</Message></Error></DeleteResult>";
    let chunk = |text: &str| format!("{:x}\r\n{text}\r\n", text.len());
    // Answers as Ceph does: the headers and the first key at once, the rest when told to.
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let upstream = format!("http://{}", listener.local_addr().unwrap());
    let go = Arc::new(tokio::sync::Notify::new());
    let told = go.clone();
    tokio::spawn(async move {
        loop {
            let (mut stream, _) = listener.accept().await.unwrap();
            let told = told.clone();
            tokio::spawn(async move {
                let mut request = Vec::new();
                while !request.ends_with(b"</Delete>") {
                    if stream.read_buf(&mut request).await.unwrap() == 0 {
                        return;
                    }
                }
                let request = String::from_utf8(request).unwrap();
                if request.starts_with("POST /1-gone?") {
                    let body = "<Error><Code>NoSuchBucket</Code><Message>no 1-gone</Message><BucketName>1-gone</BucketName></Error>";
                    let head = format!(
                        "HTTP/1.1 404 Not Found\r\ncontent-length: {}\r\nconnection: close\r\n\r\n",
                        body.len()
                    );
                    return stream.write_all((head + body).as_bytes()).await.unwrap();
                }
                let head = "HTTP/1.1 200 OK\r\ncontent-type: application/xml\r\ntransfer-encoding: chunked\r\nconnection: close\r\n\r\n";
                stream.write_all((head.to_owned() + &chunk(FIRST)).as_bytes()).await.unwrap();
                told.notified().await;
                if !request.contains("<Key>cut</Key>") {
                    stream.write_all((chunk(REST) + "0\r\n\r\n").as_bytes()).await.unwrap();
                }
            });
        }
    });

    let name = format!("t{:016x}", rand::random::<u64>());
    let owner = db::pool(&server, 1).unwrap();
    owner.get().await.unwrap().batch_execute(&format!("CREATE DATABASE {name}")).await.unwrap();
    let database = url_as_owner(&server, &name);
    let (port, admin_port) = (free_port(), free_port());
    let admin_env = [
        ("FLOCK_S3_DATABASE_URL", database.clone()),
        ("FLOCK_S3_ADMIN_TOKEN", "token".into()),
        ("FLOCK_S3_ADMIN_PORT", admin_port.to_string()),
    ];
    let _admin = start(&["admin"], &admin_env);
    let logs = std::env::temp_dir().join(format!("flock-s3-proxy-{name}.log"));
    let mut env = proxy_env(database, port);
    env[2].1 = upstream;
    env.push(("FLOCK_S3_SLOW_SECONDS", "0.5".into()));
    let mut proxy = start_to(&[], &env, std::fs::File::create(&logs).unwrap().into());
    until("a healthy admin API", async || healthy(&["--admin"], "FLOCK_S3_ADMIN_PORT", admin_port)).await;
    let http = reqwest::Client::new();
    let admin = async |method: &str, path: &str, body: Value| -> Value {
        let url = format!("http://127.0.0.1:{admin_port}/v1/{path}");
        let request = http.request(method.parse().unwrap(), url).bearer_auth("token").body(body.to_string());
        serde_json::from_str(&request.send().await.unwrap().text().await.unwrap()).unwrap()
    };
    admin("PUT", "key-secret", json!({"secret": "s"})).await;
    let bucket = |name: &str| json!({"name": name, "upstream_name": format!("1-{name}"), "created_at": 1});
    let tenant = json!({
        "tenant": "org:1", "version": 1, "key_max_ttl": null, "principals": ["u7"], "grants": [],
        "buckets": [bucket("data"), bucket("gone")],
    });
    admin("PUT", "tenant", tenant).await;
    let key = json!({"tenant": "org:1", "principal": "u7", "name": "", "read_only": false, "expires_at": null});
    let key = admin("POST", "keys", key).await;
    admin("POST", "ready", json!(null)).await;
    until("readiness", async || healthy(&[], "FLOCK_S3_PORT", port)).await;
    let client = Client::new(port, &key);
    let delete = async |bucket: &str, key: &str| {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
        let (path, params) = (format!("/{bucket}"), [("delete".to_owned(), String::new())]);
        let headers = client.signer.sign("POST", &client.host, &path, &params, vec![], UNSIGNED_PAYLOAD, now);
        let body = format!("<Delete><Object><Key>{key}</Key></Object></Delete>");
        let mut request = client.http.post(format!("http://{}{path}?delete=", client.host)).body(body);
        for (name, value) in headers {
            request = request.header(name, value);
        }
        // Without waiting for the storage backend to finish, which waits for this.
        tokio::time::timeout(Duration::from_secs(5), request.send()).await.expect("an answer at once").unwrap()
    };

    let mut answer = delete("data", "b").await;
    assert_eq!(
        (answer.status().as_u16(), &answer.headers()["content-type"]),
        (200, &"application/xml".parse().unwrap())
    );
    let mut body = Vec::new();
    while body.len() < FIRST.len() {
        let next = tokio::time::timeout(Duration::from_secs(5), answer.chunk()).await.expect("the first key at once");
        body.extend_from_slice(&next.unwrap().unwrap());
    }
    tokio::time::sleep(Duration::from_millis(600)).await;
    go.notify_one();
    body.extend_from_slice(&answer.bytes().await.unwrap());
    assert_eq!(String::from_utf8(body).unwrap(), format!("{FIRST}{REST}"));

    // Not mistaken for a complete one.
    let answer = delete("data", "cut").await;
    assert_eq!(answer.status().as_u16(), 200);
    go.notify_one();
    assert!(answer.bytes().await.is_err());

    let answer = delete("gone", "b").await;
    assert_eq!(answer.status().as_u16(), 404);
    let body = answer.text().await.unwrap();
    assert!(body.contains("<BucketName>gone</BucketName>") && !body.contains("1-gone"), "{body}");

    drop(client);
    terminate(&mut proxy);
    let text = std::fs::read_to_string(&logs).unwrap();
    let _ = std::fs::remove_file(&logs);
    let lines: Vec<Value> = text.lines().map(|line| serde_json::from_str(line).expect(line)).collect();
    let line = |outcome: &str| lines.iter().find(|l| l["outcome"] == outcome && l["status"] == 200).expect(&text);
    // Slow for how long all of it took, though it started at once.
    let slow = line("complete");
    assert!(slow["headers_ms"].as_f64() < Some(500.0) && slow["duration_ms"].as_f64() >= Some(500.0), "{slow}");
    assert_eq!(line("failed")["level"], "warning");
}
