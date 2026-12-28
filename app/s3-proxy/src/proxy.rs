//! Answering S3 requests (D53, D54, D61, D69).
//!
//! Clients sign requests with a key of the proxy's and address their tenant's buckets by name,
//! path-style. Each request's signature is checked against the key's derived secret, the key's
//! expiry and its principal, then the request is forwarded to the bucket's upstream name
//! re-signed with the global key. Object keys pass through untouched, and bodies stream both
//! ways; only the small XML answers that name the bucket are rewritten.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use bytes::Bytes;
use futures_util::{StreamExt, TryStreamExt};
use http::{HeaderMap, HeaderName, HeaderValue, Method, Response, StatusCode, request::Parts};
use http_body_util::{BodyExt, Empty, Full, StreamBody, combinators::UnsyncBoxBody};
use hyper::body::{Frame, Incoming};
use indexmap::IndexMap;
use md5::{Digest as _, Md5};
use opentelemetry::trace::{FutureExt as _, SpanBuilder};
use opentelemetry::{Context, KeyValue};
use sha2::Sha256;

use crate::chunked::{self, DecodeError};
use crate::directory::{Caller, Directory};
use crate::error::{Failure, S3Error};
use crate::metrics;
use crate::policy::{Bucket, Decision, Tenant, Write};
use crate::s3xml;
use crate::sigv4::{self, EMPTY_SHA256, STREAMING_UNSIGNED_TRAILER, UNSIGNED_PAYLOAD, uri_encode};
use crate::telemetry::{self, Logged, Trace};
use crate::traces;
use crate::upstream::{Upstream, latin1_bytes};

pub type BoxError = Box<dyn std::error::Error + Send + Sync>;
pub type Body = UnsyncBoxBody<Bytes, BoxError>;

/// Bodies the proxy buffers (DeleteObjects, multipart completions) are small; S3 caps them too.
const MAX_XML_BODY: usize = 4 * 1024 * 1024;

/// Client headers forwarded upstream; others (ACLs, storage classes, object lock...) aren't the
/// client's to set.
const FORWARD_HEADERS: [&str; 16] = [
    "cache-control",
    "content-disposition",
    "content-encoding",
    "content-language",
    "content-length",
    "content-md5",
    "content-type",
    "expires",
    "if-match",
    "if-modified-since",
    "if-none-match",
    "if-unmodified-since",
    "range",
    "x-amz-copy-source-range",
    "x-amz-metadata-directive",
    "x-amz-sdk-checksum-algorithm",
];
const FORWARD_PREFIXES: [&str; 3] = ["x-amz-meta-", "x-amz-checksum-", "x-amz-copy-source-if-"];
const RESPONSE_HEADERS: [&str; 12] = [
    "accept-ranges",
    "cache-control",
    "content-disposition",
    "content-encoding",
    "content-language",
    "content-length",
    "content-range",
    "content-type",
    "etag",
    "expires",
    "last-modified",
    "x-amz-mp-parts-count",
];
const RESPONSE_PREFIXES: [&str; 2] = ["x-amz-meta-", "x-amz-checksum-"];
// Query parameters each operation accepts; anything else is an unsupported subresource.
const GET_PARAMS: [&str; 7] = [
    "partNumber",
    "response-cache-control",
    "response-content-disposition",
    "response-content-encoding",
    "response-content-language",
    "response-content-type",
    "response-expires",
];
const LIST_PARTS_PARAMS: [&str; 3] = ["uploadId", "max-parts", "part-number-marker"];
const LIST_V2_PARAMS: [&str; 8] = [
    "list-type",
    "prefix",
    "delimiter",
    "max-keys",
    "continuation-token",
    "start-after",
    "encoding-type",
    "fetch-owner",
];
const LIST_V1_PARAMS: [&str; 5] = ["prefix", "delimiter", "max-keys", "marker", "encoding-type"];
const UPLOAD_PART_PARAMS: [&str; 2] = ["uploadId", "partNumber"];
/// Response headers a browser's scripts may read: ETag is what completing a multipart upload
/// needs.
const CORS_EXPOSE: &str =
    "ETag, Content-Length, Content-Range, Content-Type, Content-Disposition, Accept-Ranges, Last-Modified";
const METHODS: [&str; 7] = ["GET", "HEAD", "PUT", "POST", "DELETE", "OPTIONS", "PATCH"];

type Params = IndexMap<String, String>;

/// One authenticated request, for a bucket of the caller's tenant.
struct Call<'a> {
    method: &'a str,
    bucket: Bucket,
    /// The decoded object key ("" for the bucket itself).
    key: String,
    /// Without SigV4 parameters.
    params: Params,
    /// Lowercase names, values one char per byte.
    headers: &'a [(String, String)],
    caller: Caller,
    payload_hash: String,
    resource: String,
    body: &'a mut Option<Incoming>,
}

