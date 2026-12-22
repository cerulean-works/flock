# 039: the S3 proxy in Rust

| | |
| --- | --- |
| Status | deployed 2026-12-03; D274 after its first day in production |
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

### D274. Room for every connection, and logs to diagnose the proxy with

In production, the first day showed the edge proxies running out of files. Containers start
with a soft limit of 1024 open files. The Python proxy had that for each of its 4 processes. The
Rust proxy holds every client and storage connection in one process, and under a heavy Lance
read it hit the limit. It then couldn't accept connections, so its health check failed and
Swarm replaced it every few minutes. While no proxy ran on an edge node, the node's Traefik had
no route and answered 404, which Lance reported as missing files.

- **Files.** At startup the proxy raises its soft limit to the hard limit, as Go programs do, and
  warns if that's under 65,536. Both proxy services also set `nofile` to 1,048,576 in the compose
  files.
- **A line per request**, once its answer ends. It has the request's id, the client, method,
  path, query (without `X-Amz-*` values), range, status, how it ended (`complete`, `aborted` by
  the client, or `failed` mid-stream), bytes sent, time to headers and in all, the storage
  backend's status and time, the key, org and user, and the error. Answers carry the id as
  `x-amz-request-id`, and S3 errors as `RequestId`. The line is a WARN for a 5xx answer or a
  stream the backend broke, and INFO for other errors and for answers slower than
  `FLOCK_S3_SLOW_SECONDS` (10) to start. Other requests are DEBUG, or INFO with
  `FLOCK_S3_ACCESS_LOG`.
- **A stats line** every `FLOCK_S3_STATS_SECONDS` (30), with the period's requests by status,
  upstream and stream errors, client aborts and throughput. It also has the open connections,
  active requests, open files against the limit, and the database pool, cache and `LISTEN`
  state. It's a WARN when files pass 80% of the limit, the pool makes requests wait, an accept
  failed, or `LISTEN` is down.
- **Accept failures** are logged once a second with their count, not once per attempt.
- **Startup and shutdown** log the version (the commit, which CI builds in), the settings, and
  the connections still open.
- **The edge Traefik** logs every 4xx or 5xx answer, and every answer slower than 10 seconds.
  That includes the 404 and 503 it gives itself when no healthy proxy runs on its node.

### D275. Containers on edge nodes use the network's jumbo frames

Each edge node served about 250 MiB/s however many clients read from it. The node, the proxy
and NCHC weren't the limit:

- An edge node sent 1.4 GB/s of plain TCP to the other, and downloaded 1.1 GB/s from NCHC with
  `curl`.
- The same `curl`, run in the proxy container's network namespace at the same moment, got a
  quarter of the host's throughput, with 20 times the retransmissions and reordering.
- Forcing the host's `curl` to the container's segment size (an MSS of 1448) cut it by the
  same factor of 4 to 5.

The servers' network carries 8942-byte frames end to end, to NCHC, between nodes, and to
clients in the same cloud. Docker ignores that: `docker_gwbridge`, which carries a swarm
container's traffic to the outside, uses 1500 bytes, so the proxy's downloads from NCHC and
Traefik's answers to clients go out in segments 6 times smaller. On a 16-core host on the same
network, the proxy in a container reached:

| Path to NCHC | GET 256 MiB ×32 | Range 1 MiB ×64 |
|---|---|---|
| Direct, no proxy | 969 / 728 MiB/s | 1160 / 845 MiB/s |
| Proxy on the host's network | 967 / 640 | 1031 / 761 |
| Proxy on a 1500-byte bridge | 484 / 375 | 418 / 348 |
| Proxy on an 8942-byte bridge | 1085 / 715 | 792 / 726 |

The two figures are back-to-back cycles, since NCHC's own throughput drifts. The hop between
Traefik and the proxy stays on one node and doesn't touch the network card, and its size made
no measurable difference, so the overlay networks keep their default.

