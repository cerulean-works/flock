# 037: comparing curve storage and moving existing runs to TimescaleDB

| | |
| --- | --- |
| Status | implemented; superseded by [044](044-packed-curves-only.md) (D288 to D291): packed chunks are the only curve store again, and the benchmark keeps only its packed arm |
| Date | 2026-12-01 to 2026-12-02 |
| Builds on | [020](020-zero-downtime-deploys.md) (expand migrations and rolling deploys), [034](034-runs-page-first-load.md) (workspace snapshots and sampled curves) |
| Amends | [012](012-postgres-only.md) (D78, packed curve storage) |

## 1. Goal

Flock stores its plotted values in packed `series_chunks` (D78). A short reconnect needs a small range of points, while an active workspace reads and samples many curves. We measured read latency, write throughput and disk use for four layouts. We also rehearsed moving existing run histories to TimescaleDB on the same PostgreSQL volume.

1. **Compare four layouts over the same API.** Measure one million-line run and eight concurrent 100,000-line runs through the W&B file stream, history API, binary dashboard and SSE endpoints.
2. **Preserve the plotted values.** Verify line numbers, exact floating-point values and the workspace curves across the migration.
3. **Switch reads after verification.** Keep accepting writes during the copy and keep packed chunks current for rollback.

---

## 2. Design decisions

### D260. The benchmark holds the API and workloads constant

| Layout | Writes | Reads |
| --- | --- | --- |
| `chunks` | Per-series blobs with background compaction | NumPy joins axes and samples curves |
| `points` | One PostgreSQL row per scalar, using binary COPY | Indexed range reads and SQL sampling |
| `timescale` | The same point rows in a TimescaleDB rowstore hypertable with 65,536 lines per partition | The same queries as the ordinary point table |
| `timescale_native` | Open rowstore chunk, historical columnstore segmented by series and ordered by line, and a continuous aggregate | Batched reads of materialized 1,024-line blocks and the live suffix, with exact sampling and extrema |

Each point has a `series_id`, a W&B line number and a float64 value. The series catalog identifies the run, stream and metric. Line numbers align sparse metrics with their axes, including repeated steps and missing timestamps. A write holds the run lock until its points, raw lines, updated cursor and notification commit together. A resend may update a raw line while retaining the original plotted point. Seed and import use the same point writer. Run metadata, raw lines, logs and both sample caches use the existing PostgreSQL tables.

### D261. Rowstore uses the line index for reconnects and a SQL sampler for dashboards

An SSE reconnect queries the missing line range. On a dashboard cache miss, the two rowstore point arms run one SQL sampler per present curve. It aligns x and y by line using two index-ordered scans. Each downsampled point carries the FLK2 minimum and maximum envelope. A worker thread computes axis knots with the existing NumPy algorithm. The JSON history endpoints load the selected series and axis into NumPy to apply the requested cap. Finished runs read cached samples by line count from memory or PostgreSQL. The sampler follows the existing rules. [Dashboard sampling rules](../../../../docs/source/app/point-sampling.md).

Concurrent writers crossing a new chunk boundary exposed a deadlock with a foreign key from the hypertable to the catalog. Creating the chunk needed a stronger lock on the catalog that writers had already modified. The point layouts resolve IDs within the run transaction and remove points on purge through a catalog delete trigger.

### D262. Native TimescaleDB reads historical blocks and the live suffix together

The native arm resolves keys for both streams together and uses one binary COPY per file-stream request. The continuous aggregate groups each series by `time_bucket(1024, line)` and stores the count, first line, exact positions of sparse points, values and extrema. Regular values use two float64s per block when they reconstruct every original value exactly. Other blocks retain the original values for full-history exports, custom axes and display-bucket boundaries. The dashboard fetches the packed historical block payloads. It combines extrema of whole blocks and reads individual values at sample positions and inside blocks that cross a display boundary. Irregular axes keep the original alignment and knot algorithm. Short SSE reconnects query the raw index directly.

