# 053: Metrics

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-26 |
| Builds on | [052](052-logs-and-traces.md) (OTLP export, `telemetry.job`), the S3 proxy's stats line (D274) |

## 1. What was missing

Logs say what happened, and traces why one request was slow. Neither says whether Flock is getting slower, how close the connection pool is to running out, or that a cleanup stopped a week ago. A loop that hangs logs nothing at all.

## 2. Design decisions

### D333. Metrics are pushed over OTLP, like traces

The same variable turns both on, so there is no port to open or protect. Prometheus takes OTLP itself, or from a collector. Without a collector the instruments do nothing. If it's down, requests don't wait. `OTEL_METRICS_EXPORTER=none` leaves metrics out, such as when the endpoint is a trace store.

### D334. Labels take few values

Each combination of labels is a series that is stored. A label is a route, a status, a job's fixed name or a queue: never an organization, project, run, user, bucket or path. Those are in logs and traces. A method or route that clients make up counts as `_OTHER` or none.

`job` and `instance` aren't used as labels, since Prometheus sets them, to the service and the container's name.

### D335. Standard names where there are any

Requests, calls to other services and connection pools have the names of OpenTelemetry's conventions. The rest start with `flock.`. FastAPI measures requests itself. Event streams are left out, as they're open for hours.

The S3 proxy measures until an answer *starts*. How long the rest takes depends on the object's size and the client's network.

### D336. Repeated work reports when it is overdue

`flock.loop.overdue` is how long a loop is past the time by which it should have succeeded, whatever its interval, so one alert covers all of them. It grows when rounds fail, when one hangs, and when the loop has ended. The exporter's thread reads it, so it grows even while the event loop is blocked.

### D337. Gauges are read every 15 seconds, by one query

`Store.measure` reads the pool, the dashboards and, in one query on indexed rows, the active runs and the queues. It runs only if metrics are sent. While the database can't be read, its gauges are left out after a minute rather than repeated. What comes from the database is the same on every replica, so take its `max`, not its `sum`.

## 3. How to use it

Instruments are defined in `app/api/src/metrics.py`, and in `metrics.rs` of the S3 proxy. [Operations](../../../../docs/source/app/operations.md#metrics) lists them.

- Work in `telemetry.job` and calls through `telemetry.TracedClient` are measured already.
- A new loop makes a `metrics.Loop(name, every)` and calls `done()` after each round that succeeds.
- A new queue in the database goes in `Store.measure`.
- Count things after their transaction has committed.

## 4. Known gaps

- The dashboard's server has none. What it asks of the API is measured there.
- A job that was cancelled counts as one that didn't fail.
- "Run files to delete" has no age, since a failed try moves the run to the back of the queue.
- CPU and memory come from the platform.
