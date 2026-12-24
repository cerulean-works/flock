# 052: Logs and traces

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-24 |
| Builds on | [012](012-postgres-only.md) (health checks, D83), the S3 proxy's log lines (D274) |

## 1. What was found

In six hours of normal use the API wrote 7 lines, 4 of them uvicorn's. It logged failures of background work and little else: not who deleted a dataset, which runs an import copied, or why a request was slow. Values were inside sentences, so nothing could be searched by organization or run, and one line held a user's email. The S3 proxy logged well, in a text format of its own. The dashboard's server logged nothing.

## 2. Design decisions

### D326. One line of JSON for each event, on standard output

Every service writes the same keys: `time`, `level`, `logger`, `message`, `trace_id` and `span_id`, then the event's fields. The platform collects standard output, so Flock ships no logs itself. On a terminal the lines are text. `FLOCK_LOG_FORMAT` picks one.

### D327. A fixed message, and values as fields

`log.info("dataset deleted", org=org.name, dataset=path)`, never a sentence with values in it. The same event always has the same message, so it can be counted, and a run or organization finds all of its lines. `tests/app/test_telemetry.py` checks every module.

### D328. INFO says what changed

| Level | For | Someone should |
| --- | --- | --- |
| `error` | Flock failed at something it won't recover from by itself, or has a bug. With the traceback, when there is an exception. | look at it |
| `warning` | Something is wrong but handled: another service is down and the work is retried, a request got a 5xx answer, a limit was hit. | look if it keeps happening |
| `info` | A change to what Flock stores or who may reach it, a job's start and end, a refused request, a start or stop. | read it to learn what happened |
| `debug` | Everything else: successful requests, each step of a job, cache misses. | turn it on to diagnose |

- Every change a person makes is one INFO line, written once, after it's committed, by the code in `core/` that makes it.
- A job logs its start, and its end with `state`, counts and `duration_ms`. Steps are DEBUG.
- Work that repeats forever logs a round only if it did something. Something that stays broken is logged when it breaks and when it's fixed, not each round, or at least at a bounded rate.
- An exception is logged once, where it's handled. Code that raises it again doesn't log it.
- Nothing on a path that runs for each logged row, chunk or query is above DEBUG, and nothing is logged inside a transaction that can still fail as if it had happened.

### D329. The same field names everywhere

| Field | Is |
| --- | --- |
| `org`, `project`, `run` | names, as in URLs |
| `run_pk`, `project_pk`, `org_pk` | database ids, where the name isn't at hand: never look one up to log it |
| `user` | the user's database id |
| `account` | the database id of the user something is done to, when it isn't `user` |
| `dataset`, `model`, `version`, `bucket`, `group`, `path` | names or paths of storage |
| `job` | the kind of background job, set by `telemetry.job` |
| `job_pk` | the job's row |
| `count`, `bytes`, `duration_ms` | how much, and how long. Several counts have names: `copied`, `skipped`, `failed` |
| `state` | how a job ended: `finished`, `failed`, `cancelled` |
| `attempt` | from 1 |
| `error` | the exception, or the text of an error from another service |

A request's organization, project and run come from its path, and its user from its credential, so its lines have them without naming them.

### D330. Secrets and personal data are never logged or traced

Not passwords, keys, tokens, authorization headers, signed URLs, request bodies, run configs, metric values, notes, dataset rows, prompts or emails. A user is their id. An S3 access key id isn't secret and may be logged. The same goes for span attributes. FastAPI records each request's path and query, which can hold an invitation's token or a signature, so Flock blanks both and records the route.

### D331. Traces go out over OTLP when a collector is set

With `OTEL_EXPORTER_OTLP_ENDPOINT` set, spans are sent there from a queue on a thread of its own. If the collector is down they're dropped, and requests don't wait. Without it nothing is recorded, but each request still has a trace id: in its log lines, and in the `x-trace-id` header of the answer, so a user's error leads to its lines.

A trace has the request, each statement (its text, with placeholders for values), each wait for a database connection over 5 ms, and each call to another service. Background work is a trace of its own per piece of work, linked to the request that started it. Health checks and event streams have none.

FastAPI makes the request's span itself. Statements and calls are recorded by subclasses of asyncpg's connection and httpx's client. The packages that do it by patching are still beta, and record database error texts and full URLs.

### D332. A successful request is a DEBUG line

What it changed has a line of its own, and its trace has the timing. Refused requests and those whose answer takes over 2 seconds to start are INFO, and 5xx answers WARNING. The S3 proxy already does this.

## 3. How to use it

```python
from app.api.src import telemetry

log = telemetry.logger(__name__)

log.info("dataset deleted", org=org.name, dataset=path, user=user.pk)
log.warning("the S3 service can't be reached, trying again", attempt=attempt, error=e)
log.exception("could not empty the trash", org_pk=org_pk)  # in an except block

with telemetry.job("import runs", org=org.name, job_pk=job.pk):  # one piece of work
    with telemetry.span("copy run", run=name):  # a step worth timing
        ...
```

- `telemetry.job` starts a new trace and puts its fields on every line inside. Open it once there is work, not around the loop that looks for it.
- `telemetry.span` is for steps that take time and that no statement or call already shows. Its name is fixed.
- `telemetry.bind(user=...)` adds fields to the rest of a request.
- `telemetry.TracedClient("s3", ...)` replaces `httpx.AsyncClient`.
- `telemetry.since(started)` gives `duration_ms` from `time.perf_counter()`.
- `asyncio.to_thread` and tasks keep the trace and fields. `run_in_executor` doesn't: run `contextvars.copy_context().run` in it if the work logs.

## 4. Known gaps

- What an event stream reads is not traced.
- The training, evaluation and command-line code of `flock/` isn't a service and keeps its own output.