Each run starts at line zero, so a short run can write into history that a longer run has already materialized. Those writes reach the continuous aggregate on its next refresh. Flock records a refreshed line count for each run and stream and reads newer lines from the hypertable in the same database snapshot. Background workers coalesce overlapping refresh ranges and advance each recorded count after the refresh succeeds. They convert closed raw chunks with at least 4,096 newer lines to columnstore. New runs can still write to those chunks. On purge, the catalog delete removes raw segments and queues the retired series for an aggregate refresh. The worker also clears materialized data after a reset. [Real-time aggregate semantics](https://www.tigerdata.com/docs/learn/continuous-aggregates/real-time-aggregates) and [columnstore conversion](https://www.tigerdata.com/docs/reference/timescaledb/hypercore/convert_to_columnstore).

### D263. Activate native reads after the packed data has been verified

Compose and Swarm use PostgreSQL 18 with TimescaleDB preloaded. Migration `0031_curve_migration.sql` adds `curve_migration_pending` and `flock_instances.mirrors_curves`. With `FLOCK_TIMESCALE` enabled, the API installs the native layout beside the packed chunks and queues the existing series. Packed chunks supply the plotted values, including values from W&B lines whose raw payload was later overwritten. The worker copies up to 65,536 line positions for one series under the run lock, compares the line numbers and exact float64 bytes, and commits its position. Old writers journal changes to the queue while reads keep using chunks.

Once the queue is empty and the older API replicas have drained, Flock takes a short write barrier and publishes `active`. The API reads curves from TimescaleDB and writes to both layouts in the same transaction. To restore packed reads, stop the writers and set the mode to `paused` before restarting. The previous release can then write again. The queue tracks changes for verification if the migration resumes. [Migrating metric curves](../../../../docs/source/app/operations.md#migrating-metric-curves).

---

## 3. Plan

1. Build the ordinary point table and the TimescaleDB rowstore arm. Compare file-stream writes, history, workspace and SSE against packed chunks.
2. Add native columnstore and continuous aggregates. Repeat the packed-chunk control with both regular and irregular histories. Verify that deleting a run removes its points and materialized blocks.
3. Put the TimescaleDB binaries on PostgreSQL 18 and add the resumable copy, parity checks and read switch. Retain the packed values through the rollback window.
4. Rehearse the upgrade on a restored volume with room for both layouts and WAL. Time readiness and activation against the 15-minute self-hosted maintenance budget. Compare counts, exact point values, FLK2 curves, mappings, envelopes, full histories and SSE replays. Exercise retries, concurrent writes, purge and rollback before accepting the migration.

## 4. How it was actually built

- `core/metric_points.py` implements the catalog and point layouts. `core/metric_rollups.py` implements exact block encoding, refresh and native reads. `db/curve_migration.py` installs the journal, verifies each window and coordinates activation across replicas.
- The 2026-12-01 benchmarks ran in a Linux x86-64 VM with an Intel Xeon Gold 6230 and a virtual disk. Every arm used PostgreSQL 18.7. The rowstore comparison ran first, followed by the native comparison and its paired controls.
- In the 2026-12-02 rehearsal, eight irregular runs of 35,000 lines each were generated through the benchmark client on a PostgreSQL 18.4 volume. PostgreSQL 18.7 with TimescaleDB 2.32.1 and the new API verified 1,139,688 metric points on the same volume. From API process startup, the API served requests after 0.70 s and activated TimescaleDB after 13.26 s. The 24 workspace curves, 24 axis mappings and envelopes matched across the upgrade, and the next 100 lines were accepted. The timings exclude the database restart. CI also upgrades a volume from before migration `0031`.
- The default application suite in the benchmark run passed all 742 tests with the TimescaleDB image and built web app.

### Reproduce the comparison

Run these from the repository root with the test dependencies installed and Docker running. Use fresh output filenames. The runner appends each round and its query plans to the chosen file.

```bash
uv run --no-sync python -m tests.app.benchmark_series \
  --layouts chunks points timescale --output curve-results.jsonl
uv run --no-sync python -m tests.app.benchmark_series --profile irregular \
  --layouts chunks timescale_native --output native-results.jsonl
uv run --no-sync python -m tests.app.benchmark_series --profile regular \
  --layouts timescale_native chunks --output native-results.jsonl
```

The native comparison runs both profiles sequentially. The irregular profile repeats some steps, varies timestamp spacing and adds deterministic noise and occasional spikes to loss. Both layouts receive the same requests for a given profile.

The runner creates a fresh container and anonymous volume per layout and workload, binds an ephemeral loopback port and deletes both resources at the end. It pins the TimescaleDB 2.32.1 image by digest. Each database gets four CPUs, 4 GiB RAM, 256 MiB shared buffers and 32 MiB work memory. PostgreSQL durability settings are enabled. The API and HTTP clients run on the host.

For a smoke run and the point-layout API parity tests, use these commands.

```bash
uv run --no-sync python -m tests.app.benchmark_series --layouts timescale_native \
  --long 1000 --parallel 150 --batches 20 --rounds 1 --output curve-smoke.jsonl
FLOCK_TEST_POSTGRES_IMAGE=timescale/timescaledb:2.32.1-pg18 \
  uv run --no-sync python -m pytest -q -n 0 tests/app/test_metric_points.py
```

### Workload and measurements

For each workload the runner first loads deterministic data through HTTP in batches of 5,000 lines, flushes background work and refreshes PostgreSQL statistics. Each history line carries step, runtime, timestamp and loss. Validation loss is sparse and a system sample arrives every 50 lines. The benchmark runs three measurement rounds.

1. Append 128 consecutive 50-line requests per run. Record acknowledged metric points per second and end-to-end request p50, p95 and p99. Flush background work before measuring the WAL generated.
2. Append another 128 requests per run in bursts. Start each burst together with an HTTP read. Measure the inline workspace, curves including system metrics, 500-point loss history and full loss history five times each. Writers can finish their burst before a long read completes.
3. Reconnect to SSE exactly 100 lines behind and verify every replayed line. Probe `/healthz` every 100 ms throughout the measured load. Record the largest probe latency, errors, total database size, curve storage including indexes, WAL and the count of deleted chunk rows.
4. After all three rounds, finish the runs. Measure a workspace with both sample caches empty, with a memory hit, and with a persisted sample hit after clearing the memory cache. Repeat each state three times. PostgreSQL and OS file caches remain warm.

The JSON Lines output includes each read duration and the `EXPLAIN (ANALYZE, BUFFERS)` plans for the loss range read and point sampler. Throughput counts every stored scalar, including axis values. HTTP history timings include decoding JSON on the client. Workspace timings include receiving the binary response. Total database sizes include common raw data, indexes and space PostgreSQL can reuse.

## 5. Benchmark results

### Continuous aggregates and columnstore

For a million-line regular run, the native TimescaleDB layout cut workspace p95 from the rowstore experiment's 4.04 s to 215 ms. The paired packed-chunk control took 169 ms. For eight regular runs, native TimescaleDB took 337 ms and packed chunks took 200 ms.

The native experiment repeats the packed-chunk control on the same host for both regular and irregular histories. Each combination of workload, data profile and layout gets three rounds. Both experiments use the same PostgreSQL image, resource limits, application routes, sample counts and cache procedure. The native curve size includes the raw hypertable and indexes, materialized hypertable and indexes, catalog, refresh progress and cleanup queue.

The million-line irregular run took 451 ms at workspace p95 on native TimescaleDB and 202 ms on packed chunks. Its 100-line SSE reconnect took 24 ms and 124 ms respectively. Native TimescaleDB also wrote less WAL and used 70 MiB for curves, compared with 102 MiB on chunks. Measured write throughput depends on whether the clock stops when writers receive their last acknowledgement or after background work drains. Both are reported below. The eight-run irregular test likewise favored packed chunks on workspace reads and TimescaleDB on reconnects.

#### HTTP read p95 in milliseconds

Each p95 uses 15 reads. Workspace includes all active runs. Each history or SSE call reads one run.

| Profile | Seed | Layout | Workspace | Curves incl. system | History 500 | Full history | 100-line SSE |
| --- | --- | --- | --- | --- | --- | --- | --- |
| regular | 1 × 1M | chunks | 168.5 | 174.8 | 69.2 | 280.2 | 113.9 |
| regular | 1 × 1M | native | 215.1 | 187.8 | 77.7 | 325.2 | 27.4 |
| regular | 8 × 100k | chunks | 200.0 | 208.8 | 52.0 | 88.5 | 33.9 |
| regular | 8 × 100k | native | 336.8 | 375.3 | 83.5 | 141.6 | 27.4 |
| irregular | 1 × 1M | chunks | 202.3 | 198.8 | 69.4 | 306.8 | 124.4 |
| irregular | 1 × 1M | native | 451.0 | 462.2 | 202.9 | 406.5 | 24.3 |
| irregular | 8 × 100k | chunks | 253.8 | 248.7 | 51.2 | 101.2 | 35.3 |
| irregular | 8 × 100k | native | 625.7 | 623.8 | 98.8 | 145.1 | 18.6 |

#### Write throughput, latency and storage

Rates and per-round p95s are medians over three rounds. Steady throughput ends at the last acknowledgement. Including drain also charges the time to finish pending work after that burst. Mixed throughput covers writer-active time. WAL covers all database activity in each phase, including maintenance. Sizes are from the last measured round.

| Profile | Seed | Layout | Steady points/s | Including drain | Mixed points/s | Mixed write p95 (ms) | Steady / mixed WAL (MiB) | Curve MiB | Total MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| regular | 1 × 1M | chunks | 9,379 | 7,578 | 5,164 | 130.7 | 37.2 / 39.4 | 101.0 | 280.8 |
| regular | 1 × 1M | native | 8,506 | 8,334 | 5,264 | 101.0 | 4.8 / 4.7 | 41.6 | 222.4 |
| regular | 8 × 100k | chunks | 52,487 | 43,813 | 32,376 | 114.3 | 53.7 / 53.1 | 108.3 | 299.9 |
| regular | 8 × 100k | native | 45,223 | 42,575 | 33,684 | 91.4 | 45.0 / 39.6 | 37.3 | 229.6 |
| irregular | 1 × 1M | chunks | 9,197 | 7,199 | 4,462 | 155.1 | 38.4 / 37.9 | 101.6 | 284.2 |
| irregular | 1 × 1M | native | 7,960 | 7,808 | 6,431 | 49.0 | 4.9 / 4.9 | 70.2 | 253.9 |
| irregular | 8 × 100k | chunks | 50,001 | 43,914 | 32,398 | 125.2 | 53.5 / 55.0 | 88.8 | 281.0 |
| irregular | 8 × 100k | native | 44,482 | 44,254 | 33,039 | 81.1 | 39.1 / 48.6 | 69.8 | 262.6 |

#### Setup, health probes and finished-run caches

The seed timing includes loading, draining pending compaction or refresh, and updating database statistics. The native layout took longer to prepare on every workload. Cache timings are medians of three requests per cache state. All health probes succeeded.

| Profile | Seed | Layout | Seed and prepare (s) | Max health (ms) | Miss / memory / persisted (ms) |
| --- | --- | --- | --- | --- | --- |
| regular | 1 × 1M | chunks | 71.8 | 91.3 | 165.1 / 21.0 / 21.7 |
| regular | 1 × 1M | native | 87.0 | 166.2 | 128.2 / 27.1 / 26.7 |
| regular | 8 × 100k | chunks | 15.8 | 62.8 | 112.5 / 18.9 / 18.9 |
| regular | 8 × 100k | native | 25.6 | 105.8 | 134.6 / 22.1 / 20.4 |
| irregular | 1 × 1M | chunks | 71.0 | 177.4 | 146.1 / 15.1 / 23.6 |
| irregular | 1 × 1M | native | 89.6 | 47.0 | 418.5 / 31.9 / 24.1 |
| irregular | 8 × 100k | chunks | 16.0 | 97.5 | 154.4 / 28.6 / 34.8 |
| irregular | 8 × 100k | native | 26.3 | 137.8 | 424.5 / 23.7 / 23.6 |

The query plans confirm that the single-run dataset used 15 columnstore chunks and 5,130 materialized blocks. The eight-run dataset used two columnstore chunks and 5,448 blocks. On the final snapshot, `EXPLAIN ANALYZE` reported 11–21 ms for the batched history query across the four native cases. Endpoint timings also include delivery of the block payloads, decoding, axis alignment, packing and HTTP. After collecting every timing, the benchmark deleted one run per dataset and verified that its raw points and materialized blocks were removed.

### Rowstore comparison

On the million-line run, the TimescaleDB rowstore reduced the p95 for a 100-line reconnect from 106 ms to 26 ms and raised mixed write throughput from 5,230 to 9,108 points/s. Active workspace p95 rose from 185 ms to 4.04 s, steady write throughput fell from 9,975 to 8,671 points/s, and the curve tables and indexes grew from 101 MiB to 340 MiB. The ordinary PostgreSQL point table showed a similar trade-off.

The million-line TimescaleDB loss-range query read 100 rows from one chunk in 0.13 ms. The 500-point dashboard sampler aligned 1,038,400 pairs across 16 chunks, used temporary files for its window aggregates, and took 2.98 s for the loss curve alone. The ordinary point-table sampler took 2.77 s. Finished workspace loads were much faster once samples had been cached.

With eight active runs, the TimescaleDB rowstore also improved reconnects, from 25 ms to 14 ms p95. Its mixed write throughput rose 3%, while steady write throughput fell 15% and workspace p95 rose from 209 ms to 4.64 s.

#### Active reads

HTTP p95 in milliseconds, using the rounded 95th-percentile index across 15 requests of each kind. Workspace and curves include every run in the workload. History and SSE read one run. The full history request returns every point.

| Seed workload | Layout | Workspace | Curves incl. system | History, cap 500 | Full history | SSE, last 100 lines |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 1M | chunks | 185.2 | 167.9 | 64.0 | 276.0 | 106.2 |
| 1 × 1M | points | 4,063.9 | 4,165.0 | 742.9 | 958.8 | 28.3 |
| 1 × 1M | timescale | 4,038.9 | 4,091.7 | 740.1 | 956.0 | 26.2 |
| 8 × 100k | chunks | 209.4 | 220.5 | 47.0 | 85.9 | 25.3 |
| 8 × 100k | points | 4,511.3 | 4,632.6 | 190.8 | 218.9 | 20.8 |
| 8 × 100k | timescale | 4,644.2 | 4,826.9 | 189.1 | 219.7 | 14.3 |

#### Writes and WAL

Each value is the median of three rounds. Write latency is the median of the three round-level p95s. Steady and mixed WAL each cover 6,400 appended history lines per run plus the accompanying system events, raw lines, indexes and background work.

| Seed workload | Layout | Steady points/s | Steady write p95 (ms) | Mixed points/s | Mixed write p95 (ms) | Steady / mixed WAL (MiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 1M | chunks | 9,975 | 30.3 | 5,230 | 116.1 | 37.2 / 39.5 |
| 1 × 1M | points | 9,979 | 31.8 | 8,622 | 41.4 | 4.6 / 4.7 |
| 1 × 1M | timescale | 8,671 | 35.8 | 9,108 | 40.9 | 4.6 / 4.7 |
| 8 × 100k | chunks | 52,602 | 41.1 | 35,250 | 103.3 | 53.5 / 53.6 |
| 8 × 100k | points | 43,670 | 49.9 | 35,268 | 73.3 | 37.4 / 37.6 |
| 8 × 100k | timescale | 44,617 | 48.9 | 36,357 | 73.2 | 37.4 / 37.6 |

#### Storage, responsiveness and finished runs

Sizes are from the end of round three. Finished workspace latencies are medians of three requests per cache state. The maximum health probe covers all three rounds of each workload. Every probe succeeded. Packed chunk compaction deleted 5,956 chunk rows across the single-run rounds and 42,506 across the eight-run rounds.

| Seed workload | Layout | Curve / total database (MiB) | Max health probe (ms) | Finished workspace, cache miss / memory / persisted (ms) |
| --- | --- | ---: | ---: | ---: |
| 1 × 1M | chunks | 100.9 / 280.7 | 168.4 | 134.6 / 18.0 / 34.4 |
| 1 × 1M | points | 337.9 / 517.5 | 175.3 | 4,049.2 / 32.5 / 34.4 |
| 1 × 1M | timescale | 340.3 / 520.3 | 72.5 | 4,140.3 / 22.0 / 18.9 |
| 8 × 100k | chunks | 75.8 / 267.4 | 93.7 | 126.1 / 26.6 / 24.4 |
| 8 × 100k | points | 360.6 / 551.8 | 114.5 | 4,430.8 / 25.0 / 16.9 |
| 8 × 100k | timescale | 360.9 / 552.2 | 111.7 | 4,565.9 / 22.1 / 18.4 |

## 6. Known gaps

- The benchmarks measure isolated layouts on one host. Deployments also write packed chunks through the rollback window, adding work and storage beyond the benchmark's native arm.
- Native dashboards still fetch the historical block payloads. Packed chunks had the lowest workspace p95 for all four paired workloads.
- The separately marked `TestCurves` latency suite exercises packed chunks. All four tests exceeded their absolute budgets on this VM, as they did on the pre-change baseline. The newest 50 runs' loss history took 30.91 ms p50 and 38.02 ms p95 against 10 ms and 20 ms budgets.
- Direct SQL inserts into the experimental point table bypass the catalog check that the application applies when it writes points.
