# 044: packed chunks are the only curve store again

| | |
| --- | --- |
| Status | D288 to D291 in #291, D292 and D293 in #292. D294 and D295 (contracts 0036 and 0037) drafted, to merge only once prod records `packed` |
| Date | 2026-12-19 |
| Builds on | [012](012-postgres-only.md) (D78: packed curve chunks), [020](020-zero-downtime-deploys.md) (D146, D147: expand and contract migrations, `flock_instances`) |
| Supersedes | [037](037-curve-storage.md) (D262, D263: TimescaleDB reads and the copy to it), [042-curve-rollup-refresh](042-curve-rollup-refresh.md) (D283, D284: the rollup refresh and per-run rollups) |

## 1. Goal

Since 037, every history and system point is written three times: as a raw JSON line (`history`, `events`), as a row of the `metric_points` hypertable, and into a packed `series_chunks` blob. Reads moved to TimescaleDB once the copy was verified, but nothing ends 037's rollback window, so writers keep both curve stores current for good. The TimescaleDB side has cost the most and given the least.

1. **Make packed chunks the only curve store,** for reads and writes, without a window in which any replica of either release reads a store that misses points.
2. **Check every series before the points stop being written:** the point count and the exact line numbers and float64 bits, read-only and in batches, against a large production database.
3. **Leave the TimescaleDB objects in place** until no release that reads or writes them can run, then drop them with a contract migration (D294, D295).
4. **Stop compaction rewriting whole series** (D292, D293, a separate change on top): with chunks as the only store, every point a run logs is rewritten each time its series is compacted.

**Out of scope:** moving PostgreSQL to an image without TimescaleDB. The extension stays installed (D295).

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

The history, workspace, zoom and SSE replay reads go back to D78's packed path, whatever the curve storage state. The TimescaleDB readers (`metric_points.histories` and `sample`, all of `metric_rollups`) are removed, and so is the `x_range` hint that only rollups used. The work 037 moved off the event loop stays off it, now for every database: the history endpoints build their JSON in a thread, the snapshot samples a run in a thread when its read series hold more than 50,000 raw points, and an SSE replay reads each series only from the chunk that holds its first missed line, then computes the delta in a thread. Done inline, a review measured 0.6 s on the loop for one 50-run history query of 100,000-point series: the kind of stall #211 and #213 dealt with.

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

The switch is one short transaction that locks no table. It takes the curve storage lock and, exclusively, the instance lock that `Instance.register` takes shared, so no replica can register while it runs. It refuses while `flock_instances` has any API row that knows a migration below 0035, the expand migration of this release, however long ago that row was last seen. Such a replica read its state once, at startup, and reads `metric_points` until it stops: one that only missed its heartbeats for a minute would otherwise read a store nobody fills any more. A replica that stops cleanly deletes its row. A row that a crashed process left stays until an operator names it with `--ignore-instance`, after checking that the process is gone. The switch then records `packed`, and nothing else. A replica that still writes points for up to one round afterwards does no harm, since nothing reads them.

The switch leaves the TimescaleDB triggers to contract 0036: the journal on `series_chunks` returns at once on `packed` (migration 0035), and `remove_points`, `truncate_points`, `retire_blocks` and `clear_blocks` on `run_metrics` only clean up TimescaleDB tables when runs are purged. Dropping them here took `ACCESS EXCLUSIVE` on `series_chunks` and `run_metrics`. With a 5 s lock timeout behind a long read, that stalled every curve read and write queued behind it, and a timeout threw away the check that had just run, hours of it on prod. The switch's own transaction still waits up to 5 s for its advisory locks, so it is tried 5 times, 3 s apart, before the command gives up with a message and exit code 3.

A rolling deploy from an `active` database goes:

