# 044: packed chunks are the only curve store again

| | |
| --- | --- |
| Status | D288 to D291 implemented, pending review |
| Date | 2026-12-19 |
| Builds on | [012](012-postgres-only.md) (D78: packed curve chunks), [020](020-zero-downtime-deploys.md) (D146, D147: expand and contract migrations, `flock_instances`) |
| Supersedes | [037](037-curve-storage.md) (D262, D263: TimescaleDB reads and the copy to it), [042-curve-rollup-refresh](042-curve-rollup-refresh.md) (D284: per-run rollups) |

## 1. Goal

Since 037, every history and system point is written three times: as a raw JSON line (`history`, `events`), as a row of the `metric_points` hypertable, and into a packed `series_chunks` blob. Reads moved to TimescaleDB once the copy was verified, but nothing ends 037's rollback window, so writers keep both curve stores current for good. The TimescaleDB side has cost the most and given the least.

1. **Make packed chunks the only curve store,** for reads and writes, without a window in which any replica of either release reads a store that misses points.
2. **Check every series before the points stop being written:** the point count and the exact line numbers and float64 bits, read-only and in batches, against a large production database.
3. **Leave the TimescaleDB objects in place.** A contract migration drops them later.

**Out of scope:** the compaction of chunks, which rewrites whole series (a separate change), and dropping the TimescaleDB objects and extension (the contract).

---

## 2. What was measured

On the prod database on `services`, on 2026-12-19:

| Measure | Value |
| --- | --- |
| `metric_points` | 67 GB heap and a 29 GB primary key, all in one hypertable chunk: it is partitioned by `line` in 65,536-line ranges, and every run starts at line 0 |
| `series_chunks` | 16 GB, about 9.7 bytes per point |
| Series | 2.52M series and 794M points. Points per series: p50 96, p90 763, p99 2,619, p99.9 12,208, max 109,002 |
| Continuous aggregates | never materialized (042, D283); the hypertable invalidation log holds about 309k rows and grows every day |

037's own benchmark gave packed chunks the lower workspace p95 on all four paired workloads: 169 to 254 ms against 215 to 626 ms for native TimescaleDB. TimescaleDB was faster only on a 100-line SSE reconnect (18 to 27 ms against 34 to 124 ms).

---

## 3. Design decisions

### D288. Every replica of this release reads curves from `series_chunks` alone

The history, workspace, zoom and SSE replay reads go back to D78's packed path, whatever the curve storage state. The TimescaleDB readers (`metric_points.histories` and `sample`, all of `metric_rollups`) are removed, and so is the `x_range` hint that only rollups used. JSON responses are built on the event loop again, as before 037: they were moved to a thread only for the point layouts.

Reading chunks before the parity check is safe. Every writer since 037 writes a request's chunk and its points in one transaction, and 037's copy verified the points against the chunks, so the chunks hold every point. The check (D290) guards the step that can't be undone, the end of point writes, not the reads.

Reading `metric_points` until the switch was considered and dropped: it keeps every TimescaleDB read path for one more release, and the reads it would protect are the ones the check covers anyway.

### D289. `active` storage ends with a switch, once no older replica remains

`meta.curve_storage` gains a last state, `packed`: nothing writes or reads the points. What this release does in each state:

| State | Reads | Point writes | Ends |
| --- | --- | --- | --- |
| none | chunks | none | never: this release installs nothing |
| `copying`, `paused` | chunks | none | at startup, or the next background round |
| `active` | chunks | every write that writes chunks | with `python -m app.api.src.db.curve_migration switch` |
| `packed` | chunks | none | final |

While the database is `active`, a replica of this release writes each point to `metric_points` too, with the same `flock.mirrored_curves` marker as before. That covers ingest, imports and rewinds, which also lower `metric_rollup_progress` for older replicas reading rollups. 0033's trigger still clears `metric_zoom_axes`. Compaction always sets `flock.compacting_curves`. Each replica reads the state at startup and every background round (5 s). The journal trigger stays as the safety net: in `active`, a chunk write without points raises, so no transaction can commit a chunk without its points.

The switch is one short transaction. It takes the curve storage lock and, exclusively, the instance lock that `Instance.register` takes shared, so no replica can register while it runs. It refuses while any live API replica in `flock_instances` knows a migration below 0035, the expand migration of this release. Such a replica read its state at startup and reads `metric_points` until it stops. It then drops the triggers that only serve TimescaleDB curves (`journal_curve_chunk` on `series_chunks`; `remove_points`, `truncate_points`, `retire_blocks` and `clear_blocks` on `run_metrics`) and records `packed`. A replica that still writes points for up to one round afterwards does no harm, since nothing reads them.

A rolling deploy from an `active` database goes:

