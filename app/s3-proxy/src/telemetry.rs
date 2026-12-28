//! What the proxy logs to diagnose it in production:
//! - a line per request once its answer is sent, aborted or failed: WARN for 5xx and streams the
//!   storage backend broke, INFO for other errors and slow requests, DEBUG for the rest unless
//!   `FLOCK_S3_ACCESS_LOG` is on, and for /healthz;
//! - every `FLOCK_S3_STATS_SECONDS` a line of counters and gauges (`stats_line`).
//!
//! Every line logged while handling a request carries its id, which answers return as
//! `x-amz-request-id` and S3 errors as `RequestId`, so a client's error leads to its log lines.

use std::pin::Pin;
use std::sync::Arc;
use std::sync::atomic::{AtomicI64, AtomicU64, Ordering::Relaxed};
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body::{Body as _, Frame, SizeHint};
use opentelemetry::trace::TraceContextExt;
use opentelemetry::{Context as Spans, KeyValue};

use crate::proxy::{Body, BoxError};
use crate::{sigv4, traces};

/// Counters (only grow) and gauges (go up and down) for the stats line.
pub struct Stats {
    pub connections_open: AtomicI64,
    pub connections_accepted: AtomicU64,
    pub accept_errors: AtomicU64,
    pub requests_active: AtomicI64,
    pub requests: AtomicU64,
    pub status_2xx: AtomicU64,
    pub status_3xx: AtomicU64,
    pub status_4xx: AtomicU64,
    pub status_404: AtomicU64,
    pub status_5xx: AtomicU64,
    pub upstream_waiting: AtomicI64,
    pub upstream_errors: AtomicU64,
    pub stream_errors: AtomicU64,
    pub client_aborts: AtomicU64,
    pub bytes_out: AtomicU64,
    /// The open-file limit after startup raised it (0: unknown).
    pub fd_limit: AtomicU64,
}

pub static STATS: Stats = Stats {
    connections_open: AtomicI64::new(0),
    connections_accepted: AtomicU64::new(0),
    accept_errors: AtomicU64::new(0),
    requests_active: AtomicI64::new(0),
    requests: AtomicU64::new(0),
    status_2xx: AtomicU64::new(0),
    status_3xx: AtomicU64::new(0),
    status_4xx: AtomicU64::new(0),
    status_404: AtomicU64::new(0),
    status_5xx: AtomicU64::new(0),
    upstream_waiting: AtomicI64::new(0),
    upstream_errors: AtomicU64::new(0),
    stream_errors: AtomicU64::new(0),
    client_aborts: AtomicU64::new(0),
    bytes_out: AtomicU64::new(0),
    fd_limit: AtomicU64::new(0),
};

/// Files this process has open.
pub fn open_fds() -> usize {
    std::fs::read_dir("/proc/self/fd").map(|d| d.count()).unwrap_or(0)
}

/// Raise the soft limit on open files to the hard one, as Go programs do: containers start with
/// a soft limit of 1024, which one process holding every client and upstream connection
/// outgrows. Returns (soft before, soft after, hard).
pub fn raise_fd_limit() -> Option<(u64, u64, u64)> {
    // SAFETY: getrlimit and setrlimit only read and write the struct passed to them.
    unsafe {
        let mut limit = libc::rlimit { rlim_cur: 0, rlim_max: 0 };
        if libc::getrlimit(libc::RLIMIT_NOFILE, &mut limit) != 0 {
            return None;
        }
        let before = limit.rlim_cur;
        if limit.rlim_cur < limit.rlim_max {
            limit.rlim_cur = limit.rlim_max;
            libc::setrlimit(libc::RLIMIT_NOFILE, &limit);
            libc::getrlimit(libc::RLIMIT_NOFILE, &mut limit);
        }
        STATS.fd_limit.store(limit.rlim_cur, Relaxed);
        Some((before, limit.rlim_cur, limit.rlim_max))
    }
}

/// What a request did, filled in as it's handled, and logged once its answer ends.
pub struct Trace {
    pub id: String,
    pub started: Instant,
    pub client: String,
    pub method: String,
    pub path: String,
    pub query: String,
    pub range: Option<String>,
    pub length: Option<String>,
    pub info: parking_lot::Mutex<Info>,
    /// With the request's span, if spans are made. It ends with the answer.
    pub spans: Spans,
}