1. Replicas of both releases run. Both write chunks and points in one transaction. Older replicas read points, newer ones read chunks.
2. The older replicas stop, and their `flock_instances` rows go with them. Rows left by crashed processes are named with `--ignore-instance`.
3. An operator runs `switch`. It checks every series (D290), refuses on any difference, and records `packed`.
4. Within one background round, every replica stops writing points.

Rolling back to the previous release stays possible after the switch. That release sets its point reads from `state == 'active'`, so on `packed` it reads chunks, as it did during an unfinished copy. It also writes points again, which is harmless. A rollback past the contract migration that drops the tables is refused as with any contract (D148).

`copying` and `paused` end without a check. Their reads already came from the chunks. A replica of this release leaves `flock_instances.mirrors_curves` false, so an older replica's copy can't publish `active` while one runs. Migration 0035 lets a `packed` database's chunk writes through the journal function, whose trigger stays until the contract.

The switch is a command, not a background job, because its check reads every point: about 96 GB on prod, from the disk that 042 saw saturated. An operator chooses when it runs and can slow it down with `--pause`. Using `mirrors_curves` to find older replicas was considered: older replicas set it too, in every state, so it can't tell the releases apart.

### D290. The parity check compares a SHA-256 of each series' exact points, one read-only snapshot per batch of runs

`python -m app.api.src.db.curve_migration check` reads runs in primary key order, 50 per transaction by default. Each batch is one `REPEATABLE READ, READ ONLY` transaction, so it sees both stores in the same snapshot. Writers add a request's chunk and points in one transaction, so a batch never sees one without the other.

For each series, PostgreSQL computes the point count and `sha256(string_agg(int4send(line) || float8send(value) ORDER BY line))` from `metric_points`, so only 40 bytes per series cross the network. The command reads the chunks through a cursor, decodes them as readers do, and hashes the same bytes: big-endian int32 line, then the value's 64 bits. Signed zeros, subnormals and NaN payloads therefore count as different values. It also refuses chunks that readers would misread: a blob size that matches neither encoding, or lines that are out of order within a chunk or overlap between chunks.

Each difference is logged with the run's pk and `entity/project/name`, the stream, the key, both point counts and the first differing line. The first line is found by reading that one series' points again, which only happens for series that differ, and only for the first 100 (`--max-mismatches`): a systemic difference would otherwise read every point twice and keep every difference in memory. The rest are counted. `--after` resumes after a run pk. `switch` always checks every run: `--runs` must be at least 1, and before it records `packed` it confirms that every run that existed when the check started, and still exists, was in a batch.

On a local TimescaleDB 2.32.1 container (4 CPUs, 4 GiB, warm cache), the check read 10M points in 200 runs of 100 series each in 5.6 s, about 1.8M points/s. That database's `metric_points` took 799 MB. On a copy of prod, on an idle 32-vCPU VM, the full check took about 1 to 1.5 hours. It read 18.65M points in 350 runs and found no differences. Prod itself will be slower, because its disk is shared with the services running on it: points there are interleaved by time across runs and mostly not cached, so the check is disk-bound. Plan for more than 1.5 hours, and use `--pause` if the API slows down.

The check logs its progress every 10 seconds with named fields. The first version passed them in the wrong order, so the prod copy's log showed the last run's pk (3,493) as the mismatch count and the `--after` value, and the point total as the series count. The final exit code and mismatch list were right. A test now checks each field of the progress and summary lines.

Three alternatives were dropped:

- **An order-independent hash over a sequential scan of the hypertable.** It reads the heap in order, but the scan can't be split into batches that each see one consistent snapshot of both tables.
- **Fetching every point and comparing in Python.** It sends about 16 GB more over the network for the same answer.
- **Decoding chunks in SQL.** PostgreSQL has no reader for D78's blobs, and writing one in PL/pgSQL would be slower than NumPy.

### D291. `FLOCK_TIMESCALE`, `FLOCK_TIMESCALE_ROLLUPS` and `FLOCK_TIMESCALE_MERGE_REFRESH` are removed

