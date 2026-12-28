//! Metrics (053), sent to a collector over OTLP when one is set. Labels take few values: never a
//! bucket, key or client, since each combination is a series that is stored.

use std::sync::atomic::{AtomicI64, AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use deadpool_postgres::Pool;
use opentelemetry::KeyValue;
use opentelemetry::metrics::{Histogram, Meter, MeterProvider};
use opentelemetry_otlp::{MetricExporter, WithHttpConfig};
use opentelemetry_sdk::metrics::SdkMeterProvider;
use tokio::runtime::Handle;

use crate::directory::Directory;
use crate::telemetry::{self, STATS};
use crate::traces::{self, Collector};

/// Seconds, as in the API's metrics.
const WAITS: [f64; 14] = [0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0];

struct Instruments {
    meter: Meter,
    answers: Histogram<f64>,
    upstream: Histogram<f64>,
    admin: Histogram<f64>,
}

static INSTRUMENTS: OnceLock<Instruments> = OnceLock::new();

/// Send metrics every minute, or as the standard `OTEL_*` variables say, if they name a collector.
pub fn start(service: &'static str, runtime: &Handle) -> Option<SdkMeterProvider> {
    if !traces::exports("METRICS") {
        return None;
    }
    let exporter = Collector::new("metrics", runtime)
        .and_then(|collector| Ok(MetricExporter::builder().with_http().with_http_client(collector).build()?));
    let exporter = match exporter {
        Ok(exporter) => exporter,
        Err(e) => {
            tracing::error!(error = format!("{e:#}"), "can't send metrics");
            return None;
        }
    };
    let provider =
        SdkMeterProvider::builder().with_resource(traces::resource(service)).with_periodic_exporter(exporter).build();
    let meter = provider.meter("flock-s3");
    let seconds = |name: &'static str, description: &'static str| {
        meter.f64_histogram(name).with_unit("s").with_description(description).with_boundaries(WAITS.to_vec()).build()
    };
    let _ = INSTRUMENTS.set(Instruments {
        answers: seconds("flock.s3.answer.duration", "Time until an answer's headers were ready."),
        upstream: seconds("http.client.request.duration", "Time until the storage backend's headers came."),
        admin: seconds("http.server.request.duration", "Duration of admin API requests."),
        meter,
    });
    Some(provider)
}

/// Send the last values.
pub fn stop(provider: Option<SdkMeterProvider>) {
    if let Some(provider) = provider
        && let Err(e) = provider.shutdown_with_timeout(traces::FLUSH)
    {
        tracing::warn!(error = %e, "could not send the last metrics");
    }
}

/// `method`, of the few there are: clients can send any text.
fn known(method: &str) -> &'static str {
    ["GET", "HEAD", "PUT", "POST", "DELETE", "OPTIONS"].into_iter().find(|m| *m == method).unwrap_or("_OTHER")
}

fn answer(method: &str, status: u16) -> [KeyValue; 2] {
    [KeyValue::new("http.request.method", known(method)), KeyValue::new("http.response.status_code", i64::from(status))]
}

/// The proxy answered a request. Not how long sending the body took, which is up to its size and
/// the client.
pub fn answered(method: &str, status: u16, took: Duration) {
    if let Some(instruments) = INSTRUMENTS.get() {
        instruments.answers.record(took.as_secs_f64(), &answer(method, status));
    }
}

/// The admin API answered a request.
pub fn admin(method: &str, route: Option<&'static str>, status: u16, took: Duration) {
    if let Some(instruments) = INSTRUMENTS.get() {
        let [method, status] = answer(method, status);
        let labels = [method, status, KeyValue::new("http.route", route.unwrap_or("(none)"))];
        instruments.admin.record(took.as_secs_f64(), &labels);
    }
}