Swarm creates `docker_gwbridge` when a node joins, and only takes its settings from a network of
that name created before. So each edge node creates it with the network's MTU before joining.
A node already in the Swarm leaves, recreates it and joins again
([deploy guide](../../../../docs/source/app/deploy-dokploy.md#s3-edge-mtu)). The manager can't
leave without taking the Swarm with it, which is another reason S3 clients should only be sent
to the edge nodes.

With the change, each edge node serves clients on other hosts 0.65–1.0 GB/s, from about 250 MiB/s
before, and its network card is then the limit:

- With the client on the edge node itself, so the card only receives, the proxy and Traefik serve
  1.3–1.6 GB/s. That's the rate the node's host downloads from NCHC with `curl`, and the rate inside
  either container.
- Serving clients elsewhere, the card receives from NCHC and sends to clients at about 1 GB/s
  each. Adding a download on the host then splits that 1 GB/s rather than adding to it, while the
  node's CPUs stay over half idle.
- Plain TCP, with no container, gets the same: an edge node sends 1.4–2.5 GB/s or receives
  1.3–1.6 GB/s alone, but both at once total 1.8–2.4 GB/s, varying from one run to the next, with
  its CPUs over two thirds idle. Downloads from NCHC also vary: in one window, lb-1's host got
  828 MiB/s from NCHC directly, while its proxy received 902 MiB/s.
- The VMs' virtio cards have one queue pair, with a 256-slot ring. Smaller segments
  (`gso_max_size` of 32 or 17 KB) made it slower. More throughput per node needs multiqueue cards
  (`hw_vif_multiqueue_enabled` in OpenStack) or more edge nodes.

### D286. Client connections to edge nodes are clamped to an MSS of 1460

Jumbo frames (D275) reach clients in the same cloud too, and that broke large transfers. A client
on NCHC's network agrees on a segment size near 8900 with an edge node, but its path to the node's
public IP crosses a 1500-byte hop that drops bigger packets without an ICMP "packet too big", so
neither end learns to send smaller ones. Small requests work, while uploads and downloads of large
parts stall.

Each edge node clamps the MSS of its client connections to 1460: a oneshot systemd service,
`s3-edge-mss-clamp`, adds two `TCPMSS` rules to the mangle table's `FORWARD` chain, for SYNs to and
from port 443 on the network card, excluding the private network. The proxy's own connections to
NCHC go out to port 443, not from it, and the Swarm's traffic stays inside the private network, so
both keep jumbo frames and D275's throughput. The rules only reach new connections, so a node that
gets them while serving has to close its open client connections, or wait for clients to reopen
them.

On 2026-12-11 (UTC), four new edge nodes (lb-3 to lb-6) joined without the clamp, which lb-1 and lb-2
had by hand, and showed the stall. The deploy guide now installs it on every edge node.

### D287. Traefik's health check of the proxy allows 3 seconds

Each edge node's Traefik checked the proxy's `/healthz` every second with a 1-second timeout. On
2026-12-11 at 21:22 UTC, a client opened over 7000 connections to lb-1 within 30 seconds, with
about 2900 requests waiting on NCHC. The proxy answered every request it took with a 2xx, but
Traefik answered about 9000 others with 503, "no available server": a check had timed out, and the
node's only proxy counted as down for about a minute.

The proxy answers `/healthz` without NCHC, but the check's new connection waits behind the others
to be accepted. The timeout is now 3 seconds and the interval still 1 second. A draining proxy
fails `/healthz` at once rather than slowly, so Traefik still stops sending it requests within a
second or two (D272).

Changing the label once makes the old and new tasks on a node disagree during that update, and
Traefik drops the node's route until the old task exits, up to about 2 minutes per node. Deploy it
when S3 is quiet.

## 3. Rolling out and back

Deploying this changes `flock-s3` and `flock-s3-edge` to the new image. The tasks start first and
drain as before, so the switch is a normal redeploy. To return to the Python proxy, deploy the
previous commit's stack: its compose file names `flock-api` with the uvicorn command.