This release never installs TimescaleDB curves and never refreshes rollups, so the three settings are gone from `Settings`, the Compose files and the docs. `Settings.load` reads only the variables it knows, so an environment that still sets them starts as before.

The experimental layouts of 037's benchmark (`points`, `timescale`, `timescale_native`) are removed with their readers. A database that recorded one in `meta.experiment_metric_points` is refused at startup. Only throwaway benchmark databases had one. `tests/app/benchmark_series.py` keeps the packed arm.

`metric_points.py` keeps only the writes for `active` storage, and `curve_migration.py` only the switch and the check. The contract's release deletes both.

### D292. Compaction merges short chunks into blocks of up to 4,096 points and never rewrites a full one

Until now compaction merged all of a series' chunks into one: every 64 requests while the run was active, and when it finished. Each round rewrote every point the series had, so a run of n lines in requests of r lines rewrote about n² / (128 r) points per series over its life. On prod's p99.9 series (12,208 points) logged two lines a request, that is about 580,000 points written for 12,208 logged.

A series' chunks now split at full blocks, chunks of `Store.BLOCK` (4,096) points or more. Full blocks are never read or written by compaction. The chunks between two of them, and after the last, are its tail:

- **A tail before a full block** is merged whole. A rewind, an older replica, or a request of `BLOCK` points or more leaves one.
- **The last tail of an active run** merges like a binary counter: a chunk merges into the one before it while that one, counting only points beyond full blocks, is no longer. Each round's new chunk joins the run of equal sizes before it, so a tail keeps about log2(BLOCK / points per round) chunks of falling size, and a point is rewritten at most that many times before it lands in a full block.
- **Once a merge would fill a block**, the whole tail before it joins that merge. Otherwise the chunks before it would become a tail before a full block, and the next round would merge them again. With this rule a round's merges leave nothing to merge until new chunks arrive. A seeded randomized test checks that over thousands of request patterns, along with every point and value surviving, no overlaps and unique first lines.
- **A merge of more than `BLOCK` points** is cut into full blocks from its first line, the rest staying the last chunk. A block's `first_line` is its first point's line, so sparse metrics' blocks start at their own lines.

Compaction reads the series' chunk sizes first (no data), then deletes the chunks it merges with `RETURNING data`, so it reads and writes only the tail. Decoding, merging and encoding run in a worker thread, off the event loop. One transaction merges series until it has read `Store.COMPACT_BYTES` (64 MiB) of chunks, always at least one series. A run with more to merge, such as a `wandb sync` of a long run, keeps its `uncompacted` count and is claimed again on the next round, so no transaction holds a run's lock and its memory for long. If compacting a run fails, the error is logged and that replica leaves the run out for `Store.COMPACT_RETRY` (300 s), so one bad run can't hold up the others. Any chunk of `BLOCK` points or more counts as full, so the single large chunks that earlier compactions made stay as they are: no migration rewrites them.

A rewind trims the chunk that straddles its cut in place and deletes those after it, as before. A trimmed block is shorter than `BLOCK`, so it joins the tail and is merged on a later round.

During a rolling deploy an older replica still merges whole series into one chunk. A chunk of `BLOCK` points or more is a full block, so this release leaves it alone and new chunks start a new tail after it. A shorter one is the start of the tail and merges with it.

Reads concatenate chunks in `first_line` order, as before. A curve of n points is about n / 4,096 rows plus a few tail chunks, instead of one row. Every read loads every chunk of the requested series in one query, so the extra rows add little to it.

Measured with `python -m tests.app.benchmark_compaction` on a local TimescaleDB 2.32.1 container (4 CPUs, 4 GiB, data on its own disk): 2 runs, 2 lines per request. After every request it runs the compaction that is due, as a worker that keeps up would: every 64 requests while a run is active, and once when it finishes. "Before" is #291's compaction. Sizes are taken after a `VACUUM`. Reads are the median of 30 full reads (`max_points=0`) of the first run through the API, after 5 warm-up reads, cache warm:

| Run length | 6,000 lines, 201 series | | 30,000 lines, 21 series | |
| --- | --- | --- | --- | --- |
| | before | after | before | after |
| Points written to `series_chunks` per point logged | 25.06 | 4.37 | 119.31 | 4.49 |
| WAL written | 894 MB | 419 MB | 1,642 MB | 308 MB |
| Rows inserted into `series_chunks` | 1,224,894 | 1,224,894 | 639,870 | 639,870 |
| Rows deleted from it | 1,224,492 | 1,224,090 | 639,828 | 639,534 |
| `series_chunks` with its indexes and TOAST, after `VACUUM` | 48.9 MB | 35.2 MB | 55.4 MB | 17.0 MB |
| Its primary key | 3.7 MB | 3.3 MB | 1.8 MB | 4.0 MB |
| Chunks at the end (most in one series) | 402 (1) | 804 (2) | 42 (1) | 336 (8) |
| Read one metric | 6.5 ms | 5.4 ms | 8.1 ms | 8.7 ms |
| Read 20 metrics | 18.6 ms | 19.4 ms | 127.8 ms | 108.8 ms |

The point counts include the first write of each point, so compaction itself rewrote each point about 3.4 times after, against 24 and 118 times before. Before, the cost grows with the run's length. After, it stays below log2(4096 / 128) = 5 plus the seal.

Row counts barely move: every request inserts one chunk per series, and compaction deletes them all again, before and after. That churn, about 200 rows a request for 200 metrics, is what bloats the primary key. Bounded compaction leaves more rows behind, so its key is larger on long runs (4.0 MB against 1.8 MB). Reads stay within a millisecond for one metric, and 20 metrics read faster after on long runs.

Two alternatives were dropped:

- **Fixed-line blocks** (a block per 4,096 lines). Sparse metrics would get blocks of a few points, and a rewind would need line arithmetic. Counting points keeps blocks full whatever the logging rate.
- **Merging only at finish.** Active runs would keep a chunk per request until they finish, up to 109,002 rows for one series, and reads of long active runs would slow with them.

### D293. A run's tail is sealed when it finishes, even with no new points

Compaction claims a finished run only while `runs.uncompacted > 0`. A run that finished in a request without new curve points, through a run update or through crash detection, kept the tail of its last active round, so a finished run could keep several short chunks for good. Each of those three paths now adds one to `uncompacted` when the run leaves an active state, so the next round seals it: every tail is merged whole and cut into full blocks with the rest last.

A finished run that resumes is active again and its next rounds merge as D292 says. When it finishes again, its tail is sealed again.

### D294. Contracts 0036 and 0037 drop 037's curve storage, and their release refuses `active` storage

The objects go in two contract files, applied one after the other, each only if it exists:

| | `0036_detach_timescale_curves` | `0037_drop_timescale_curves` |
| --- | --- | --- |
| Triggers | `journal_curve_chunk` on `series_chunks`; `remove_points`, `truncate_points`, `retire_blocks`, `clear_blocks` on `run_metrics`; `forget_rewound_zoom_axis` on `runs` | |
| Tables | `metric_rollup_progress`, `metric_zoom_axes`, `curve_migration_pending`: small, and each has a foreign key to `runs` | `metric_points` (the hypertable), `metric_rollup_retired` |
| Continuous aggregates | | `metric_overviews`, then `metric_blocks`, which it reads |
| Functions | | `journal_curve_chunk`, `delete_metric_points`, `truncate_metric_points`, `retire_metric_blocks`, `forget_rewound_zoom_axis`, `install_metric_overviews`, `pack_metric_block`, `metric_line_now` |
| Columns and rows | `run_metrics.series_id`, `flock_instances.mirrors_curves` | the `curve_storage` row of `meta` becomes `dropped` |

