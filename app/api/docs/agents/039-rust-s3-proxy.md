# 039: the S3 proxy in Rust

| | |
| --- | --- |
| Status | built, pending review; not yet deployed |
| Date | 2026-12-03 |
| Builds on | [009](009-s3-proxy.md) (D61: the proxy), [020](020-zero-downtime-deploys.md) (D142: draining, D143: its pool, D145 and D147/D148: startup and contracts) |
| Amends | D143 (one pool for the whole process, not one for each worker) |
| Keeps | every answer the proxy gives, and the Python proxy in `app/api/src/s3_proxy` |

## 1. Goal

The proxy was bound by CPU. Under load, its 4 uvicorn workers kept 4 cores busy while serving
range reads at half the rate NCHC delivers directly, small GETs at a fifth of it, and HEADs at an
eighth. Rewrite it in Rust, unchanged for clients, so S3 throughput is bound by NCHC rather than
by the proxy's cores.

**Out of scope:** removing the Python proxy, and any change to what the proxy accepts or answers.

---

## 2. Design decisions

### D270. The proxy is a Rust binary in an image of its own

`app/s3-proxy` holds a Rust port of `app/api/src/s3_proxy`, module for module (its README maps
them). It is built into `flock-s3` (distroless, with no Python), which `publish-images.yaml` builds
from the same commit as `flock-api` and `flock-ui` and moves `main` on together. Both compose
files run `flock-s3`, `flock-s3-edge` included, from that image.

It reads the same settings, database and channels, serves the same port and `/healthz`, and
passes the same tests. `FLOCK_TEST_S3_PROXY` makes each test's flock spawn the binary in place of
the in-process proxy. The pull-request workflow runs the S3 tests that way, so the two stay
equal. The Python proxy stays as the reference that the tests define, and its `upstream.py` is
the API's client for creating and purging buckets.

Measured against NCHC, with each proxy pinned to 4 cores, the Rust proxy matched direct
throughput within NCHC's run-to-run variation in every scenario. It used 1.7–2.4× less CPU per
byte on large and ranged transfers, and 10–19× less per small GET or HEAD. It had no HEAD errors, where
Python's httpx pool answered 503 after about 60 s. Results are in
`app/s3-proxy/README.md`.

### D271. One process: workers are threads and share one pool

The Python proxy ran one process per core, each with its own pool, cache and `LISTEN`
connection. The Rust proxy is one process on a multi-threaded runtime:
- `FLOCK_S3_WORKERS` (or `--workers`) is its thread count, so still how many cores it can use.
- `FLOCK_S3_POOL_SIZE` is the whole process's pool, defaulting to 16 (from 4 per worker). The
  cache is shared, so a key read once serves every thread.
- It keeps one `LISTEN` connection, and registers one `flock_instances` row.

`flock-s3` keeps 4 threads, beside the API and PostgreSQL on the manager. `flock-s3-edge`
defaults to 6 (`FLOCK_S3_EDGE_WORKERS`), so an 8-core edge node keeps 2 for its Traefik, which
terminates TLS. Each proxy holds at most 17 connections, where 4 Python workers held 20.

### D272. Draining and the health check are built in

`--drain SECONDS` (or `FLOCK_S3_DRAIN_SECONDS`) does what `python -m app.api.src.s3_proxy.drain`
did: on `SIGTERM`, `/healthz` answers 503 for that long while the proxy keeps serving, then it
stops taking connections and waits for open ones, as D142 expects. `flock-s3-edge` passes
`--drain 5`.

The image has no Python or curl, so `flock-s3-proxy healthcheck` replaces the compose files'
`python -c urllib…` check. It exits 0 when `/healthz` on `FLOCK_S3_PORT` answers 200.

### D273. The binary knows its release's migrations from its build

The proxy registers the highest migration it knows, which contract migrations wait for (D147).
`build.rs` reads it from `app/api/src/db/migrations` when the binary is built, so the image is
built from the repository root. A proxy started before the API applied what it reads fails to
register and exits, and Swarm restarts it (D145, D148), as the Python workers did.

---

## 3. Rolling out and back

Deploying this changes `flock-s3` and `flock-s3-edge` to the new image. The tasks start first and
drain as before, so the switch is a normal redeploy. To return to the Python proxy, deploy the
previous commit's stack: its compose file names `flock-api` with the uvicorn command.
