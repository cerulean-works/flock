# Prod-clone curve benchmark: TimescaleDB vs packed chunks

Measures Flock's curve reads, writes and storage on a physical copy of the production
database, through the real API over HTTP. It compares three arms:

| Arm | Code | `meta.curve_storage` | Curve reads from |
| --- | --- | --- | --- |
| A | `main` | `active` | `metric_points` (TimescaleDB), as prod today |
| B | `main` | `paused` | `series_chunks` (packed) |
| C | `refactor/packed-curves` (#291) | `packed`, after its `switch` | `series_chunks` only |
| C-drop | the same, after dropping `metric_points`, its aggregates and catalogs | `packed` | `series_chunks` |

The clone holds real user data. Everything stays on the benchmark VM under `$ROOT`
(`/mnt/data/andrew/flock-bench`): copies, logs, target lists (they name projects and runs),
results and parity dumps. PostgreSQL and the API bind to 127.0.0.1 only. Nothing here goes
into the repository except this harness.

## Files

- `bench.sh`: database copies (`copy`), PostgreSQL containers with prod's settings
  (`pg-start`, `pg-restart`, `pg-stop`), dropping the page cache (`drop-cache`), and the API
  run from a source tree with `uv run uvicorn app.api.app:app`, like the Dockerfile
  (`api-start`, `api-stop`).
- `bench.py`: the client. `prepare` adds a bench super admin (CLI token, wandb key) and sets
  the curve storage state; `drain` waits for pending background work; `targets` picks what to
  read; `reads`, `concurrency` and `ingest` measure; `sizes` records relation sizes;
  `parity-dump` and `parity-compare` check that arms return the same curves; `report` prints
  the tables.
- `run_arm.sh`: one arm end to end.

## What is measured

Every read is timed until the whole body arrives (SSE: until the replayed `history` event).

| Request | Targets |
| --- | --- |
| `GET …/workspace` as the Runs page sends it (`limit=50&system=true&system_curves=false`) and at the API's defaults | the largest project and the project with the most columns |
| `GET …/workspace/curves?runs=<page>&history=false&system=true` (the page's system curves, D241) and `?runs=<page>&points=500` (D239) | the same pages of 50 runs |
| `POST …/runs/query` with `summary.*` and `config.*` cells (the `run_values` cells query) | both projects |
| `GET …/runs/{run}/curves?max_points=2000` (the run page) | the 3 longest runs, 5 runs near p90 and 5 near p50 line counts (seeded sample) |
| `GET …/runs/{run}/history?max_points=2000` (every metric) and `?keys=<biggest metric>&max_points=0` | the same runs |
| `GET …/stream?runs=<run>:<lines-100>` (SSE reconnect replaying the last 100 lines) | the same runs |

Each read runs in two cache modes:

- **prod**: the API as deployed: the 256 MB sampled-curve memory cache, and the samples prod
  already kept in `series_samples` (D245, D246). Finished runs whose samples are kept never
  read the curve store, so this mode shows what users see but hides the storage.
- **nocache**: `FLOCK_SAMPLED_CACHE_MB=0`, and the requested runs' kept samples are deleted
  just before each request, so every snapshot reads and samples the curve store.

And in two phases: **cold** rounds restart PostgreSQL, drop the VM's page cache and restart
the API, then send each request once (the first hit); **warm** repetitions follow.

`concurrency` runs 8 viewers for 90 s, each loading workspaces (page, then system curves) of
the 8 projects with the most runs, while `/healthz` is probed every 100 ms. It counts the
watchdog's event loop stall reports and API errors in the API log. In nocache mode a side task
keeps deleting those pages' kept samples.

`ingest` creates runs in a new project and replays `file_stream` writes: each run posts every
`--interval` seconds `--lines` history lines of `--metrics` metrics plus a system sample, then
finishes. It records per-request latency, WAL (`pg_stat_wal`, LSN), rows written per table
(statistics counters) and the exact rows stored, before and after the finished runs' compaction.

## Background work

Settings turn off crash marking (`FLOCK_CRASH_TIMEOUT` of ~30 years), contract migrations
(`FLOCK_CONTRACT_DELAY`), rollup refresh (`FLOCK_TIMESCALE_ROLLUPS=false`) and Gravatar. No
S3 upstream is set, so dataset, model and blend jobs don't start. Compaction, purge, column
folding and expired-row cleanup have no setting: the `drain` step lets the first API start
finish them (and apply the release's migrations) before anything is timed. The work loop
still polls every 5 s, and autovacuum runs as on prod.

## Reproduce

Prerequisites: a finished physical clone in `$TEMPLATE` (`18/docker` = PGDATA), Docker, and
one uv environment per source tree with only the API's dependencies:

```bash
export ROOT=/mnt/data/andrew/flock-bench TEMPLATE=/mnt/data/andrew/flock-prod-clone
UV_PROJECT_ENVIRONMENT=$ROOT/venv-main uv sync --frozen --package flock-app-api --no-default-groups --no-dev
git worktree add --detach $ROOT/src-c origin/refactor/packed-curves
(cd $ROOT/src-c && UV_PROJECT_ENVIRONMENT=$ROOT/venv-c uv sync --frozen --package flock-app-api --no-default-groups --no-dev)
T=tests/app/prod_clone_bench
```

Arm A, then targets (picked once, from A's copy, and shared), then the rest of A:

```bash
$T/run_arm.sh A $PWD 55441 18441 active copy start prepare drain targets
$T/run_arm.sh A $PWD 55441 18441 - reads-prod conc-prod reads-nocache conc-nocache parity ingest sizes stop
$T/run_arm.sh B $PWD 55442 18442 paused
```

Arm C: deploy (its first start applies migration 0035), run its parity check and switch, then
measure:

```bash
VENV=$ROOT/venv-c $T/run_arm.sh C $ROOT/src-c 55443 18443 - copy start prepare drain
(cd $ROOT/src-c && FLOCK_DATABASE_URL=postgresql://flock:bench@127.0.0.1:55443/flock \
  UV_PROJECT_ENVIRONMENT=$ROOT/venv-c time uv run --no-sync python -m app.api.src.db.curve_migration switch)
VENV=$ROOT/venv-c $T/run_arm.sh C $ROOT/src-c 55443 18443 - reads-prod conc-prod reads-nocache conc-nocache parity ingest sizes
```

C-drop: the contract migration's drop by hand, then sizes and reads again (see the commands in
the report).

Results:

```bash
B="env UV_PROJECT_ENVIRONMENT=$ROOT/venv-main uv run --no-sync python $T/bench.py"
$B report $ROOT/results/reads.jsonl $ROOT/results/concurrency.jsonl $ROOT/results/ingest.jsonl
$B parity-compare A B C
```

Percentiles are nearest-rank over every sample of a category (for example, 3 longest runs ×
10 warm repetitions = 30 samples).
