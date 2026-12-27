//! The real S3 server (Ceph RGW in production), reached path-style with the global key.

use std::sync::atomic::Ordering::Relaxed;
use std::time::Duration;

use opentelemetry::KeyValue;
use opentelemetry::trace::{SpanBuilder, SpanKind, TraceContextExt};

use crate::config::Settings;
use crate::sigv4::{Signer, uri_encode};
use crate::{metrics, telemetry, traces};

pub struct Upstream {
    client: reqwest::Client,
    endpoint: String,
    host: String,
    /// `host` without its port, for spans.
    address: String,
    pub region: String,
    signer: Signer,
}

/// A header value as the proxy holds it (one char per byte), back to its bytes.
pub fn latin1_bytes(value: &str) -> Vec<u8> {
    value.chars().map(|c| c as u32 as u8).collect()
}

impl Upstream {
    pub fn new(settings: &Settings) -> anyhow::Result<Self> {
        let mut endpoint = settings.upstream_endpoint.clone();
        if !endpoint.contains("://") {
            endpoint = format!("https://{endpoint}");
        }
        let endpoint = endpoint.trim_end_matches('/').to_owned();
        let url = reqwest::Url::parse(&endpoint)?;
        let address = url.host_str().unwrap_or_default().to_owned();
        let mut host = address.clone();
        if let Some(port) = url.port() {
            host = format!("{host}:{port}");
        }
        let client = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(60))
            .read_timeout(Duration::from_secs(300))
            .pool_max_idle_per_host(256)
            // Well below the 10 s after which NCHC closes idle connections: a request sent on one as it
            // closes fails.
            .pool_idle_timeout(Duration::from_secs(5))
            .tcp_nodelay(true)
            .http1_only()
            .build()?;
        Ok(Self {
            client,
            endpoint,
            host,
            address,
            region: settings.upstream_region.clone(),
            signer: Signer::new(
                settings.upstream_access_key_id.clone(),
                settings.upstream_secret_access_key.clone(),
                settings.upstream_region.clone(),
            ),
        })
    }

    /// A request for `bucket` (None: the service) or one of its objects, signed globally.
    #[allow(clippy::too_many_arguments)]
    pub async fn send(
        &self,
        method: &str,
        bucket: Option<&str>,
        key: Option<&str>,
        params: &[(String, String)],
        headers: Vec<(String, String)>,
        body: Option<reqwest::Body>,
        payload_hash: &str,
    ) -> Result<reqwest::Response, reqwest::Error> {
        let mut path = String::from("/");
        if let Some(bucket) = bucket {
            path.push_str(&uri_encode(bucket, false));
            if let Some(key) = key {
                path.push('/');
                path.push_str(&uri_encode(key, true));
            }
        }
        let query: Vec<String> =
            params.iter().map(|(k, v)| format!("{}={}", uri_encode(k, false), uri_encode(v, false))).collect();
        let mut headers = headers;
        // Ask for the bytes as stored: a compressed response would break ranges and lengths.
        headers.push(("accept-encoding".into(), "identity".into()));
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64();
        let signed = self.signer.sign(method, &self.host, &path, params, headers, payload_hash, now);
        let mut url = self.endpoint.clone();
        url.push_str(&path);
        if !query.is_empty() {
            url.push('?');
            url.push_str(&query.join("&"));
        }
        let span = traces::child(|| {
            SpanBuilder::from_name(format!("s3 {method}")).with_kind(SpanKind::Client).with_attributes([
                KeyValue::new("http.request.method", method.to_owned()),
                KeyValue::new("server.address", self.address.clone()),
                KeyValue::new("peer.service", "s3"),
            ])
        });
        let name = method;
        let method = reqwest::Method::from_bytes(method.as_bytes()).expect("a valid method");
        let mut map = reqwest::header::HeaderMap::with_capacity(signed.len());
        for (name, value) in signed {
            let (Ok(name), Ok(value)) = (
                reqwest::header::HeaderName::from_bytes(name.as_bytes()),
                reqwest::header::HeaderValue::from_bytes(&latin1_bytes(&value)),
            ) else {
                continue;
            };
            map.append(name, value);
        }
        let mut request = self.client.request(method, url).headers(map);
        if let Some(body) = body {
            request = request.body(body);
        }
        let started = std::time::Instant::now();
        telemetry::STATS.upstream_waiting.fetch_add(1, Relaxed);
        let sent = request.send().await;
        telemetry::STATS.upstream_waiting.fetch_sub(1, Relaxed);
        let took = started.elapsed();
        match &sent {
            Ok(response) => {
                let status = response.status().as_u16();
                span.span().set_attribute(KeyValue::new("http.response.status_code", i64::from(status)));
                if status >= 500 {
                    traces::fail(&span, status.to_string());
                }
            }
            Err(e) => traces::fail(&span, telemetry::reqwest_kind(e)),
        }
        let outcome = sent.as_ref().map(|r| r.status().as_u16()).map_err(telemetry::reqwest_kind);
        metrics::upstream(name, outcome, took);
        telemetry::note(|info| {
            info.upstream = Some((sent.as_ref().map_or(0, |r| r.status().as_u16()), took));
        });
        sent
    }
}