/// The storage backend answered with a status, or failed in some way.
pub fn upstream(method: &str, outcome: Result<u16, &'static str>, took: Duration) {
    if let Some(instruments) = INSTRUMENTS.get() {
        let outcome = match outcome {
            Ok(status) => KeyValue::new("http.response.status_code", i64::from(status)),
            Err(kind) => KeyValue::new("error.type", kind),
        };
        let labels =
            [KeyValue::new("peer.service", "s3"), KeyValue::new("http.request.method", known(method)), outcome];
        instruments.upstream.record(took.as_secs_f64(), &labels);
    }
}

/// Export the counters and gauges of the stats line, read when metrics are sent.
pub fn observe(pool: Pool, directory: Arc<Directory>) {
    let Some(Instruments { meter, .. }) = INSTRUMENTS.get() else {
        return;
    };
    let counter = |name: &'static str, unit: &'static str, value: &'static AtomicU64| {
        let counter = meter.u64_observable_counter(name).with_unit(unit);
        counter.with_callback(move |observer| observer.observe(value.load(Relaxed), &[])).build();
    };
    counter("flock.s3.sent", "By", &STATS.bytes_out);
    counter("flock.s3.accept.errors", "{error}", &STATS.accept_errors);
    let gauge = |name: &'static str, unit: &'static str, value: &'static AtomicI64| {
        let gauge = meter.i64_observable_gauge(name).with_unit(unit);
        gauge.with_callback(move |observer| observer.observe(value.load(Relaxed), &[])).build();
    };
    gauge("flock.s3.connections", "{connection}", &STATS.connections_open);
    gauge("flock.s3.requests.active", "{request}", &STATS.requests_active);
    gauge("flock.s3.upstream.waiting", "{request}", &STATS.upstream_waiting);

    meter
        .u64_observable_counter("flock.s3.answers.cut")
        .with_unit("{answer}")
        .with_description("Answers not sent whole: the client left, or the storage backend failed.")
        .with_callback(|observer| {
            observer.observe(STATS.client_aborts.load(Relaxed), &[KeyValue::new("by", "client")]);
            observer.observe(STATS.stream_errors.load(Relaxed), &[KeyValue::new("by", "storage")]);
        })
        .build();
    meter
        .u64_observable_gauge("process.open_file_descriptor.count")
        .with_unit("{file_descriptor}")
        .with_callback(|observer| observer.observe(telemetry::open_fds() as u64, &[]))
        .build();
    meter
        .u64_observable_gauge("flock.s3.file_descriptors.max")
        .with_unit("{file_descriptor}")
        .with_callback(|observer| observer.observe(STATS.fd_limit.load(Relaxed), &[]))
        .build();
    let (status, max) = (pool.clone(), pool);
    meter
        .u64_observable_gauge("db.client.connection.count")
        .with_unit("{connection}")
        .with_callback(move |observer| {
            let status = status.status();
            let state = |name: &'static str| [KeyValue::new("db.client.connection.state", name)];
            observer.observe(status.available as u64, &state("idle"));
            observer.observe(status.size.saturating_sub(status.available) as u64, &state("used"));
        })
        .build();
    meter
        .u64_observable_gauge("db.client.connection.max")
        .with_unit("{connection}")
        .with_callback(move |observer| observer.observe(max.status().max_size as u64, &[]))
        .build();
    let counters = directory.clone();
    meter
        .u64_observable_counter("flock.s3.lookups")
        .with_unit("{lookup}")
        .with_description("Lookups of keys and tenants: sent, answered from memory in an outage, or refused.")
        .with_callback(move |observer| {
            let counters = &counters.counters;
            for (outcome, count) in
                [("sent", &counters.lookups), ("stale", &counters.stale), ("refused", &counters.refused)]
            {
                observer.observe(count.load(Relaxed), &[KeyValue::new("outcome", outcome)]);
            }
        })
        .build();
    meter
        .u64_observable_gauge("flock.s3.listening")
        .with_description("1 while the proxy hears of changes to keys and access.")
        .with_callback(move |observer| observer.observe(u64::from(directory.is_listening()), &[]))
        .build();
}