#[derive(Default)]
pub struct Info {
    pub access_key: Option<String>,
    pub principal: Option<String>,
    /// The bucket, once the caller is known to have it.
    pub bucket: Option<String>,
    /// The storage backend's status, and how long it took to answer the headers.
    pub upstream: Option<(u16, Duration)>,
    /// Why the request failed: the S3 error code and message, or the upstream error.
    pub error: Option<String>,
    /// When the answer's headers were ready.
    pub answered: Option<Duration>,
}

tokio::task_local! {
    pub static TRACE: Arc<Trace>;
}

/// Note something about the request being handled, if there is one.
pub fn note(f: impl FnOnce(&mut Info)) {
    let _ = TRACE.try_with(|trace| f(&mut trace.info.lock()));
}

/// The id of the request being handled.
pub fn request_id() -> Option<String> {
    TRACE.try_with(|trace| trace.id.clone()).ok()
}

pub fn new_request_id() -> String {
    hex::encode(rand::random::<[u8; 8]>()).to_uppercase()
}

/// Milliseconds, to a tenth.
pub fn ms(took: Duration) -> f64 {
    tenths(took.as_secs_f64() * 1000.0)
}

fn tenths(value: f64) -> f64 {
    (value * 10.0).round() / 10.0
}

/// The query with the values of `X-Amz-*` parameters (presigned signatures and credentials) and of
/// older signatures left out.
pub fn loggable_query(query: &str) -> String {
    query
        .split('&')
        .filter(|p| !p.is_empty())
        .map(|p| {
            let name = p.split_once('=').map_or(p, |(n, _)| n);
            let plain = sigv4::unquote(name).to_ascii_lowercase();
            if plain.starts_with("x-amz-") || plain == "signature" { name.to_owned() } else { p.to_owned() }
        })
        .collect::<Vec<_>>()
        .join("&")
}

/// The chain of an error's causes, which reqwest's Display leaves out.
pub fn causes(e: &(dyn std::error::Error + 'static)) -> String {
    let mut out = e.to_string();
    let mut source = e.source();
    while let Some(cause) = source {
        let text = cause.to_string();
        if !out.contains(&text) {
            out.push_str(": ");
            out.push_str(&text);
        }
        source = cause.source();
    }
    out
}

/// What kind of failure a reqwest error is, for logs.
pub fn reqwest_kind(e: &reqwest::Error) -> &'static str {
    if e.is_connect() {
        "connect"
    } else if e.is_timeout() {
        "timeout"
    } else if e.is_body() || e.is_decode() {
        "body"
    } else if e.is_request() {
        "request"
    } else {
        "other"
    }
}

/// How each request is logged once it ends.
#[derive(Clone, Copy)]
pub struct Policy {
    pub access_log: bool,
    pub slow: Duration,
}

/// An answer's body that counts what it sends and logs the request once it ends.
pub struct Logged {
    inner: Body,
    trace: Arc<Trace>,
    status: u16,
    bytes: u64,
    /// The answer's `Content-Length`: hyper drops a body once it has sent that many bytes,
    /// without polling it to its end.
    length: Option<u64>,
    policy: Policy,
    done: bool,
}

impl Logged {
    pub fn new(inner: Body, trace: Arc<Trace>, status: u16, length: Option<u64>, policy: Policy) -> Self {
        STATS.requests_active.fetch_add(1, Relaxed);
        Self { inner, trace, status, bytes: 0, length, policy, done: false }
    }

    /// Whether the whole answer has been sent.
    fn sent(&self) -> bool {
        self.inner.is_end_stream() || self.length.is_some_and(|length| self.bytes >= length)
    }

    fn finish(&mut self, outcome: &str, failure: Option<String>) {
        if self.done {
            return;
        }
        self.done = true;
        STATS.requests_active.fetch_sub(1, Relaxed);
        STATS.requests.fetch_add(1, Relaxed);
        match self.status {
            200..=299 => &STATS.status_2xx,
            300..=399 => &STATS.status_3xx,
            404 => &STATS.status_404,
            400..=499 => &STATS.status_4xx,
            _ => &STATS.status_5xx,
        }
        .fetch_add(1, Relaxed);
        match outcome {
            "aborted" => STATS.client_aborts.fetch_add(1, Relaxed),
            "failed" => STATS.stream_errors.fetch_add(1, Relaxed),
            _ => 0,
        };
        log(&self.trace, self.status, outcome, self.bytes, failure, self.policy);
    }
}