1. Replicas of both releases run. Both write chunks and points in one transaction. Older replicas read points, newer ones read chunks.
2. The older replicas stop. Their `flock_instances` rows go, or count as gone after 60 s.
3. An operator runs `switch`. It checks every series (D290), refuses on any difference, and records `packed`.
4. Within one background round, every replica stops writing points.

Rolling back to the previous release stays possible after the switch. That release sets its point reads from `state == 'active'`, so on `packed` it reads chunks, as it did during an unfinished copy. It also writes points again, which is harmless. A rollback past the contract migration that drops the tables is refused as with any contract (D148).

`copying` and `paused` end without a check. Their reads already came from the chunks. A replica of this release leaves `flock_instances.mirrors_curves` false, so an older replica's copy can't publish `active` while one runs. Migration 0035 also lets a `packed` database's chunk writes through the journal function, in case the trigger is still in place.

The switch is a command, not a background job, because its check reads every point: about 96 GB on prod, from the disk that 042 saw saturated. An operator chooses when it runs and can slow it down with `--pause`. Using `mirrors_curves` to find older replicas was considered: older replicas set it too, in every state, so it can't tell the releases apart.

### D290. The parity check compares a SHA-256 of each series' exact points, one read-only snapshot per batch of runs

`python -m app.api.src.db.curve_migration check` reads runs in primary key order, 50 per transaction by default. Each batch is one `REPEATABLE READ, READ ONLY` transaction, so it sees both stores in the same snapshot. Writers add a request's chunk and points in one transaction, so a batch never sees one without the other.

For each series, PostgreSQL computes the point count and `sha256(string_agg(int4send(line) || float8send(value) ORDER BY line))` from `metric_points`, so only 40 bytes per series cross the network. The command reads the chunks through a cursor, decodes them as readers do, and hashes the same bytes: big-endian int32 line, then the value's 64 bits. Signed zeros, subnormals and NaN payloads therefore count as different values. It also refuses chunks that readers would misread: a blob size that matches neither encoding, or lines that are out of order within a chunk or overlap between chunks.

Each difference is logged with the run's pk and `entity/project/name`, the stream, the key, both point counts and the first differing line. The first line is found by reading that one series' points again, which only happens for series that differ. `--after` resumes after a run pk. `switch` always checks every run.

On a local TimescaleDB 2.32.1 container (4 CPUs, 4 GiB, warm cache), the check read 10M points in 200 runs of 100 series each in 5.6 s, about 1.8M points/s. That database's `metric_points` took 799 MB. On prod the points are interleaved by time across runs and mostly not cached, so expect it to be disk-bound and much slower.

Three alternatives were dropped:

- **An order-independent hash over a sequential scan of the hypertable.** It reads the heap in order, but the scan can't be split into batches that each see one consistent snapshot of both tables.
- **Fetching every point and comparing in Python.** It sends about 16 GB more over the network for the same answer.
- **Decoding chunks in SQL.** PostgreSQL has no reader for D78's blobs, and writing one in PL/pgSQL would be slower than NumPy.

### D291. `FLOCK_TIMESCALE`, `FLOCK_TIMESCALE_ROLLUPS` and `FLOCK_TIMESCALE_MERGE_REFRESH` are removed

This release never installs TimescaleDB curves and never refreshes rollups, so the three settings are gone from `Settings`, the Compose files and the docs. `Settings.load` reads only the variables it knows, so an environment that still sets them starts as before.

The experimental layouts of 037's benchmark (`points`, `timescale`, `timescale_native`) are removed with their readers. A database that recorded one in `meta.experiment_metric_points` is refused at startup. Only throwaway benchmark databases had one. `tests/app/benchmark_series.py` keeps the packed arm.

`metric_points.py` keeps only the writes for `active` storage, and `curve_migration.py` only the switch and the check. The contract deletes both.

---

## 4. Rolling out

1. Deploy. Migration 0035 replaces the journal function and changes nothing else. Prod stays `active`, and every replica writes points as before.
2. Once only this release runs, run `check` in a one-off container. It writes nothing and can be stopped at any time and resumed with `--after`.
3. With no difference, run `switch`. It checks again and records `packed`. The `metric_points` write rate and the invalidation log's growth then fall to zero.

Rolling back is a redeploy of the previous release, before or after the switch (D289).

## 5. Known gaps

- **Prod's check time is unknown.** The local figure (D290) comes from a warm cache with each run's points stored together.
- **A difference has no repair command.** The check reports it. Raw lines can't always settle which store is right, since a resend may overwrite a raw line while both stores keep the original value. Repairs are decided series by series.
- **SSE replays are slower than on TimescaleDB.** A 100-line reconnect of a long run decodes the run's whole series again. 037 measured 113 to 124 ms against 24 to 27 ms on a million-line run.
- **The tables stay until the contract migration.** That includes the 96 GB of `metric_points`, which a `VACUUM` won't return to the operating system.
