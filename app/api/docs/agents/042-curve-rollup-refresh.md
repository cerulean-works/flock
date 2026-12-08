# 042: the curve rollup refresh off by default, and what replaces it

| | |
| --- | --- |
| Status | D283 implemented, pending review; D284 proposed |
| Date | 2026-12-09 |
| Builds on | [037](037-curve-storage.md) (D262: historical blocks and the live suffix) |
| Amends | D262's refresh: the curve worker only refreshes `metric_blocks` and `metric_overviews` with `FLOCK_TIMESCALE_ROLLUPS` |

## 1. Goal

Starting about 22:00 UTC on 2026-12-02, the prod database's disk on `services` was saturated by Flock's own curve worker. About once a minute, the worker called `refresh_continuous_aggregate('metric_blocks', …)` over the whole 62 GB `metric_points` hypertable. The call hit the 60 s statement timeout and rolled back, and the next round started over. `metric_blocks` never materialized a row, and `metric_rollup_progress` stayed empty. So every chart read in prod already came from the raw points, and the refresh did nothing but load the disk.

1. **Stop the loop** without changing what prod charts show.
2. **Design a refresh whose cost follows the new points,** not the size of the table.

**Out of scope:** Postgres server settings and monitoring on `services`. Those are an operations change and need no release.

---

## 2. What was measured

All figures come from `services`: Prometheus (node and process exporters), the Postgres container log since its 2026-12-06 restart, and Postgres statistics.

| Measure | Late November | Dec 3 to Dec 7 |
| --- | --- | --- |
| Postgres writes, daily average | 4–20 MB/s | 190–220 MB/s |
| `/mnt/data` median write latency | about 1.5 ms | about 12 ms |
| `/mnt/data` median utilization | under 8% | 65–75% (p99 near 100%) |

- Postgres has spilled 45 TB of temp files.
- The log holds about 2,900 `canceling statement due to statement timeout` errors, all on this one call, and no other errors.
- The data: 8,603 runs, 2.26M series and 694M points. The median run has 99 lines and the longest 108,985. One uncompressed 62 GB chunk holds lines 0–65535.

---

## 3. Design decisions

### D283. The rollup refresh runs only with `FLOCK_TIMESCALE_ROLLUPS`

`metric_rollups.maintain` builds one window per run, from its refreshed line to its line count. Every run starts at line zero, so the windows merge into one, `[0, 108544)` in prod. That window is refreshed in one transaction (`buckets_per_batch: 0`). It groups 694M points with `array_agg(… ORDER BY line)` and spills its sort. The worker's connection comes from the request pool, so the 60 s `statement_timeout` cancels it. Progress is only written after every refresh succeeds, so the next round repeats the whole window.

`FLOCK_TIMESCALE_ROLLUPS`, `false` by default, now gates `maintain`: both refreshes, the retired-series cleanup and the columnstore conversion. Without it, a run with no progress row reads with `cut = 0`, so every point comes from the raw hypertable, as it already did in prod. A database refreshed earlier still reads exactly: its blocks stop at each run's recorded `stop`, and a rewind lowers that `stop` (`Store` resets it in the same transaction).

Defaulting to `true`, with `false` set only in Compose and Swarm, was dropped: standalone deployments with `FLOCK_TIMESCALE` would still loop. Lifting the statement timeout for the worker was dropped too: the refresh would become one multi-hour transaction over every point, and later writes would repeat it (D284). Columnstore conversion stays off with the refresh. In prod it would rewrite the chunk that every new run writes to, so it needs a window of its own.

### D284. Proposed: materialize blocks per run, not by line range

An incremental refresh would not fix the steady state. A continuous aggregate invalidates by line range across every series, and almost every point sits in bucket 0 (lines 0–1023), because runs are short. Each new run therefore re-invalidates bucket 0 for all 2.26M series. 037 benchmarked one to eight runs, where this cost doesn't show.

The proposal replaces the aggregate with a plain `metric_blocks` table that the worker fills per run and stream:

- **Unit of work:** one run and stream, from its progress line to its line count: `INSERT … SELECT … FROM metric_points WHERE series_id = ANY(<the run's series>) AND line >= lo AND line < hi GROUP BY …`. The cost follows that run's new points.
- **One transaction per unit:** a run's blocks and its `metric_rollup_progress` row commit together, so a round that stops early keeps what it finished.
- **A time budget:** the worker runs without the request timeout, stops after a budget per round and resumes on the next one.
- **Deletes:** the retire triggers delete a series' blocks directly. No window is refreshed.
- **Overviews:** `metric_overviews` becomes a plain table, written from the run's blocks in the same transaction.
- **Backfill:** existing runs are queued oldest first under the same budget, so a 62 GB backlog drains over hours rather than in one statement.

D284 needs a contract migration that drops both continuous aggregates. It also needs a benchmark shaped like prod, with thousands of short runs, before it ships.

---

## 4. Rolling out and back

D283 needs no migration and no environment change. Deploying stops the loop. Within an hour, Postgres writes on `services` should fall below 20 MB/s and median write latency below 3 ms, and the log should show no new timeouts. To roll back, set `FLOCK_TIMESCALE_ROLLUPS=true`. On a small database, the refresh then runs as before.

## 5. Known gaps

- While the refresh is off, `metric_rollup_retired` keeps growing by one row per deleted series (12,921 in prod). D284's cleanup drains it.
- Long-run charts on small installs (dev Compose) read raw points. They stay exact but get slower.