impl Call<'_> {
    fn head(&self) -> bool {
        self.method == "HEAD"
    }

    fn header(&self, name: &str) -> Option<&str> {
        self.headers.iter().find(|(n, _)| n == name).map(|(_, v)| v.as_str())
    }

    fn chunked(&self) -> bool {
        self.payload_hash == STREAMING_UNSIGNED_TRAILER
    }

    fn keys_are(&self, names: &[&str]) -> bool {
        self.params.len() == names.len() && names.iter().all(|n| self.params.contains_key(*n))
    }
}

pub struct Proxy {
    pub directory: Arc<Directory>,
    pub upstream: Upstream,
    pub public_url: Option<String>,
    pub web_origin: Option<String>,
    pub draining: AtomicBool,
    pub drain_marker: String,
    pub log: telemetry::Policy,
    pub bus: Option<Arc<crate::bus::Bus>>,
}

/// The address a connection came from, which the server puts in each request's extensions.
#[derive(Clone, Copy)]
pub struct Peer(pub std::net::SocketAddr);

fn full(body: impl Into<Bytes>) -> Body {
    Full::new(body.into()).map_err(|never| match never {}).boxed_unsync()
}

fn empty() -> Body {
    Empty::new().map_err(|never| match never {}).boxed_unsync()
}

fn response(status: u16, headers: HeaderMap, body: Body) -> Response<Body> {
    let mut response = Response::new(body);
    *response.status_mut() = StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    *response.headers_mut() = headers;
    response
}

fn insert(headers: &mut HeaderMap, name: &str, value: &str) {
    if let (Ok(name), Ok(value)) =
        (HeaderName::from_bytes(name.as_bytes()), HeaderValue::from_bytes(&latin1_bytes(value)))
    {
        headers.insert(name, value);
    }
}

fn xml(status: u16, body: Vec<u8>) -> Response<Body> {
    let mut headers = HeaderMap::new();
    headers.insert(http::header::CONTENT_TYPE, HeaderValue::from_static("application/xml"));
    response(status, headers, full(body))
}

/// An S3 error; HEAD answers carry no body, as S3's don't.
fn error(code: &str, message: &str, status: u16, resource: &str, head: bool, bucket: Option<&str>) -> Response<Body> {
    telemetry::note(|info| {
        info.error.get_or_insert_with(|| format!("{code}: {message}"));
    });
    if head {
        let mut headers = HeaderMap::new();
        insert(&mut headers, "x-amz-error-code", code);
        return response(status, headers, empty());
    }
    let request_id = telemetry::request_id().unwrap_or_else(telemetry::new_request_id);
    xml(status, s3xml::error_body(code, message, resource, bucket, &request_id))
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|&b| b as char).collect()
}

/// A time as S3 writes it in listings.
fn iso(timestamp: f64) -> String {
    chrono::DateTime::from_timestamp(timestamp as i64, 0)
        .map(|t| t.format("%Y-%m-%dT%H:%M:%S.000Z").to_string())
        .unwrap_or_default()
}

fn unix_now() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64()
}

/// Records the first error a body stream sent upstream fails with, to tell a bad client body
/// from a failing upstream once the request fails.
#[derive(Clone, Default)]
struct BodyError(Arc<parking_lot::Mutex<Option<DecodeError>>>);

impl BodyError {
    fn record(&self, e: DecodeError) -> DecodeError {
        self.0.lock().get_or_insert(e.clone());
        e
    }

    fn classify(&self, e: reqwest::Error) -> Failure {
        match self.0.lock().clone() {
            Some(DecodeError::Chunked(message)) => Failure::Chunked(message),
            _ => Failure::Upstream(e),
        }
    }
}

impl Proxy {
    // ------------------------------------------------------------------ entry point

    pub async fn handle(self: Arc<Self>, request: http::Request<Incoming>) -> Response<Body> {
        use tracing::Instrument;
        let started = Instant::now();
        let (parts, body) = request.into_parts();
        let trace = Arc::new(Self::trace(&parts, started));
        let mut body = Some(body);
        // Of the highest level, to be there whichever are logged.
        let span = tracing::error_span!("request", request_id = trace.id);
        let response = telemetry::TRACE
            .scope(trace.clone(), self.handle_parts(&parts, &mut body))
            .with_context(trace.spans.clone())
            .instrument(span)
            .await;
        let answered = started.elapsed();
        trace.info.lock().answered = Some(answered);
        let (mut parts, body) = response.into_parts();
        if let Ok(id) = HeaderValue::from_str(&trace.id) {
            parts.headers.insert("x-amz-request-id", id);
        }
        let status = parts.status.as_u16();
        if trace.path != "/healthz" {
            metrics::answered(&trace.method, status, answered);
        }
        let length =
            parts.headers.get(http::header::CONTENT_LENGTH).and_then(|v| v.to_str().ok()).and_then(|v| v.parse().ok());
        Response::from_parts(parts, Logged::new(body, trace, status, length, self.log).boxed_unsync())
    }

