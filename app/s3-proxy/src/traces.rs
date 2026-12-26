//! Spans (052, D331), sent to a collector over OTLP when one is set. Without one, none are made.

use std::sync::OnceLock;
use std::time::Duration;

use async_trait::async_trait;
use bytes::Bytes;
use opentelemetry::trace::{SpanBuilder, SpanKind, Status, TraceContextExt, Tracer, TracerProvider};
use opentelemetry::{Context, KeyValue};
use opentelemetry_http::{HttpClient, HttpError};
use opentelemetry_otlp::{SpanExporter, WithHttpConfig};
use opentelemetry_sdk::Resource;
use opentelemetry_sdk::trace::{SdkTracer, SdkTracerProvider};
use parking_lot::Mutex;
use tokio::runtime::Handle;

use crate::db::Trouble;
use crate::telemetry::causes;

/// How long the last spans and metrics may take to be sent before the process ends.
pub const FLUSH: Duration = Duration::from_secs(5);
const TIMEOUT: Duration = Duration::from_secs(10);

static TRACER: OnceLock<SdkTracer> = OnceLock::new();

/// Send spans as the standard `OTEL_*` variables say, if they name a collector.
pub fn start(service: &'static str, runtime: &Handle) -> Option<SdkTracerProvider> {
    if !exports("TRACES") {
        return None;
    }
    let exporter = Collector::new("spans", runtime)
        .and_then(|collector| Ok(SpanExporter::builder().with_http().with_http_client(collector).build()?));
    let exporter = match exporter {
        Ok(exporter) => exporter,
        Err(e) => {
            tracing::error!(error = format!("{e:#}"), "can't send traces");
            return None;
        }
    };
    let provider = SdkTracerProvider::builder().with_resource(resource(service)).with_batch_exporter(exporter).build();
    let _ = TRACER.set(provider.tracer("flock-s3"));
    Some(provider)
}

/// Whether the standard `OTEL_*` variables say where to send `signal`.
pub fn exports(signal: &str) -> bool {
    let set = |name: &str| std::env::var_os(name).is_some();
    let is = |name: &str, value: &str| std::env::var(name).is_ok_and(|given| given.eq_ignore_ascii_case(value));
    (set("OTEL_EXPORTER_OTLP_ENDPOINT") || set(&format!("OTEL_EXPORTER_OTLP_{signal}_ENDPOINT")))
        && !is("OTEL_SDK_DISABLED", "true")
        && !is(&format!("OTEL_{signal}_EXPORTER"), "none")
}

/// Who sends them. `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES` win over the names given
/// here. The instance keeps replicas' metrics apart.
pub fn resource(service: &'static str) -> Resource {
    let given = std::env::var("OTEL_RESOURCE_ATTRIBUTES").unwrap_or_default();
    let mut resource = Resource::builder();
    if let Ok(name) = std::env::var("OTEL_SERVICE_NAME") {
        resource = resource.with_service_name(name);
    } else if !given.contains("service.name=") {
        resource = resource.with_service_name(service);
    }
    if !given.contains("service.instance.id=")
        && let Ok(host) = std::fs::read_to_string("/proc/sys/kernel/hostname")
    {
        resource = resource.with_attribute(KeyValue::new("service.instance.id", host.trim().to_owned()));
    }
    resource.build()
}

/// Send the last spans.
pub fn stop(provider: Option<SdkTracerProvider>) {
    if let Some(provider) = provider
        && let Err(e) = provider.shutdown_with_timeout(FLUSH)
    {
        tracing::warn!(error = %e, "could not send the last spans");
    }
}

/// Sends spans or metrics with the proxy's own HTTP client, on its runtime: they are batched on a
/// thread that has none.
#[derive(Debug)]
pub struct Collector {
    what: &'static str,
    http: reqwest::Client,
    runtime: Handle,
    trouble: Mutex<Trouble>,
}

impl Collector {
    pub fn new(what: &'static str, runtime: &Handle) -> anyhow::Result<Self> {
        // A new connection each time. Sends are a minute apart, which is also how long the
        // collector keeps an idle connection, so it would close many just as they're used again.
        let http = reqwest::Client::builder().timeout(TIMEOUT).pool_max_idle_per_host(0).build()?;
        Ok(Self { what, http, runtime: runtime.clone(), trouble: Mutex::default() })
    }
}

#[async_trait]
impl HttpClient for Collector {
    async fn send_bytes(&self, request: http::Request<Bytes>) -> Result<http::Response<Bytes>, HttpError> {
        let request = reqwest::Request::try_from(request)?;
        let http = self.http.clone();
        let sent = self.runtime.spawn(async move {
            let mut response = http.execute(request).await?;
            let mut answer = http::Response::new(Bytes::new());
            *answer.status_mut() = response.status();
            *answer.headers_mut() = std::mem::take(response.headers_mut());
            // Read to its end, so that the collector can finish its answer.
            while response.chunk().await?.is_some() {}
            Ok::<_, reqwest::Error>(answer)
        });
        // Without the collector's URL, which may hold its token.
        let sent = sent.await?.map_err(reqwest::Error::without_url);
        let error = match &sent {
            Ok(answer) if answer.status().is_success() => None,
            Ok(answer) => Some(format!("it answered {}", answer.status())),
            Err(e) => Some(causes(e)),
        };
        let mut trouble = self.trouble.lock();
        match error {
            Some(error) if trouble.is_news(&error) => {
                tracing::warn!(error, what = self.what, "sending to the collector failed; dropping some")
            }
            None if trouble.over() => tracing::info!(what = self.what, "the collector answers again"),
            _ => {}
        }
        Ok(sent?)
    }
}

/// The context of a request, with a span for it if spans are made. `parent` is the caller's.
pub fn server(parent: Context, build: impl FnOnce() -> SpanBuilder) -> Context {
    match TRACER.get() {
        Some(tracer) => {
            let span = tracer.build_with_context(build().with_kind(SpanKind::Server), &parent);
            parent.with_span(span)
        }
        None => parent,
    }
}

/// A span within the current request's, if that has one. It ends when the context is dropped.
pub fn child(build: impl FnOnce() -> SpanBuilder) -> Context {
    let Some(tracer) = TRACER.get() else {
        return Context::new();
    };
    Context::map_current(|parent| {
        if parent.span().span_context().is_sampled() {
            parent.with_span(tracer.build_with_context(build(), parent))
        } else {
            Context::new()
        }
    })
}

/// Mark a span as failed. Only the kind of error: its text may hold an object's key, and is in
/// the log line with the same trace id.
pub fn fail(context: &Context, kind: impl Into<String>) {
    let span = context.span();
    span.set_attribute(KeyValue::new("error.type", kind.into()));
    span.set_status(Status::error(""));
}