impl http_body::Body for Logged {
    type Data = Bytes;
    type Error = BoxError;

    fn poll_frame(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Result<Frame<Bytes>, BoxError>>> {
        let polled = Pin::new(&mut self.inner).poll_frame(cx);
        match &polled {
            Poll::Ready(Some(Ok(frame))) => {
                if let Some(data) = frame.data_ref() {
                    self.bytes += data.len() as u64;
                    STATS.bytes_out.fetch_add(data.len() as u64, Relaxed);
                }
                if self.length.is_some_and(|length| self.bytes >= length) {
                    self.finish("complete", None);
                }
            }
            Poll::Ready(Some(Err(e))) => {
                let failure = causes(e.as_ref());
                self.finish("failed", Some(failure));
            }
            Poll::Ready(None) => self.finish("complete", None),
            Poll::Pending => {}
        }
        polled
    }

    fn is_end_stream(&self) -> bool {
        self.inner.is_end_stream()
    }

    fn size_hint(&self) -> SizeHint {
        self.inner.size_hint()
    }
}

impl Drop for Logged {
    fn drop(&mut self) {
        // Hyper drops an empty body (HEAD, errors) without polling it, and any other once it has
        // sent its Content-Length; a body dropped before that is a client that went away.
        if self.sent() {
            self.finish("complete", None);
        } else {
            self.finish("aborted", None);
        }
    }
}

fn log(trace: &Trace, status: u16, outcome: &str, bytes: u64, failure: Option<String>, policy: Policy) {
    let info = trace.info.lock();
    let elapsed = trace.started.elapsed();
    let answered = info.answered.unwrap_or(elapsed);
    // A POST's answer is small, and slow only if the storage backend is; how long others take to send
    // is up to the client.
    let took = if trace.method == "POST" { elapsed } else { answered };
    let slow = took >= policy.slow;
    let healthz = trace.path == "/healthz";
    let error = failure.as_deref().or(info.error.as_deref());
    let span = trace.spans.span();
    if span.is_recording() {
        span.set_attributes([
            KeyValue::new("http.response.status_code", i64::from(status)),
            KeyValue::new("http.response.body.size", bytes as i64),
            KeyValue::new("flock.outcome", outcome.to_owned()),
        ]);
        if let Some(bucket) = &info.bucket {
            span.set_attribute(KeyValue::new("flock.bucket", bucket.clone()));
        }
        // An S3 error's code, without its message.
        let kind = info.error.as_deref().map(|e| e.split(':').next().unwrap_or_default());
        if status >= 500 || failure.is_some() {
            traces::fail(&trace.spans, kind.unwrap_or("stream"));
        } else if let Some(kind) = kind {
            span.set_attribute(KeyValue::new("error.type", kind.to_owned()));
        }
        span.end();
    }
    // For the line's trace id.
    let _current = trace.spans.clone().attach();
    macro_rules! line {
        ($level:ident) => {
            tracing::$level!(
                request_id = trace.id,
                client = trace.client,
                method = trace.method,
                path = trace.path,
                query = (!trace.query.is_empty()).then_some(&trace.query),
                range = trace.range,
                length = trace.length.as_deref().and_then(|length| length.parse::<u64>().ok()),
                status,
                outcome,
                bytes,
                headers_ms = ms(answered),
                duration_ms = ms(elapsed),
                upstream_status = info.upstream.map(|(status, _)| status),
                upstream_ms = info.upstream.map(|(_, took)| ms(took)),
                access_key_id = info.access_key,
                principal = info.principal,
                bucket = info.bucket,
                error,
                "request"
            )
        };
    }
    if (status >= 500 && !healthz) || outcome == "failed" {
        line!(warn);
    } else if (status >= 400 && !healthz) || slow || (policy.access_log && !healthz) {
        line!(info);
    } else {
        line!(debug);
    }
}

/// Counter values at the last stats line, to log what changed since.
#[derive(Default, Clone, Copy)]
pub struct Snapshot {
    at: Option<Instant>,
    accepted: u64,
    accept_errors: u64,
    requests: u64,
    s2: u64,
    s3: u64,
    s4: u64,
    s404: u64,
    s5: u64,
    upstream_errors: u64,
    stream_errors: u64,
    aborts: u64,
    bytes: u64,
    invalidations: u64,
    lookups: u64,
    stale: u64,
    refused_lookups: u64,
}

impl Snapshot {
    fn with(gauges: &Gauges) -> Self {
        Self {
            invalidations: gauges.invalidations,
            lookups: gauges.lookups,
            stale: gauges.stale,
            refused_lookups: gauges.refused_lookups,
            ..Self::take()
        }
    }