    /// The request as its log line describes it.
    fn trace(parts: &Parts, started: Instant) -> Trace {
        let header = |name: &str| parts.headers.get(name).map(|v| latin1(v.as_bytes()));
        // Traefik puts the client's address in X-Real-Ip; the peer is Traefik.
        let peer = parts.extensions.get::<Peer>().map(|p| p.0.ip().to_string());
        let client = header("x-real-ip")
            .or_else(|| header("x-forwarded-for").map(|f| f.split(',').next().unwrap_or("").trim().to_owned()))
            .or(peer)
            .unwrap_or_default();
        let mut path = parts.uri.path().to_owned();
        if path.len() > 512 {
            let mut end = 512;
            while !path.is_char_boundary(end) {
                end -= 1;
            }
            path.truncate(end);
            path.push('…');
        }
        let id = telemetry::new_request_id();
        let spans = if parts.uri.path() == "/healthz" {
            Context::new()
        } else {
            // Never a part of the client's trace: anyone can send a traceparent.
            traces::server(Context::new(), || {
                SpanBuilder::from_name(operation(parts)).with_attributes([
                    KeyValue::new("http.request.method", parts.method.to_string()),
                    KeyValue::new("flock.request_id", id.clone()),
                ])
            })
        };
        Trace {
            id,
            started,
            client,
            method: parts.method.to_string(),
            path,
            query: telemetry::loggable_query(parts.uri.query().unwrap_or("")),
            range: header("range"),
            length: header("x-amz-decoded-content-length").or_else(|| header("content-length")),
            info: Default::default(),
            spans,
        }
    }

    async fn handle_parts(&self, parts: &Parts, body: &mut Option<Incoming>) -> Response<Body> {
        if !METHODS.contains(&parts.method.as_str()) {
            return response(405, HeaderMap::new(), full("Method Not Allowed"));
        }
        // CORS (D69): only the dashboard's pages may call the proxy from a browser.
        let origin = parts.headers.get(http::header::ORIGIN).map(|v| latin1(v.as_bytes()));
        let allowed = origin.is_some() && origin == self.web_origin;
        if parts.method == Method::OPTIONS {
            if !allowed {
                return error(
                    "AccessForbidden",
                    "CORSResponse: This CORS request is not allowed.",
                    403,
                    "",
                    false,
                    None,
                );
            }
            return response(204, preflight(&parts.headers, origin.as_deref().unwrap_or_default()), empty());
        }
        let mut response = self.dispatch(parts, body).await;
        // A request refused before its body was read: the body must go before the connection
        // can carry another request. Small ones are read; otherwise the connection closes.
        let refused =
            response.status().as_u16() >= 400 && (parts.method == Method::PUT || parts.method == Method::POST);
        if refused
            && let Some(unread) = body.take()
            && !discard(unread, MAX_XML_BODY).await
        {
            response.headers_mut().insert(http::header::CONNECTION, HeaderValue::from_static("close"));
        }
        if allowed {
            let headers = response.headers_mut();
            insert(headers, "access-control-allow-origin", origin.as_deref().unwrap_or_default());
            insert(headers, "access-control-expose-headers", CORS_EXPOSE);
            insert(headers, "vary", "Origin");
        }
        response
    }

    fn draining(&self) -> bool {
        self.draining.load(Ordering::Relaxed) || std::path::Path::new(&self.drain_marker).exists()
    }