0036 is the part that touches the tables every write uses, and it is short. It takes all its locks in one `LOCK TABLE runs, run_metrics, series_chunks, flock_instances IN ACCESS EXCLUSIVE MODE`, in the order writers take them (a run, then its series and chunks), so it never holds one lock while it waits for the next. Dropping a trigger or a column needs that lock anyway. While it waits, requests that read or write runs or curves queue behind it, so the file sets its own `lock_timeout` of 1 s, below the runner's 5 s: each attempt stalls them for about a second at most. The runner (D149) now tries a file again after a deadlock as well as after a lock timeout, up to 10 times. The tables with a foreign key to `runs` go here too, because dropping them takes a lock on `runs`.

0037 drops the 96 GB: the hypertable, its aggregates, the rest of the bookkeeping and the functions. No write touches any of them once 0036 has dropped the triggers, and it takes no lock that writes use. A test runs it while a transaction holds `ROW EXCLUSIVE` on `runs`, `run_metrics`, `series_chunks`, `flock_instances` and `meta`. The triggers go first because their functions delete from `metric_points` when runs are purged.

`metric_zoom_axes`, its trigger and `curve_migration_pending` come from expand migrations (0031, 0033), so every database has them, but only TimescaleDB curves used them. Migrations 0031 to 0035 stay as they are: the sequence is history.

The `curve_storage` row becomes `dropped` rather than going away. That tells a database whose TimescaleDB curves were dropped from one that never had them, which has no row.

The release that ships them writes no points, so `active` storage has to end before they run. Its replicas refuse to start on an `active` database with an error that names the switch, so a deploy from a release that still mirrors fails and Swarm rolls it back. Both contracts refuse too, in case they are forced with `--force` or applied by hand. Before each reads the state, it takes the switch's advisory lock (`curve_migration.LOCK` in the release before) and reads the `meta` row `FOR UPDATE`. A switch in progress therefore finishes first, and each reads the state it left. 0037 also refuses while 0036 hasn't run, which it tells by 0036's journal trigger or `curve_migration_pending` still being there. A contract applied by hand must go through `python -m app.api.src.db.migrate --contract`, or `psql -1 -v ON_ERROR_STOP=1 -f`: without `-1` and `ON_ERROR_STOP`, psql goes on after a refusal and commits each later statement on its own. `copying`, `paused` and `packed` need nothing more: nothing reads the points in any of them, and 0036 drops the journal that `copying` still feeds.

A contract applies only once every live replica knows it, and that has held for `FLOCK_CONTRACT_DELAY` (D147). With `FLOCK_MIGRATE_ON_STARTUP` off, the migration job applies them with `python -m app.api.src.db.migrate --contract`. Until then the release before, which reads chunks on `packed`, can still be rolled back to. After, it refuses to start (D148). Dropping the hypertable and the aggregates doesn't disturb the replicas' open connections.

The tests run on the TimescaleDB image with a server that keeps serving across the contracts. One fixture is shaped like prod and more:
- points past the first 65,536-line hypertable chunk
- both aggregates refreshed
- one chunk in the columnstore
- points written after the refresh, so both invalidation logs hold rows

Afterwards no hypertable, chunk, continuous aggregate or invalidation log row is left.

### D295. The `timescaledb` extension stays installed

> Superseded by [048](048-stock-postgres.md): the extension goes with Flock running, and PostgreSQL runs a stock image.

On the TimescaleDB 2.32.1 image with `timescaledb` in `shared_preload_libraries`, `DROP EXTENSION timescaledb` broke every open session that had run a statement since the extension was installed. It made no difference whether a session had created the extension, read a hypertable or only queried ordinary tables. After the drop:
- **Bare asyncpg connections** failed every later statement, `SELECT count(*)` on an ordinary table included, with `could not open relation with OID …`, until they reconnected.
- **Through an asyncpg pool**, as the API and the S3 proxies use, each such connection failed its next statement, here with `schema "_timescaledb_functions" does not exist`. The pool then replaced the connection, and later statements worked.
- **Unaffected:** a session that had connected but run nothing, the session that dropped the extension, and new sessions.