    pub fn take() -> Self {
        Self {
            at: Some(Instant::now()),
            accepted: STATS.connections_accepted.load(Relaxed),
            accept_errors: STATS.accept_errors.load(Relaxed),
            requests: STATS.requests.load(Relaxed),
            s2: STATS.status_2xx.load(Relaxed),
            s3: STATS.status_3xx.load(Relaxed),
            s4: STATS.status_4xx.load(Relaxed),
            s404: STATS.status_404.load(Relaxed),
            s5: STATS.status_5xx.load(Relaxed),
            upstream_errors: STATS.upstream_errors.load(Relaxed),
            stream_errors: STATS.stream_errors.load(Relaxed),
            aborts: STATS.client_aborts.load(Relaxed),
            bytes: STATS.bytes_out.load(Relaxed),
            ..Self::default()
        }
    }
}

/// What the database pool and directory look like, and count, for the stats line.
pub struct Gauges {
    pub pool_size: usize,
    pub pool_max: usize,
    pub pool_available: usize,
    pub pool_waiting: usize,
    pub listening: bool,
    pub cached: usize,
    pub invalidations: u64,
    pub lookups: u64,
    pub stale: u64,
    pub refused_lookups: u64,
    pub ready: bool,
    pub draining: bool,
}

/// Log the counters since `last`, and the gauges now; returns the new snapshot.
pub fn stats_line(last: Snapshot, gauges: Gauges) -> Snapshot {
    let now = Snapshot::with(&gauges);
    let seconds = last.at.map_or(1.0, |t| t.elapsed().as_secs_f64()).max(0.001);
    let fds = open_fds();
    let limit = STATS.fd_limit.load(Relaxed);
    let line = |level: tracing::Level| {
        macro_rules! emit {
            ($l:ident) => {
                tracing::$l!(
                    connections = STATS.connections_open.load(Relaxed),
                    accepted = now.accepted - last.accepted,
                    accept_errors = now.accept_errors - last.accept_errors,
                    active = STATS.requests_active.load(Relaxed),
                    upstream_waiting = STATS.upstream_waiting.load(Relaxed),
                    requests = now.requests - last.requests,
                    rps = tenths((now.requests - last.requests) as f64 / seconds),
                    s2xx = now.s2 - last.s2,
                    s3xx = now.s3 - last.s3,
                    s404 = now.s404 - last.s404,
                    s4xx = now.s4 - last.s4,
                    s5xx = now.s5 - last.s5,
                    upstream_errors = now.upstream_errors - last.upstream_errors,
                    stream_errors = now.stream_errors - last.stream_errors,
                    aborts = now.aborts - last.aborts,
                    out_mib_s = tenths((now.bytes - last.bytes) as f64 / seconds / 1048576.0),
                    fds,
                    fd_limit = limit,
                    pool_size = gauges.pool_size,
                    pool_max = gauges.pool_max,
                    pool_available = gauges.pool_available,
                    pool_waiting = gauges.pool_waiting,
                    listening = gauges.listening,
                    cached = gauges.cached,
                    invalidations = now.invalidations - last.invalidations,
                    lookups = now.lookups - last.lookups,
                    stale = now.stale - last.stale,
                    refused_lookups = now.refused_lookups - last.refused_lookups,
                    ready = gauges.ready,
                    draining = gauges.draining,
                    "stats"
                )
            };
        }
        if level == tracing::Level::WARN { emit!(warn) } else { emit!(info) }
    };
    // Warn when files run short, or the database can't keep up or be reached: requests are, or
    // soon will be, refused.
    let short = limit > 0 && fds as u64 * 10 >= limit * 8;
    let warn = short
        || gauges.pool_waiting > 0
        || now.stale + now.refused_lookups > last.stale + last.refused_lookups
        || now.accept_errors > last.accept_errors
        || !gauges.listening;
    line(if warn { tracing::Level::WARN } else { tracing::Level::INFO });
    now
}
