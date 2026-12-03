# flock-s3-proxy (Rust)

A port of Flock's S3 proxy (`app/api/src/s3_proxy`, D61) to Rust: per-user keys in front of one
upstream S3 server (NCHC's Ceph in production). It answers clients exactly as the Python proxy does
and passes the same tests (see *Testing*). Only how it runs differs: one process with one
database pool, one cache and one listening connection, serving on every thread, where the Python
proxy runs one uvicorn worker per core, each with its own pool and cache.

| Module | Python counterpart |
|---|---|
| `sigv4.rs` | `sigv4.py`: checking SigV4 (header and presigned), signing upstream requests |
| `directory.rs` | `auth.py`: keys, roles, buckets, live projects and open uploads from Postgres, cached 10 s |
| `bus.rs` | `core/bus.py`: `LISTEN s3_invalidate, flock_model_uploads`, with reconnects |
| `instance.rs` | `db/instances.py`: the `flock_instances` row contract migrations wait for (D147) |
| `chunked.rs` | `chunked.py`: aws-chunked bodies with an unsigned checksum trailer |
| `s3xml.rs` | `s3xml.py`: errors, ListBuckets, and renaming the upstream bucket in XML answers |
| `upstream.rs` | `upstream.py` (`Upstream.send`) |
| `proxy.rs` | `app.py`: routing, operations, CORS, the flock-models and flock-datasets write rules |
| `server.rs` | uvicorn and `drain.py`: serving, and draining on SIGTERM |

The release's highest migration number, which the proxy registers as the migrations it knows, is
read from `app/api/src/db/migrations` at build time (`build.rs`).

## Running

The same `FLOCK_*` variables as the Python proxy: `FLOCK_DATABASE_URL`,
`FLOCK_LISTEN_DATABASE_URL`, `FLOCK_WEB_URL`, `FLOCK_S3_UPSTREAM_{ENDPOINT,REGION,ACCESS_KEY_ID,
SECRET_ACCESS_KEY}`, `FLOCK_S3_PUBLIC_URL`, `FLOCK_LOG_LEVEL`. Some mean something slightly
different, or are new:

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_S3_WORKERS` | every core | threads serving requests (Python: uvicorn worker processes) |
| `FLOCK_S3_POOL_SIZE` | 16 | database connections of the process (Python: 4 for each worker) |
| `FLOCK_S3_HOST`, `FLOCK_S3_PORT` | `0.0.0.0`, 8090 | where it listens (or `--host`, `--port`) |
| `FLOCK_S3_DRAIN_SECONDS` | 0 | on SIGTERM, how long `/healthz` fails while it keeps serving, before it stops taking connections (what `python -m app.api.src.s3_proxy.drain` does). `/healthz` also fails while `FLOCK_DRAIN_MARKER` exists |
| `FLOCK_S3_ACCESS_LOG` | off | a log line for every request; failed and slow ones are always logged |
| `FLOCK_S3_STATS_SECONDS` | 30 | seconds between stats lines (0: none) |
| `FLOCK_S3_SLOW_SECONDS` | 10 | a request whose answer takes this long to start is logged as slow |
| `FLOCK_S3_TEST_HOOKS` | off | test-only endpoints (`/_flock/notifications`, `/_flock/flush`); never in production |

`flock-s3-proxy healthcheck` exits 0 if `/healthz` answers 200, for the image's health check.

## Logs

The proxy logs `key=value` lines (see D274 for what each holds):

- **`request`**: one per request, once its answer ends. Every answer carries its `id` as
  `x-amz-request-id`, and every S3 error as `RequestId`, so a client's error leads to it. 5xx
  answers and streams the storage backend broke are WARN. Other errors and slow answers are
  INFO. The rest are DEBUG unless `FLOCK_S3_ACCESS_LOG` is on.
- **`stats`**: counters for the last period, and gauges: connections, active requests, open
  files against `fd_limit`, and the database pool. It's a WARN when something is about to
  refuse requests.
- **Startup**: the version (commit), the settings, and the open-file limit, which the proxy
  raises from the container's soft limit to its hard one.

To find a request, a client's errors, or the stats, from the manager:

```sh
docker service logs flock-stack-joyfoh_flock-s3-edge 2>&1 | grep 'id=<x-amz-request-id>'
docker service logs --since 10m flock-stack-joyfoh_flock-s3-edge 2>&1 | grep -E ' WARN | status=5'
docker service logs --since 10m flock-stack-joyfoh_flock-s3-edge 2>&1 | grep ' stats '
```

## Building

This machine has no C toolchain headers, so build in Docker (the image does the same):

```sh
docker build -f app/s3-proxy/Dockerfile -t flock-s3 .          # from the repository root
# or, for a binary in app/s3-proxy/target/release:
docker run --rm -u $(id -u):$(id -g) -e CARGO_HOME=/cargo -v $HOME/.cargo-docker:/cargo \
  -v $PWD/app:/app -w /app/s3-proxy rust:1-slim-bookworm cargo build --release
```

`cargo test --release` runs the unit tests (AWS's SigV4 example, the chunked decoder, XML).

## Testing

`FLOCK_TEST_S3_PROXY=<path to flock-s3-proxy>` makes every test flock run the Rust binary in
place of the in-process Python proxy, so the proxy tests run against it unchanged:

```sh
FLOCK_TEST_S3_PROXY=$PWD/app/s3-proxy/target/release/flock-s3-proxy \
  uv run pytest tests/s3 tests/app/test_models.py tests/app/test_s3_objects.py
```

With `FLOCK_TEST_S3_ENDPOINT`, `FLOCK_TEST_S3_ACCESS_KEY` and `FLOCK_TEST_S3_SECRET_KEY` too,
they run against a real S3 server instead of moto.

## Benchmarking

`bench/setup.py up` starts a throwaway PostgreSQL with Flock's migrations, seeds an org, a key and
a bucket, and creates an upstream bucket `flock-bench-…` (from `FLOCK_S3_UPSTREAM_*`).
`bench/run.py` then runs each proxy pinned to the same cores and drives it with
`flock-s3-bench` (this crate's load generator) from the others, recording throughput, latency,
and the proxy's CPU time and memory. `bench/setup.py down` deletes the bucket and the database.

### Results (2026-12-03, NCHC, 16-core host)

Each proxy was pinned to cores 0–3 (production's 4 workers), or to core 0 for "Rust, 1 thread",
with the load generator on the other 12 cores. Each figure is the mean of 20-second windows
over two to five runs. "cores" is the proxy's CPU time divided by wall time.

| Scenario | Direct | Python, 4 workers | Rust, 4 threads | Rust, 1 thread |
|---|---|---|---|---|
| GET 256 MiB ×32 | 1158 MiB/s | 1191 MiB/s · 3.84 cores · 39 stalls >10 s | 1084 MiB/s · 2.01 cores · 9 stalls | 985 MiB/s · 0.81 cores |
| Range GET 1 MiB ×64 | 1216 MiB/s | 583 MiB/s · 3.97 cores | 1182 MiB/s · 2.11 cores | 1029 MiB/s · 0.87 cores |
| GET 64 KiB ×128 | 6106 req/s | 1214 req/s · 3.99 cores | 5696 req/s · 1.79 cores | 4889 req/s · 0.76 cores |
| HEAD ×128 | 6651 req/s | 806 req/s · 2.72 cores · 251 errors | 6684 req/s · 1.21 cores · 0 errors | 6612 req/s · 0.44 cores |
| PUT 64 MiB ×16 | 656 MiB/s | 680 MiB/s · 1.13 cores | 615 MiB/s · 0.63 cores | 656 MiB/s · 0.42 cores |
| PUT 64 MiB aws-chunked ×16 | 625 MiB/s | 652 MiB/s · 1.89 cores | 559 MiB/s · 0.64 cores | 659 MiB/s · 0.52 cores |

- **CPU per unit of work.** Rust uses 1.7× less CPU per GiB on large GETs and plain PUTs, 2.4×
  less on aws-chunked PUTs, 3.8× less on ranges, 10× less per small GET and 19× less per HEAD.
  Most of what remains is kernel TCP time: on ranges, Rust spends 0.6 s of user time per GiB to
  0.9 s of system time.
- **Throughput.** Python is CPU-bound at 4 workers on ranges and small requests, where it reaches
  only 20–50% of direct throughput. Rust stays within 3–7% of direct on 4 threads, and within
  20% on a single core.
- **Uploads and large GETs are bound by NCHC, not the proxy.** Throughput changed over time by up
  to 3.5× for every target alike. Interleaved runs (direct, Rust, Python back to back, 3 cycles)
  put the two proxies within ~10% of each other, with neither consistently ahead. The Rust
  4-thread upload means include one run, outside those cycles, during which NCHC slowed to
  about 110 MiB/s.
- **HEAD errors in Python.** Under concurrent HEADs, httpx sometimes reuses a pooled upstream
  connection that never answers. About 60 s later it fails with `RemoteProtocolError` and the
  client gets a 503. This happened in every Python HEAD run and never with Rust.
- **Memory.** Peak RSS is about 300–330 MiB for Python (4 processes), against 60–140 MiB for Rust.
