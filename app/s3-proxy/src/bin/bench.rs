//! Load generator for the S3 proxy (or any S3 endpoint): concurrent signed GETs, ranged GETs,
//! PUTs (plain or aws-chunked with a CRC32 trailer, as recent SDKs send) and HEADs, reporting
//! throughput and latency as JSON.
//!
//!   flock-s3-bench --endpoint URL --bucket B --mode get|range|put|head --objects N --size BYTES
//!       [--concurrency C] [--duration SECONDS] [--range BYTES] [--chunked] [--prefix P]
//!
//! Credentials come from AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use base64::Engine;
use bytes::{Bytes, BytesMut};
use flock_s3_proxy::sigv4::{EMPTY_SHA256, STREAMING_UNSIGNED_TRAILER, Signer, UNSIGNED_PAYLOAD, uri_encode};
use futures_util::StreamExt;
use rand::{Rng, SeedableRng};

#[derive(Clone)]
struct Args {
    endpoint: String,
    bucket: String,
    mode: String,
    objects: usize,
    size: u64,
    concurrency: usize,
    duration: f64,
    range: u64,
    chunked: bool,
    prefix: String,
    /// For put: write each object once (`objects` requests), not for `duration`.
    once: bool,
}

fn parse() -> Args {
    let mut args = Args {
        endpoint: String::new(),
        bucket: String::new(),
        mode: "get".into(),
        objects: 16,
        size: 64 << 20,
        concurrency: 16,
        duration: 20.0,
        range: 1 << 20,
        chunked: false,
        prefix: "bench/".into(),
        once: false,
    };
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let mut i = 0;
    while i < raw.len() {
        let value = raw.get(i + 1).cloned().unwrap_or_default();
        match raw[i].as_str() {
            "--endpoint" => args.endpoint = value,
            "--bucket" => args.bucket = value,
            "--mode" => args.mode = value,
            "--objects" => args.objects = value.parse().unwrap(),
            "--size" => args.size = value.parse().unwrap(),
            "--concurrency" => args.concurrency = value.parse().unwrap(),
            "--duration" => args.duration = value.parse().unwrap(),
            "--range" => args.range = value.parse().unwrap(),
            "--prefix" => args.prefix = value,
            "--chunked" => {
                args.chunked = true;
                i += 1;
                continue;
            }
            "--once" => {
                args.once = true;
                i += 1;
                continue;
            }
            other => panic!("unknown argument {other}"),
        }
        i += 2;
    }
    args
}

struct Client {
    http: reqwest::Client,
    signer: Signer,
    endpoint: String,
    host: String,
}

impl Client {
    fn request(
        &self,
        method: &str,
        bucket: &str,
        key: &str,
        headers: Vec<(String, String)>,
        hash: &str,
    ) -> reqwest::RequestBuilder {
        let path = format!("/{}/{}", uri_encode(bucket, false), uri_encode(key, true));
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
        let signed = self.signer.sign(method, &self.host, &path, &[], headers, hash, now);
        let mut builder = self.http.request(method.parse().unwrap(), format!("{}{path}", self.endpoint));
        for (name, value) in signed {
            builder = builder.header(name, value);
        }
        builder
    }
}

/// An aws-chunked framing of `data` in 64 KiB chunks with a CRC32 trailer.
fn frame(data: &[u8]) -> Bytes {
    let mut out = BytesMut::with_capacity(data.len() + data.len() / 65536 * 16 + 128);
    for piece in data.chunks(65536) {
        out.extend_from_slice(format!("{:x}\r\n", piece.len()).as_bytes());
        out.extend_from_slice(piece);
        out.extend_from_slice(b"\r\n");
    }
    let crc = base64::engine::general_purpose::STANDARD.encode(crc32fast::hash(data).to_be_bytes());
    out.extend_from_slice(format!("0\r\nx-amz-checksum-crc32:{crc}\r\n\r\n").as_bytes());
    out.freeze()
}

