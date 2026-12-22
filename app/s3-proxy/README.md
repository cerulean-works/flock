# flock-s3-proxy

Flock's S3 proxy (D61, D270) and the private API Flock manages it through
([047](../api/docs/agents/047-s3-proxy-owns-its-keys.md)), in one binary:

- **`flock-s3-proxy`** stands in front of one upstream S3 server (NCHC's Ceph in production).
  Clients sign requests with a key of the proxy's. It checks the key and what it may do, and
  sends the request on, signed with the one key of the upstream.
- **`flock-s3-proxy admin`** issues and revokes keys, and takes each tenant's principals,
  buckets, guards and grants. It isn't for clients: keep it on a private network.

Both use a database of their own, and apply `migrations/` to it when they start. They know
nothing of Flock's database, nor of its models or projects.

| Module | |
|---|---|
| `proxy.rs` | routing, operations, CORS |
| `policy.rs` | tenants: buckets, and the guards and grants that decide on writes (D305) |
| `directory.rs` | keys and tenants in memory: looking them up once, and doing without the database (D307) |
| `bus.rs` | `LISTEN flock_s3`, with reconnects |
| `admin.rs` | the admin API (D306) |
| `db.rs` | connections, timeouts, migrations |
| `sigv4.rs` | checking SigV4 (header and presigned), signing upstream requests |
| `chunked.rs` | aws-chunked bodies with an unsigned checksum trailer |
| `s3xml.rs` | errors, ListBuckets, and renaming the upstream bucket in XML answers |
| `upstream.rs` | requests to the upstream |
| `server.rs` | starting, accepting connections, draining on SIGTERM |

## Running

The proxy:

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_S3_DATABASE_URL` | required | the proxy's own database |
| `FLOCK_S3_LISTEN_DATABASE_URL` | the same | for the listening connection, to bypass a pooler |
| `FLOCK_S3_UPSTREAM_{ENDPOINT,ACCESS_KEY_ID,SECRET_ACCESS_KEY}` | required | the upstream S3 server |
| `FLOCK_S3_UPSTREAM_REGION` | `us-east-1` | its region |
| `FLOCK_S3_PUBLIC_URL` | the request's host | the proxy's address in answers that hold a link |
| `FLOCK_WEB_URL` | none | the dashboard, whose pages may call the proxy from a browser |
| `FLOCK_S3_HOST`, `FLOCK_S3_PORT` | `0.0.0.0`, 8090 | where it listens (or `--host`, `--port`) |
| `FLOCK_S3_WORKERS` | every core | threads serving requests (or `--workers`) |
| `FLOCK_S3_POOL_SIZE` | 16 | database connections, besides the listening one. At most 12 look up keys |
| `FLOCK_S3_DRAIN_SECONDS` | 0 | on SIGTERM, how long `/healthz` fails while it keeps serving, before it stops taking connections (or `--drain`). `/healthz` also fails while `FLOCK_DRAIN_MARKER` exists |
| `FLOCK_S3_ACCESS_LOG` | off | a log line for every request; failed and slow ones are always logged |
| `FLOCK_S3_STATS_SECONDS` | 30 | seconds between stats lines (0: none) |
| `FLOCK_S3_SLOW_SECONDS` | 10 | a request whose answer takes this long to start is logged as slow |
| `FLOCK_S3_TEST_HOOKS` | off | test-only endpoints: `/_flock/notifications`, and `/_flock/flush`, which writes when keys and grants were last used. Never in production |
| `FLOCK_LOG_LEVEL` | `info` | |

`admin` needs no upstream:

| Variable | Default | Meaning |
|---|---|---|
| `FLOCK_S3_DATABASE_URL` | required | the same database |
| `FLOCK_S3_ADMIN_TOKEN` | required | what callers present as `Authorization: Bearer …` |
| `FLOCK_S3_HOST`, `FLOCK_S3_ADMIN_PORT` | `0.0.0.0`, 8091 | where it listens (or `--host`, `--port`) |
| `FLOCK_LOG_LEVEL` | `info` | |

- **Starting.** The proxy listens at once, and answers 503 while it waits for its database, for as
  long as that takes: until it can be reached, its role and the database exist, and it's migrated.
  It logs the reason at once, then every 30 seconds. `admin` gives up after 30 seconds and exits
  with an error, to be started again. So do both at once if a setting is missing or wrong. Whichever
  comes first applies the migrations, and a database that a later release migrated is fine. The role
  in the URL has to own the database.
- **Health.** `flock-s3-proxy healthcheck` exits 0 if the proxy's `/healthz` answers 200, and
  `healthcheck --admin` checks the admin API's. The proxy's answers 503 until `POST /v1/ready`,
  and so does every S3 request. It is healthy from then on, even if the database goes away. The admin API's needs the database.

## Without the database

A key and a tenant are used for 5 minutes before they're read again, and dropped as soon as a
notification says they changed. Without the listening connection they're read again after 10
seconds. If the database can't be reached then, they are used until 15 minutes after they were
last read. What isn't in memory gets `503 ServiceUnavailable`, and `503 SlowDown` if too many
lookups are waiting. Clients retry both.

## Logs

The proxy logs `key=value` lines (see D274 for what each holds):

- **`request`**: one per request, once its answer ends. Every answer carries its `id` as
  `x-amz-request-id`, and every S3 error as `RequestId`, so a client's error leads to it. 5xx
  answers and streams the storage backend broke are WARN. Other errors and slow answers are
  INFO. The rest are DEBUG unless `FLOCK_S3_ACCESS_LOG` is on.
- **`stats`**: counters for the last period, and gauges: connections, active requests, open
  files against `fd_limit`, and the database pool. `lookups` counts reads of keys and tenants,
  `stale` requests that used one the database couldn't confirm, and `refused_lookups` those
  told to slow down. It's a WARN when something refuses requests, or is about to.
- **Startup**: the version (commit), the settings, and the open-file limit, which the proxy
  raises from the container's soft limit to its hard one.

To find a request, a client's errors, or the stats, from the manager:

```sh
docker service logs flock-stack-joyfoh_flock-s3-edge 2>&1 | grep 'id=<x-amz-request-id>'
docker service logs --since 10m flock-stack-joyfoh_flock-s3-edge 2>&1 | grep -E ' WARN | status=5'
docker service logs --since 10m flock-stack-joyfoh_flock-s3-edge 2>&1 | grep ' stats '
```

## Building

The image: `docker build -f app/s3-proxy/Dockerfile -t flock-s3 .`, from the repository root. The
binary, without Rust on the machine:

```sh
docker run --rm -u $(id -u):$(id -g) -e CARGO_HOME=/cargo -v $HOME/.cargo-docker:/cargo \
  -v $PWD/app/s3-proxy:/src -w /src rust:1-slim-bookworm cargo build --release
```

## Testing

`cargo test --release` runs the unit tests. With a PostgreSQL to make databases on, it also tests
the directory, the admin API, the migrations and the binary:

```sh
docker run -d --name s3-test-pg -e POSTGRES_PASSWORD=t -p 127.0.0.1:55600:5432 postgres:18
FLOCK_S3_TEST_DATABASE_URL=postgresql://postgres:t@127.0.0.1:55600/postgres cargo test --release
```

Without it those tests pass with a line that says `SKIPPED` (`--nocapture` shows it).

Flock's own S3 tests (`tests/s3`, and those in `tests/app` and `tests/cli` that write through the
proxy) run this binary too: the one `FLOCK_TEST_S3_PROXY` names, else one they build with `cargo`,
or with Docker if there's no Rust. They keep it in `~/.cache/flock-tests` until the sources change
(D310).

`tests/s3/test_old_proxy.py` compares its answers with those of the proxy before 047. It runs only
when `FLOCK_TEST_OLD_S3_PROXY` names that one, and says how to build it.

With `FLOCK_TEST_S3_ENDPOINT`, `FLOCK_TEST_S3_ACCESS_KEY` and `FLOCK_TEST_S3_SECRET_KEY` too,
they run against a real S3 server instead of moto.

## Benchmarking

`bench/setup.py up` starts a throwaway PostgreSQL, makes a key and a bucket through the admin API,
and creates an upstream bucket `flock-bench-…` (from `FLOCK_S3_UPSTREAM_*`).
`bench/run.py` then runs the proxy pinned to some cores and drives it with
`flock-s3-bench` (this crate's load generator) from the others, recording throughput, latency,
and the proxy's CPU time and memory. `bench/setup.py down` deletes the bucket and the database.

### Results (2026-12-03, NCHC, 16-core host)

These compare it with the Python proxy it replaced, which is gone (D310).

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