    async fn dispatch(&self, parts: &Parts, body: &mut Option<Incoming>) -> Response<Body> {
        let method = parts.method.as_str();
        let raw_path = parts.uri.path();
        let raw_query = parts.uri.query().unwrap_or("");
        let path = sigv4::unquote(raw_path);
        let head = method == "HEAD";
        if path == "/healthz" && method == "GET" {
            // for the container's healthcheck
            let mut headers = HeaderMap::new();
            headers.insert(http::header::CONTENT_TYPE, HeaderValue::from_static("text/plain; charset=utf-8"));
            if self.draining() {
                return response(503, headers, full("draining"));
            }
            if !self.directory.ready() {
                return response(503, headers, full("waiting for Flock to fill the database"));
            }
            return response(200, headers, full("ok"));
        }
        // Test hooks (FLOCK_S3_TEST_HOOKS): the notifications handled so far, and writing when keys
        // and grants were last used now.
        if let Some(log) = self.bus.as_ref().and_then(|bus| bus.log.as_ref()) {
            if path == "/_flock/notifications" && method == "GET" {
                let body = serde_json::to_vec(&*log.lock()).unwrap_or_default();
                return response(200, HeaderMap::new(), full(body));
            }
            if path == "/_flock/flush" && method == "GET" {
                return match self.directory.flush().await {
                    Ok(()) => response(200, HeaderMap::new(), full("flushed")),
                    Err(e) => response(500, HeaderMap::new(), full(e.to_string())),
                };
            }
        }
        if !self.directory.ready() {
            telemetry::note(|info| info.error = Some("the database isn't filled yet".into()));
            return error("ServiceUnavailable", "Please try again.", 503, &path, head, None);
        }
        let trimmed = path.strip_prefix('/').unwrap_or(&path);
        let (bucket_name, key) = trimmed.split_once('/').unwrap_or((trimmed, ""));
        match self.route(parts, raw_path, raw_query, &path, bucket_name, key, body).await {
            Ok(response) => response,
            Err(Failure::S3(e)) => {
                let named = (e.code == "NoSuchBucket").then_some(bucket_name);
                error(&e.code, &e.message, e.status, &path, head, named)
            }
            Err(Failure::Chunked(message)) => error("IncompleteBody", &message, 400, &path, head, None),
            Err(Failure::Upstream(e)) => {
                let kind = telemetry::reqwest_kind(&e);
                let cause = telemetry::causes(&e);
                tracing::warn!(kind, error = cause, "the storage backend failed");
                telemetry::STATS.upstream_errors.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                telemetry::note(|info| info.error = Some(format!("upstream {kind}: {cause}")));
                error("ServiceUnavailable", "the storage backend failed", 503, &path, head, None)
            }
            Err(Failure::Unavailable(message)) => {
                tracing::warn!(error = message, "the database is needed and can't be reached");
                error("ServiceUnavailable", "Please try again.", 503, &path, head, None)
            }
            Err(Failure::Busy) => error("SlowDown", "Please reduce your request rate.", 503, &path, head, None),
            Err(Failure::Internal(message)) => {
                tracing::error!(error = message, "request failed");
                error("InternalError", "We encountered an internal error. Please try again.", 500, &path, head, None)
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn route(
        &self,
        parts: &Parts,
        raw_path: &str,
        raw_query: &str,
        path: &str,
        bucket_name: &str,
        key: &str,
        body: &mut Option<Incoming>,
    ) -> Result<Response<Body>, Failure> {
        let method = parts.method.as_str();
        let now = unix_now();
        let headers: Vec<(String, String)> =
            parts.headers.iter().map(|(n, v)| (n.as_str().to_owned(), latin1(v.as_bytes()))).collect();
        let signed = sigv4::parse_request(method, raw_path, raw_query, &headers, now)?;
        telemetry::note(|info| info.access_key = Some(signed.access_key_id.clone()));
        let mut caller = self.directory.authenticate(&signed, now).await?;
        telemetry::note(|info| info.principal = Some(caller.key.principal.clone()));
        let mut params = Params::new();
        for (k, v) in sigv4::parse_query(raw_query) {
            // x-id: botocore's operation name
            if !sigv4::AUTH_PARAMS.contains(&k.as_str()) && k != "x-id" {
                params.insert(k, v);
            }
        }
        if bucket_name.is_empty() {
            if method != "GET" || !params.is_empty() {
                return Err(S3Error::not_implemented("only ListBuckets is supported here").into());
            }
            let mut buckets: Vec<&Bucket> = caller.tenant.value.buckets.values().collect();
            buckets.sort_by(|a, b| a.name.cmp(&b.name));
            return Ok(xml(200, s3xml::list_buckets(buckets.iter().map(|b| (b.name.as_str(), iso(b.created_at))))));
        }
        if key.is_empty() && params.is_empty() && (method == "PUT" || method == "DELETE") {
            return Err(S3Error::not_implemented(
                "buckets are created and deleted in Flock: use flock s3 buckets, or the organization's page",
            )
            .into());
        }
        if dotted(key) {
            return Err(dotted_key().into());
        }
        let Some(bucket) = self.directory.find(&mut caller, |t| t.bucket(bucket_name).cloned()).await? else {
            return Err(S3Error::new("NoSuchBucket", "The specified bucket does not exist", 404).into());
        };
        telemetry::note(|info| info.bucket = Some(bucket.name.clone()));
        let host = parts.headers.get(http::header::HOST).map(|h| latin1(h.as_bytes()));
        let mut call = Call {
            method,
            bucket,
            key: key.to_owned(),
            params,
            headers: &headers,
            caller,
            payload_hash: signed.payload_hash,
            resource: path.to_owned(),
            body,
        };
        if key.is_empty() { self.bucket_op(&mut call).await } else { self.object_op(&mut call, host).await }
    }

    // ------------------------------------------------------------------ helpers

    fn writable(call: &Call<'_>) -> Result<(), Failure> {
        if call.caller.key.read_only {
            return Err(S3Error::forbidden("AccessDenied", "Access Denied: this key is read-only").into());
        }
        Ok(())
    }

    fn forwarded(call: &Call<'_>) -> Result<Vec<(String, String)>, Failure> {
        let mut out: IndexMap<String, String> = IndexMap::new();
        for (name, value) in call.headers {
            if FORWARD_HEADERS.contains(&name.as_str()) || FORWARD_PREFIXES.iter().any(|p| name.starts_with(p)) {
                out.insert(name.clone(), value.clone());
            }
        }
        if call.chunked() {
            // The upstream gets the decoded body (see `body`), without the framing or the
            // checksum that only the trailer carried.
            out.insert("content-length".into(), Self::length(call)?.to_string());
            let encoding: Vec<String> = out
                .shift_remove("content-encoding")
                .unwrap_or_default()
                .split(',')
                .filter(|e| e.trim() != "aws-chunked")
                .map(str::to_owned)
                .collect();
            if encoding.iter().any(|e| !e.trim().is_empty()) {
                out.insert("content-encoding".into(), encoding.join(","));
            }
            out.shift_remove("x-amz-sdk-checksum-algorithm");
        }
        Ok(out.into_iter().collect())
    }

    /// The request body as the upstream should get it: aws-chunked bodies decoded.
    fn body(call: &mut Call<'_>, errors: &BodyError) -> Result<reqwest::Body, Failure> {
        let incoming = call.body.take();
        let stream = match incoming {
            Some(incoming) => incoming.into_data_stream().boxed(),
            None => futures_util::stream::empty().boxed(),
        };
        let errors = errors.clone();
        if call.chunked() {
            let length = Self::length(call)?;
            let trailer = call.header("x-amz-trailer").map(str::to_owned);
            let decoded = chunked::decode(stream, length, trailer).map_err(move |e| errors.record(e));
            Ok(reqwest::Body::wrap_stream(decoded))
        } else {
            let raw = stream.map_err(move |e| errors.record(DecodeError::Read(e.to_string())));
            Ok(reqwest::Body::wrap_stream(raw))
        }
    }

    fn upstream_hash(call: &Call<'_>) -> String {
        if call.chunked() { UNSIGNED_PAYLOAD.to_owned() } else { call.payload_hash.clone() }
    }

    /// The whole (decoded) body, checked against the client's payload hash.
    async fn read(call: &mut Call<'_>, limit: usize) -> Result<Bytes, Failure> {
        let errors = BodyError::default();
        let incoming = call.body.take();
        let stream = match incoming {
            Some(incoming) => incoming.into_data_stream().boxed(),
            None => futures_util::stream::empty().boxed(),
        };
        let mut stream = if call.chunked() {
            let length = Self::length(call)?;
            let trailer = call.header("x-amz-trailer").map(str::to_owned);
            chunked::decode(stream, length, trailer).boxed()
        } else {
            stream.map_err(|e| DecodeError::Read(e.to_string())).boxed()
        };
        let mut body = Vec::new();
        while let Some(chunk) = stream.next().await {
            let chunk = chunk.map_err(|e| match errors.record(e) {
                DecodeError::Chunked(m) => Failure::Chunked(m),
                DecodeError::Read(m) => Failure::Chunked(format!("reading the body failed: {m}")),
            })?;
            if body.len() + chunk.len() > limit {
                return Err(S3Error::new("EntityTooLarge", "the body is too large", 400).into());
            }
            body.extend_from_slice(&chunk);
        }
        let unsigned = call.payload_hash == UNSIGNED_PAYLOAD || call.chunked();
        if !unsigned && sigv4::sha256_hex(&body) != call.payload_hash {
            return Err(
                S3Error::new("XAmzContentSHA256Mismatch", "the body does not match x-amz-content-sha256", 400).into()
            );
        }
        Ok(body.into())
    }

    /// The body's length, after decoding for aws-chunked bodies.
    fn length(call: &Call<'_>) -> Result<u64, Failure> {
        let header = if call.chunked() { "x-amz-decoded-content-length" } else { "content-length" };
        call.header(header)
            .and_then(|v| v.trim().parse::<u64>().ok())
            .ok_or_else(|| S3Error::new("MissingContentLength", "Content-Length is required", 411).into())
    }

    fn only(call: &Call<'_>, allowed: &[&str]) -> Result<(), Failure> {
        if let Some(extra) = call.params.keys().filter(|k| !allowed.contains(&k.as_str())).min() {
            return Err(S3Error::not_implemented(format!("unsupported subresource or parameter: {extra}")).into());
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    async fn send(
        &self,
        call: &Call<'_>,
        method: &str,
        key: Option<&str>,
        params: &Params,
        headers: Vec<(String, String)>,
        content: Option<reqwest::Body>,
        payload_hash: &str,
        errors: &BodyError,
    ) -> Result<reqwest::Response, Failure> {
        let params: Vec<(String, String)> = params.iter().map(|(k, v)| (k.clone(), v.clone())).collect();
        self.upstream
            .send(method, Some(&call.bucket.upstream_name), key, &params, headers, content, payload_hash)
            .await
            .map_err(|e| errors.classify(e))
    }

    fn headers(upstream: &reqwest::Response) -> HeaderMap {
        let mut out = HeaderMap::new();
        for (name, value) in upstream.headers() {
            let n = name.as_str();
            if RESPONSE_HEADERS.contains(&n) || RESPONSE_PREFIXES.iter().any(|p| n.starts_with(p)) {
                out.append(name.clone(), value.clone());
            }
        }
        out
    }

    /// An upstream error, passed on with the bucket called by the client's name.
    fn upstream_error(call: &Call<'_>, status: u16, body: &[u8]) -> Response<Body> {
        let (code, message) = s3xml::parse_error(body).unwrap_or_else(|| match status {
            // The answer to a HEAD has no body to say so.
            404 => ("NotFound".into(), "Not Found".into()),
            _ => ("InternalError".into(), "the storage backend failed".into()),
        });
        let message = message.replace(&call.bucket.upstream_name, &call.bucket.name);
        let named = (code == "NoSuchBucket").then_some(call.bucket.name.as_str());
        error(&code, &message, status, &call.resource, call.head(), named)
    }

    /// Stream an upstream answer back as it is (errors with the bucket renamed).
    async fn relay(call: &Call<'_>, upstream: reqwest::Response) -> Result<Response<Body>, Failure> {
        let status = upstream.status().as_u16();
        if status >= 300 && status != 304 {
            let body = upstream.bytes().await.map_err(Failure::Upstream)?;
            return Ok(Self::upstream_error(call, status, &body));
        }
        let headers = Self::headers(&upstream);
        if call.head() || status == 204 || status == 304 {
            return Ok(response(status, headers, empty()));
        }
        let stream = upstream.bytes_stream().map_ok(Frame::data).map_err(|e| Box::new(e) as BoxError);
        Ok(response(status, headers, StreamBody::new(stream).boxed_unsync()))
    }

    /// A small upstream XML answer with the bucket called by the client's name.
    async fn renamed(
        &self,
        call: &Call<'_>,
        upstream: reqwest::Response,
        location: Option<&str>,
    ) -> Result<Response<Body>, Failure> {
        let status = upstream.status().as_u16();
        let mut headers = Self::headers(&upstream);
        let body = upstream.bytes().await.map_err(Failure::Upstream)?;
        if status >= 300 {
            return Ok(Self::upstream_error(call, status, &body));
        }
        // CompleteMultipartUpload and the copies can fail after a 200.
        if let Some((code, message)) = s3xml::parse_error(&body) {
            return Ok(error(&code, &message, 500, &call.resource, false, None));
        }
        let url = location
            .map(|base| format!("{}/{}/{}", base.trim_end_matches('/'), call.bucket.name, uri_encode(&call.key, true)));
        let renamed = s3xml::rename(&body, &call.bucket.upstream_name, &call.bucket.name, url.as_deref())
            .ok_or_else(|| Failure::Internal("the storage backend answered with malformed XML".into()))?;
        headers.insert(http::header::CONTENT_LENGTH, HeaderValue::from(renamed.len()));
        Ok(response(200, headers, full(renamed)))
    }

    // ------------------------------------------------------------------ buckets

    async fn bucket_op(&self, call: &mut Call<'_>) -> Result<Response<Body>, Failure> {
        let method = call.method;
        if method == "HEAD" && call.params.is_empty() {
            // HeadBucket
            let mut headers = HeaderMap::new();
            insert(&mut headers, "x-amz-bucket-region", &self.upstream.region);
            return Ok(response(200, headers, empty()));
        }
        if method == "GET" && call.keys_are(&["location"]) {
            return Ok(xml(200, s3xml::location(&self.upstream.region)));
        }
        if method == "GET" && call.params.get("list-type").map(String::as_str) == Some("2") {
            Self::only(call, &LIST_V2_PARAMS)?;
            return self.list(call).await;
        }
        if method == "GET" && call.params.keys().all(|k| LIST_V1_PARAMS.contains(&k.as_str())) {
            return self.list(call).await;
        }
        if method == "POST" && call.keys_are(&["delete"]) {
            return self.delete_objects(call).await;
        }
        Err(S3Error::not_implemented("this bucket operation is not supported").into())
    }

    /// ListObjects and ListObjectsV2: keys, prefixes and tokens pass through as they are.
    async fn list(&self, call: &Call<'_>) -> Result<Response<Body>, Failure> {
        let params: Params =
            call.params.iter().filter(|(k, _)| *k != "fetch-owner").map(|(k, v)| (k.clone(), v.clone())).collect();
        let errors = BodyError::default();
        let upstream = self.send(call, "GET", None, &params, vec![], None, EMPTY_SHA256, &errors).await?;
        self.renamed(call, upstream, None).await
    }

    /// DeleteObjects; the body is buffered to send it with its MD5, which S3 requires. The answer
    /// names no bucket and is streamed: the storage backend writes each key's result as it's
    /// deleted, which can take longer in all than clients wait in silence.
    async fn delete_objects(&self, call: &mut Call<'_>) -> Result<Response<Body>, Failure> {
        Self::writable(call)?;
        if let Some(message) = call.bucket.no_multi_delete() {
            return Err(S3Error::forbidden("AccessDenied", message).into());
        }
        let body = Self::read(call, MAX_XML_BODY).await?;
        let md5 = base64_encode(&Md5::digest(&body));
        let headers = vec![("content-type".into(), "application/xml".into()), ("content-md5".into(), md5)];
        let hash = hex::encode(<Sha256 as sha2::Digest>::digest(&body));
        let params: Params = [("delete".to_owned(), String::new())].into_iter().collect();
        let errors = BodyError::default();
        let upstream = self.send(call, "POST", None, &params, headers, Some(body.into()), &hash, &errors).await?;
        Self::relay(call, upstream).await
    }

    // ------------------------------------------------------------------ objects

    async fn object_op(&self, call: &mut Call<'_>, host: Option<String>) -> Result<Response<Body>, Failure> {
        let method = call.method;
        let errors = BodyError::default();
        if method == "GET" || method == "HEAD" {
            if call.params.contains_key("uploadId") && method == "GET" {
                Self::only(call, &LIST_PARTS_PARAMS)?;
                let upstream =
                    self.send(call, "GET", Some(&call.key), &call.params, vec![], None, EMPTY_SHA256, &errors).await?;
                return self.renamed(call, upstream, None).await;
            }
            Self::only(call, &GET_PARAMS)?;
            let headers = Self::forwarded(call)?;
            let upstream =
                self.send(call, method, Some(&call.key), &call.params, headers, None, EMPTY_SHA256, &errors).await?;
            return Self::relay(call, upstream).await;
        }
        Self::writable(call)?;
        self.guarded(call).await?;
        let copy = call.header("x-amz-copy-source").is_some();
        if method == "PUT" {
            if call.params.contains_key("uploadId") || call.params.contains_key("partNumber") {
                Self::only(call, &UPLOAD_PART_PARAMS)?;
            } else {
                Self::only(call, &[])?;
            }
            // UploadPartCopy and CopyObject, else UploadPart and PutObject.
            return if copy { self.copy(call).await } else { self.put(call).await };
        }
        if method == "POST" {
            if call.keys_are(&["uploads"]) {
                let params: Params = [("uploads".to_owned(), String::new())].into_iter().collect();
                let headers = Self::forwarded(call)?;
                let upstream =
                    self.send(call, "POST", Some(&call.key), &params, headers, None, EMPTY_SHA256, &errors).await?;
                return self.renamed(call, upstream, None).await;
            }
            if call.keys_are(&["uploadId"]) {
                let body = Self::read(call, MAX_XML_BODY).await?;
                let mut headers: IndexMap<String, String> = Self::forwarded(call)?.into_iter().collect();
                headers.insert("content-length".into(), body.len().to_string());
                headers.shift_remove("x-amz-sdk-checksum-algorithm");
                let hash = hex::encode(<Sha256 as sha2::Digest>::digest(&body));
                let upstream = self
                    .send(
                        call,
                        "POST",
                        Some(&call.key),
                        &call.params,
                        headers.into_iter().collect(),
                        Some(body.into()),
                        &hash,
                        &errors,
                    )
                    .await?;
                let base = self.public_url.clone().unwrap_or_else(|| format!("http://{}/", host.unwrap_or_default()));
                return self.renamed(call, upstream, Some(&base)).await;
            }
        }
        if method == "DELETE" && (call.params.is_empty() || call.keys_are(&["uploadId"])) {
            let upstream =
                self.send(call, "DELETE", Some(&call.key), &call.params, vec![], None, EMPTY_SHA256, &errors).await?;
            return Self::relay(call, upstream).await;
        }
        Err(S3Error::not_implemented("this operation is not supported").into())
    }

    /// Refuse a write under a guard of the bucket without a grant for it (047, D305).
    async fn guarded(&self, call: &mut Call<'_>) -> Result<(), Failure> {
        let write = Write::of(call.method, call.keys_are(&["uploadId"]), call.header("x-amz-copy-source").is_some());
        let principal = call.caller.key.principal.clone();
        let decide = |tenant: &Tenant| match tenant.buckets.get(&call.bucket.name) {
            Some(bucket) => tenant.write(bucket, &principal, &call.key, write),
            None => Decision::NoGrant("Access Denied".into()), // deleted just now
        };
        // What refuses it now may be out of date, unless no grant would do.
        let found = self
            .directory
            .find(&mut call.caller, |tenant| Some(decide(tenant)).filter(|d| !matches!(d, Decision::NoGrant(_))))
            .await?;
        match found.unwrap_or_else(|| decide(&call.caller.tenant.value)) {
            Decision::Allowed(grants) => {
                self.directory.used_grants(&call.caller.key.tenant, grants, unix_now());
                Ok(())
            }
            Decision::NoGrant(message) | Decision::Never(message) => {
                Err(S3Error::forbidden("AccessDenied", message).into())
            }
        }
    }

    /// PutObject and UploadPart, streamed.
    async fn put(&self, call: &mut Call<'_>) -> Result<Response<Body>, Failure> {
        let length = Self::length(call)?;
        let headers = Self::forwarded(call)?;
        let errors = BodyError::default();
        let body = if length > 0 { Self::body(call, &errors)? } else { reqwest::Body::from(Bytes::new()) };
        let hash = Self::upstream_hash(call);
        let upstream =
            self.send(call, "PUT", Some(&call.key), &call.params, headers, Some(body), &hash, &errors).await?;
        Self::relay(call, upstream).await
    }

    /// CopyObject and UploadPartCopy, from a bucket of the same tenant.
    async fn copy(&self, call: &mut Call<'_>) -> Result<Response<Body>, Failure> {
        let header = call.header("x-amz-copy-source").unwrap_or_default();
        let source = sigv4::unquote(header);
        let source = source.trim_start_matches('/');
        let (source, version) = source.split_once('?').unwrap_or((source, ""));
        let (source_bucket, source_key) = source.split_once('/').unwrap_or((source, ""));
        if !version.is_empty() {
            return Err(S3Error::not_implemented("copying a version of an object is not supported").into());
        }
        if dotted(source_key) {
            return Err(dotted_key().into());
        }
        let found = match source_key {
            "" => None,
            _ => self.directory.find(&mut call.caller, |t| t.bucket(source_bucket).cloned()).await?,
        };
        let Some(found) = found else {
            return Err(S3Error::new("NoSuchBucket", "The specified bucket does not exist", 404).into());
        };
        // Finding the source may have read the tenant again, which may no longer allow the write.
        self.guarded(call).await?;
        let mut headers = Self::forwarded(call)?;
        headers.retain(|(n, _)| n != "x-amz-copy-source");
        headers.push(("x-amz-copy-source".into(), uri_encode(&format!("/{}/{source_key}", found.upstream_name), true)));
        let errors = BodyError::default();
        let upstream =
            self.send(call, "PUT", Some(&call.key), &call.params, headers, None, EMPTY_SHA256, &errors).await?;
        self.renamed(call, upstream, None).await
    }
}

/// The S3 operation a request asks for, whether or not it's supported: the name of its span.
fn operation(parts: &Parts) -> &'static str {
    let path = sigv4::unquote(parts.uri.path());
    let (bucket, key) = path.trim_start_matches('/').split_once('/').unwrap_or((path.trim_start_matches('/'), ""));
    let query = parts.uri.query().unwrap_or_default();
    let has = |name: &str| query.split('&').any(|p| p.split('=').next() == Some(name));
    let copy = parts.headers.contains_key("x-amz-copy-source");
    match (parts.method.as_str(), bucket.is_empty(), key.is_empty()) {
        ("OPTIONS", ..) => "Preflight",
        ("GET", true, _) => "ListBuckets",
        ("HEAD", false, true) => "HeadBucket",
        ("GET", false, true) if has("location") => "GetBucketLocation",
        ("GET", false, true) => "ListObjects",
        ("POST", false, true) if has("delete") => "DeleteObjects",
        ("GET", false, false) if has("uploadId") => "ListParts",
        ("GET", false, false) => "GetObject",
        ("HEAD", false, false) => "HeadObject",
        ("PUT", false, false) if has("uploadId") => {
            if copy {
                "UploadPartCopy"
            } else {
                "UploadPart"
            }
        }
        ("PUT", false, false) => {
            if copy {
                "CopyObject"
            } else {
                "PutObject"
            }
        }
        ("POST", false, false) if has("uploads") => "CreateMultipartUpload",
        ("POST", false, false) if has("uploadId") => "CompleteMultipartUpload",
        ("DELETE", false, false) if has("uploadId") => "AbortMultipartUpload",
        ("DELETE", false, false) => "DeleteObject",
        _ => "Other",
    }
}

/// Whether a part of `key` is `.` or `..`. URL parsers resolve those, so the storage could be asked
/// for another object than the one that was checked.
fn dotted(key: &str) -> bool {
    key.split('/').any(|part| part == "." || part == "..")
}

fn dotted_key() -> S3Error {
    S3Error::new("InvalidArgument", "Object keys with . or .. between slashes are not supported", 400)
}

fn base64_encode(data: &[u8]) -> String {
    use base64::Engine;
    base64::engine::general_purpose::STANDARD.encode(data)
}

/// The answer to a CORS preflight from `origin`: the methods S3 clients use, and the headers
/// asked for that are S3's.
fn preflight(request: &HeaderMap, origin: &str) -> HeaderMap {
    let asked = request.get("access-control-request-headers").map(|v| latin1(v.as_bytes())).unwrap_or_default();
    let names: Vec<String> = asked
        .split(',')
        .map(|h| h.trim().to_ascii_lowercase())
        .filter(|name| {
            FORWARD_HEADERS.contains(&name.as_str())
                || FORWARD_PREFIXES.iter().any(|p| name.starts_with(p))
                || name == "authorization"
                || name.starts_with("x-amz-")
        })
        .collect();
    let mut headers = HeaderMap::new();
    insert(&mut headers, "access-control-allow-origin", origin);
    insert(&mut headers, "access-control-allow-methods", "GET, HEAD, PUT, POST, DELETE");
    if !names.is_empty() {
        insert(&mut headers, "access-control-allow-headers", &names.join(", "));
    }
    insert(&mut headers, "access-control-max-age", "3600");
    insert(&mut headers, "vary", "Origin");
    headers
}

/// Read what is left of a request's body, unless more than `limit` bytes are; returns whether it
/// is all read.
async fn discard(mut body: Incoming, limit: usize) -> bool {
    let mut size = 0;
    while let Some(frame) = body.frame().await {
        match frame {
            Ok(frame) => {
                if let Some(data) = frame.data_ref() {
                    size += data.len();
                    if size > limit {
                        return false;
                    }
                }
            }
            Err(_) => return false,
        }
    }
    true
}