#[derive(Default)]
struct Stats {
    bytes: AtomicU64,
    /// Bytes as they stream (GETs), or as requests finish (PUTs), for the window's throughput.
    moved: AtomicU64,
    requests: AtomicU64,
    errors: AtomicU64,
    latencies: parking_lot::Mutex<Vec<f64>>,
    ttfb: parking_lot::Mutex<Vec<f64>>,
    first_error: parking_lot::Mutex<Option<String>>,
}

impl Stats {
    fn error(&self, e: String) {
        self.errors.fetch_add(1, Ordering::Relaxed);
        self.first_error.lock().get_or_insert(e);
    }
}

fn percentile(sorted: &[f64], p: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    sorted[((sorted.len() - 1) as f64 * p).round() as usize]
}

async fn one(
    client: &Client,
    args: &Args,
    stats: &Stats,
    rng: &mut rand::rngs::StdRng,
    n: u64,
    data: &Bytes,
    framed: &Bytes,
) {
    let index = (n as usize) % args.objects;
    let key = format!("{}obj-{index:05}", args.prefix);
    let started = Instant::now();
    let result: Result<(u64, f64), String> = async {
        let response = match args.mode.as_str() {
            "get" => client.request("GET", &args.bucket, &key, vec![], EMPTY_SHA256).send().await,
            "head" => client.request("HEAD", &args.bucket, &key, vec![], EMPTY_SHA256).send().await,
            "range" => {
                let start = rng.gen_range(0..args.size.saturating_sub(args.range).max(1));
                let range = format!("bytes={start}-{}", start + args.range - 1);
                client.request("GET", &args.bucket, &key, vec![("range".into(), range)], EMPTY_SHA256).send().await
            }
            "put" if args.chunked => {
                let headers = vec![
                    ("content-length".into(), framed.len().to_string()),
                    ("content-encoding".into(), "aws-chunked".into()),
                    ("x-amz-decoded-content-length".into(), data.len().to_string()),
                    ("x-amz-trailer".into(), "x-amz-checksum-crc32".into()),
                    ("x-amz-sdk-checksum-algorithm".into(), "CRC32".into()),
                ];
                client
                    .request("PUT", &args.bucket, &key, headers, STREAMING_UNSIGNED_TRAILER)
                    .body(framed.clone())
                    .send()
                    .await
            }
            "put" => {
                let headers = vec![("content-length".into(), data.len().to_string())];
                client.request("PUT", &args.bucket, &key, headers, UNSIGNED_PAYLOAD).body(data.clone()).send().await
            }
            other => panic!("unknown mode {other}"),
        }
        .map_err(|e| format!("{e:?}"))?;
        let ttfb = started.elapsed().as_secs_f64();
        let status = response.status();
        let mut body = response.bytes_stream();
        let mut read = 0u64;
        while let Some(chunk) = body.next().await {
            let n = chunk.map_err(|e| format!("{e:?}"))?.len() as u64;
            read += n;
            if args.mode != "put" {
                stats.moved.fetch_add(n, Ordering::Relaxed);
            }
        }
        if !status.is_success() {
            return Err(format!("{status} on {key}"));
        }
        let moved = if args.mode == "put" { data.len() as u64 } else { read };
        Ok((moved, ttfb))
    }
    .await;
    match result {
        Ok((moved, ttfb)) => {
            stats.bytes.fetch_add(moved, Ordering::Relaxed);
            if args.mode == "put" {
                stats.moved.fetch_add(moved, Ordering::Relaxed);
            }
            stats.requests.fetch_add(1, Ordering::Relaxed);
            stats.latencies.lock().push(started.elapsed().as_secs_f64());
            stats.ttfb.lock().push(ttfb);
        }
        Err(e) => stats.error(e),
    }
}