A contract runs while every replica holds such a pool, so dropping the extension there would fail a request on every pooled connection of every replica.

The contracts leave the extension, and the operations guide has the operator drop it with every Flock service stopped (`api`, `flock-s3`, `flock-s3-edge` and the migration job). That is also when it matters: before PostgreSQL moves to an image without TimescaleDB, because the extension's event triggers call its library on every DDL statement. The guide lists the files a stock image changes, and a dump taken before the drop still needs the TimescaleDB image to restore. The tests drop the extension after the contracts and restart Flock on the result.

Dropping it in the contract only when no hypertable remains was considered. It doesn't help, because the open sessions break whether or not other hypertables exist.

---

## 4. Rolling out

1. Deploy. Migration 0035 replaces the journal function and changes nothing else. Prod stays `active`, and every replica writes points as before.
2. Once only this release runs, run `check` in a one-off container. It writes nothing and can be stopped at any time and resumed with `--after`.
3. With no difference, run `switch`. It checks again and records `packed`. The `metric_points` write rate and the invalidation log's growth then fall to zero.

Rolling back is a redeploy of the previous release, before or after the switch (D289).

Bounded compaction (D292, D293) needs no migration and no step. Its release can roll out and back at any time: each release reads chunks of any size, and the older one merges whole series as it always did.

Then the contracts' release (D294, D295):

1. Merge and deploy it only once prod records `packed`. A replica refuses to start while storage is `active`.
2. 0036 and then 0037 run by themselves `FLOCK_CONTRACT_DELAY` after the last replica of the release before has gone, or from the migration job with `python -m app.api.src.db.migrate --contract` when `FLOCK_MIGRATE_ON_STARTUP` is off. 0037 drops the 96 GB of `metric_points` and frees the disk.
3. To move PostgreSQL to a stock image later, stop every Flock service, drop the `timescaledb` extension in every database that has it, and change the image and `shared_preload_libraries` (operations guide).

## 5. Known gaps

- **Prod's check time is an estimate.** The 1 to 1.5 hours (D290) come from a copy of prod on an idle VM. Prod's shared disk will make it slower.
- **A difference has no repair command.** The check reports it. Raw lines can't always settle which store is right, since a resend may overwrite a raw line while both stores keep the original value. Repairs are decided series by series.
- **SSE replays read more than on TimescaleDB.** A reconnect reads each series from the chunk holding its first missed line, and a compacted run's series is one chunk in this release. With bounded compaction (#292), new chunks are blocks of up to 4,096 points, so a reconnect reads one block and the tail. 037 measured 113 to 124 ms for a 100-line reconnect of a million-line run when the whole series was read, against 24 to 27 ms on TimescaleDB.
- **Every request still inserts a row per series, and compaction deletes it again.** That churn (D292's table) is unchanged by this release, and it bloats the `series_chunks` primary key. Prod's key is already bloated, and only `REINDEX INDEX CONCURRENTLY series_chunks_pkey` shrinks it; `VACUUM` doesn't.
- **Some short chunks stay before full blocks.** A request with 4,096 points or more for a series makes a full block in one chunk, and the tail before it is merged whole but stays short. The same happens to a finished run's short last chunk when the run resumes with such a request. Reads pay one more row for each.
- **Compaction only follows `uncompacted`, which counts requests.** A run's series are compacted together every 64 requests, however many points each carried. A run that logs a metric rarely still gets its tail merged on that schedule, which is harmless but not tuned.
- **The tables stay until the contract migrations.** That includes the 96 GB of `metric_points`, which a `VACUUM` won't return to the operating system.
- **The extension and the image stay.** Moving to a stock PostgreSQL image is a manual step with every Flock service stopped (D295). The contracts' tests can't show that a cluster has no other use for TimescaleDB.
