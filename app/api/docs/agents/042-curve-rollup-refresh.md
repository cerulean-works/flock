# 042: the curve rollup refresh off by default, and what replaces it

| | |
| --- | --- |
| Status | D283 and D284 superseded by [044](044-packed-curves-only.md) (D288 to D291): no rollups are refreshed or built, and `FLOCK_TIMESCALE_ROLLUPS` is removed |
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

### D283. The rollup refresh runs only with `FLOCK_TIMESCALE_ROLLUPS`, and backs off when cancelled

`metric_rollups.maintain` builds one window per run, from its refreshed line to its line count. Every run starts at line zero, so the windows merge into one, `[0, 108544)` in prod. That window is refreshed in one transaction (`buckets_per_batch: 0`). It groups 694M points with `array_agg(… ORDER BY line)` and spills its sort. The worker's connection comes from the request pool, so the 60 s `statement_timeout` cancels it. Progress is only written after every refresh succeeds, so the next round repeats the whole window.

`FLOCK_TIMESCALE_ROLLUPS`, `false` by default, now gates `maintain`. That covers both refreshes, the fallback that installs `metric_overviews`, the retired-series cleanup and the columnstore conversion. Without it, a run with no progress row reads with `cut = 0`, so every point comes from the raw hypertable, as it already did in prod. A database refreshed earlier still reads exactly: its blocks stop at each run's recorded `stop`, and a rewind lowers that `stop` in its own transaction, to the rewind line rounded down to 1,024.

With the setting on, a refresh the statement timeout cancels now makes the worker wait before retrying. The wait starts at 60 s and doubles up to an hour, and a refresh that succeeds resets it. Turning the setting on for a large database therefore costs one cancelled refresh an hour, not one per work round.

Three alternatives were dropped:

- **`true` by default, with `false` set only in Compose and Swarm.** Standalone deployments with `FLOCK_TIMESCALE` would still loop.
- **`buckets_per_batch` above 0.** Each batch commits on its own, newest buckets first. But no batch is smaller than one bucket, and bucket 0 holds a group for every one of the 2.26M series. It is refreshed last and still has to finish in one statement.
- **Lifting the statement timeout.** The first refresh would be one multi-hour transaction over every point, and every later run would repeat most of it (D284).

Columnstore conversion stays off with the refresh. In prod it would rewrite the chunk that every new run writes to, so it needs a window of its own.

`maintain` writes progress with an unconditional upsert. A rewind that commits while a refresh is running can therefore have its lowered `stop` raised again, and stale blocks between the rewind line and the new `stop` are then read. That race exists on `main` with the setting on. A later refresh that overlaps those lines repairs it. With the setting off, `maintain` doesn't run, so the race can only happen during a rolling deploy or when the setting is flipped. Prod has no progress rows, so it is not exposed.

### D284. Proposed: materialize blocks per run, not by line range

An incremental refresh would not fix the steady state. A continuous aggregate invalidates by line range with no series dimension, and every series has a group in bucket 0 (lines 0–1023). A run that writes there invalidates bucket 0 for all 2.26M series, and the next refresh re-aggregates every one of them. In a test on the Timescale image, refreshing `[0, 1024)` after one new series rewrote all 2,100 bucket-0 rows and none of the 1,900 rows in higher buckets. `FLOCK_TIMESCALE_MERGE_REFRESH` avoids the rewrites but still re-aggregates the bucket. 037 benchmarked one to eight runs, where this cost doesn't show.

The proposal replaces the aggregate with a plain table that the worker fills per run and stream. Appends only write at or above a run's line count, so a run's blocks below its progress change only through a rewind, a purge or a reset.

- **Unit of work:** one run and stream, from its progress line up to whole 1,024-line buckets (`lines/1024*1024`), so the existing cut logic stays valid. The insert is `INSERT … SELECT … FROM metric_points WHERE series_id = ANY(<the run's series>) AND line >= lo AND line < hi GROUP BY …`, so the cost follows that run's new points. A long run with many series is split into line ranges of bounded point count, and progress is committed after each range.
- **One transaction per unit:** a run's blocks and its progress row commit together, so a round that stops early keeps what it finished.
- **Locking:** a unit locks the run's progress row, created first if missing, rather than the run row. Ingest updates the run row, so locking it would hold up the run's writes for the length of the insert. Rewind and purge take the same progress-row lock.
- **Rewinds:** the rewind transaction deletes the run's blocks at or above the rounded-down rewind line, as well as lowering progress. The next unit then rebuilds them without key conflicts.
- **Purge:** deleting a series deletes its blocks under the same lock, so a unit can't commit blocks for a series that is already gone.
- **Other writers below progress:** the aggregate's invalidation log caught these implicitly, and a plain table won't. The curve-migration copier (`curve_migration.py`, `INSERT … ON CONFLICT DO NOTHING`) can add points below a run's progress after a `paused` to `copying` resume. It has to lower that run's progress too. The implementation lists every such writer.
- **Timeouts:** each unit gets a statement timeout sized to its point budget, and the round stops after a time budget and resumes on the next one.
- **Overviews:** `metric_overviews` is dropped, not rebuilt. Nothing in the API reads it; only an example query in `operations.md` does.
- **Reset:** TRUNCATE of the runs also truncates the new tables.
- **Columnstore:** chunk conversion moves into a job of its own, run in a planned window, because the low-line chunks take writes from every new run.
- **Backfill:** active and recent runs come first. Finished old runs are already served from cached samples. Runs under 1,024 lines get no blocks at all, which covers most prod runs (median 99 lines). Before shipping, count the runs and points that qualify, and the extra disk and WAL the blocks add on the volume that saturated.
- **The setting:** `FLOCK_TIMESCALE_ROLLUPS` stays as the kill switch for the new worker.

During a rolling deploy, old replicas still refresh and read the `metric_blocks` aggregate and `metric_rollup_progress`. The expand phase therefore writes a new block table and a new progress table. If the new worker advanced the shared progress table, old replicas would compute `cut > 0` against the empty aggregate and lose the prefix of every chart. A contract migration drops both continuous aggregates and the old progress table after the contract delay, which also removes their invalidation logs. D284 also needs a benchmark shaped like prod, with thousands of short runs, before it ships.

---

## 4. Rolling out and back

D283 needs no migration and no environment change. Deploying stops the loop. Within an hour, Postgres writes on `services` should fall below 20 MB/s and median write latency below 3 ms, and the log should show no new timeouts.

Do not set `FLOCK_TIMESCALE_ROLLUPS=true` on prod before D284 ships. The refresh would fail as before, now with one cancelled refresh an hour. On a small database, the setting restores the refresh as it ran before this change.

## 5. Known gaps

- **The hypertable invalidation log grows with every write.** The cancelled refreshes committed the aggregate's invalidation threshold, at line 108,544 in prod. Each transaction that writes points below it adds a row to `_timescaledb_catalog.continuous_aggs_hypertable_invalidation_log`. Before this change, each refresh attempt drained that log into the materialization log, even when it was cancelled. On 2026-12-09 the log refilled at about 1.3 rows a second between attempts, roughly 110,000 rows a day. With the setting off, nothing drains it. Check its size weekly until D284's contract migration drops the aggregates. A large backlog also slows the first refresh if the setting is ever turned on.
- **The retired-series queue grows.** While the refresh is off, `metric_rollup_retired` gains one row per deleted series (12,921 in prod). D284's cleanup drains it.
- **Long-run charts on small installs read raw points.** On dev Compose they stay exact but get slower.
- **The Timescale tests don't run in CI.** CI's `postgres:18.4` image skips them. A test without TimescaleDB covers the gate and the backoff.