#[tokio::main]
async fn main() {
    let args = parse();
    let url = reqwest::Url::parse(&args.endpoint).expect("--endpoint");
    let host = match url.port() {
        Some(port) => format!("{}:{port}", url.host_str().unwrap()),
        None => url.host_str().unwrap().to_owned(),
    };
    let client = Arc::new(Client {
        http: reqwest::Client::builder()
            .pool_max_idle_per_host(1024)
            .tcp_nodelay(true)
            .http1_only()
            .timeout(Duration::from_secs(600))
            .build()
            .unwrap(),
        signer: Signer::new(
            std::env::var("AWS_ACCESS_KEY_ID").expect("AWS_ACCESS_KEY_ID"),
            std::env::var("AWS_SECRET_ACCESS_KEY").expect("AWS_SECRET_ACCESS_KEY"),
            "us-east-1".into(),
        ),
        endpoint: args.endpoint.trim_end_matches('/').to_owned(),
        host,
    });
    let mut data = vec![0u8; if args.mode == "put" { args.size as usize } else { 0 }];
    rand::rngs::StdRng::seed_from_u64(7).fill(&mut data[..]);
    let data = Bytes::from(data);
    let framed = if args.chunked { frame(&data) } else { Bytes::new() };
    let stats = Arc::new(Stats::default());
    let counter = Arc::new(AtomicU64::new(0));
    let started = Instant::now();
    let deadline = started + Duration::from_secs_f64(args.duration);
    let mut workers = Vec::new();
    for w in 0..args.concurrency {
        let (client, args, stats, counter, data, framed) =
            (client.clone(), args.clone(), stats.clone(), counter.clone(), data.clone(), framed.clone());
        workers.push(tokio::spawn(async move {
            let mut rng = rand::rngs::StdRng::seed_from_u64(w as u64);
            loop {
                let n = counter.fetch_add(1, Ordering::Relaxed);
                if args.once && n >= args.objects as u64 {
                    break;
                }
                if !args.once && Instant::now() >= deadline {
                    break;
                }
                one(&client, &args, &stats, &mut rng, n, &data, &framed).await;
            }
        }));
    }
    // Throughput over the window: what moved until the deadline. Requests still running then
    // finish (up to two minutes) for their latencies, and a stuck one shows as a stall.
    let (window_bytes, window_requests) = if args.once {
        (0, 0)
    } else {
        tokio::time::sleep_until(deadline.into()).await;
        (stats.moved.load(Ordering::Relaxed), stats.requests.load(Ordering::Relaxed))
    };
    let mut abandoned = 0;
    let finish = Instant::now() + Duration::from_secs(120);
    for w in workers {
        if tokio::time::timeout_at(finish.into(), w).await.is_err() {
            abandoned += 1;
        }
    }
    let elapsed = started.elapsed().as_secs_f64();
    let window = if args.once { elapsed } else { args.duration };
    let mut latencies = stats.latencies.lock().clone();
    latencies.sort_by(f64::total_cmp);
    let mut ttfb = stats.ttfb.lock().clone();
    ttfb.sort_by(f64::total_cmp);
    let bytes = stats.bytes.load(Ordering::Relaxed);
    let report = serde_json::json!({
        "mode": args.mode,
        "chunked": args.chunked,
        "concurrency": args.concurrency,
        "size": args.size,
        "range": args.range,
        "elapsed_s": elapsed,
        "requests": stats.requests.load(Ordering::Relaxed),
        "errors": stats.errors.load(Ordering::Relaxed),
        "first_error": *stats.first_error.lock(),
        "bytes": bytes,
        "abandoned": abandoned,
        "stalls_over_10s": latencies.iter().filter(|&&l| l > 10.0).count(),
        "max_ms": latencies.last().copied().unwrap_or(0.0) * 1000.0,
        "mib_per_s": if args.once { bytes as f64 / elapsed } else { window_bytes as f64 / window } / (1 << 20) as f64,
        "req_per_s": if args.once { stats.requests.load(Ordering::Relaxed) as f64 / elapsed } else { window_requests as f64 / window },
        "p50_ms": percentile(&latencies, 0.5) * 1000.0,
        "p90_ms": percentile(&latencies, 0.9) * 1000.0,
        "p99_ms": percentile(&latencies, 0.99) * 1000.0,
        "ttfb_p50_ms": percentile(&ttfb, 0.5) * 1000.0,
        "ttfb_p99_ms": percentile(&ttfb, 0.99) * 1000.0,
    });
    println!("{report}");
}
