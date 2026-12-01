# Comparing curve storage for long training runs

The experiment measures how Flock reads and writes training and system metrics for a million-line run and for eight concurrent 100,000-line runs. Each layout serves the same W&B file stream, history API, binary dashboard and SSE endpoints.

## Continuous aggregates and columnstore

**Packed chunks had the lowest workspace p95 in this comparison.** The native TimescaleDB layout brings a million-line regular workspace down from the rowstore experiment's 4.04 s to 215 ms p95. The paired packed-chunk control was still faster at 169 ms. With eight regular runs the corresponding p95s were 337 ms and 200 ms. The deployment now selects the native layout after a verified migration. During the rollback window it also writes packed chunks, which adds storage and write work beyond the isolated native benchmark.

The native experiment repeats the packed-chunk control on the same host for both regular and irregular histories. Each combination of workload, data profile and layout gets three rounds. The PostgreSQL image, resource limits, application routes, sample counts and cache procedure match the original experiment. The native curve size includes the raw hypertable and indexes, materialized hypertable and indexes, catalog, refresh progress and cleanup queue.

The million-line irregular run took 451 ms at workspace p95 on native TimescaleDB and 202 ms on packed chunks. Its 100-line SSE reconnect took 24 ms and 124 ms respectively. Native TimescaleDB also wrote less WAL and used 70 MiB for curves, compared with 102 MiB on chunks. Measured write throughput depends on whether the clock stops when writers receive their last acknowledgement or after background work drains. Both are reported below. The eight-run irregular test likewise favored packed chunks on workspace reads and TimescaleDB on reconnects.

### HTTP read p95 in milliseconds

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

### Write throughput, latency and storage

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

### Setup, health probes and finished-run caches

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

The query plans confirm that the single-run dataset used 15 columnstore chunks and 5,130 materialized blocks. The eight-run dataset used two columnstore chunks and 5,448 blocks. On the final snapshot, EXPLAIN ANALYZE reported 11–21 ms for the batched history query across the four native cases. Endpoint timings also include delivery of the block payloads, decoding, axis alignment, packing and HTTP. After collecting every timing, the benchmark deleted one run per dataset and verified that its raw points and materialized blocks were removed. [Native and control measurements with query plans](035-curve-storage-native-results.jsonl).

The default application suite passed all 742 tests with the TimescaleDB image and built web app. The separately marked `TestCurves` latency suite uses the packed-chunk path. All four tests exceeded their absolute latency budgets on this VM, as they did on the pre-change baseline. For example, the newest 50 runs' loss history took 30.91 ms p50 and 38.02 ms p95 against 10 ms and 20 ms budgets.

## Rowstore comparison

On the million-line run, the TimescaleDB rowstore reduced the p95 for a 100-line reconnect from 106 ms to 26 ms and raised mixed write throughput from 5,230 to 9,108 points/s. Active workspace p95 rose from 185 ms to 4.04 s, steady write throughput fell from 9,975 to 8,671 points/s, and the curve tables and indexes grew from 101 MiB to 340 MiB. The ordinary PostgreSQL point table showed a similar trade-off.

The million-line TimescaleDB loss-range query read 100 rows from one chunk in 0.13 ms. The 500-point dashboard sampler aligned 1,038,400 pairs across 16 chunks, used temporary files for its window aggregates, and took 2.98 s for the loss curve alone. The ordinary point-table sampler took 2.77 s. Finished workspace loads were much faster once samples had been cached.

With eight active runs, the TimescaleDB rowstore also improved reconnects, from 25 ms to 14 ms p95. Its mixed write throughput rose 3%, while steady write throughput fell 15% and workspace p95 rose from 209 ms to 4.64 s.

### Active reads

HTTP p95 in milliseconds, using the rounded 95th-percentile index across 15 requests of each kind. Workspace and curves include every run in the workload. History and SSE read one run. The full history request returns every point.

| Seed workload | Layout | Workspace | Curves incl. system | History, cap 500 | Full history | SSE, last 100 lines |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 1M | chunks | 185.2 | 167.9 | 64.0 | 276.0 | 106.2 |
| 1 × 1M | points | 4,063.9 | 4,165.0 | 742.9 | 958.8 | 28.3 |
| 1 × 1M | timescale | 4,038.9 | 4,091.7 | 740.1 | 956.0 | 26.2 |
| 8 × 100k | chunks | 209.4 | 220.5 | 47.0 | 85.9 | 25.3 |
| 8 × 100k | points | 4,511.3 | 4,632.6 | 190.8 | 218.9 | 20.8 |
| 8 × 100k | timescale | 4,644.2 | 4,826.9 | 189.1 | 219.7 | 14.3 |

### Writes and WAL

Each value is the median of three rounds. Write latency is the median of the three round-level p95s. Steady and mixed WAL each cover 6,400 appended history lines per run plus the accompanying system events, raw lines, indexes and background work.

| Seed workload | Layout | Steady points/s | Steady write p95 (ms) | Mixed points/s | Mixed write p95 (ms) | Steady / mixed WAL (MiB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 1M | chunks | 9,975 | 30.3 | 5,230 | 116.1 | 37.2 / 39.5 |
| 1 × 1M | points | 9,979 | 31.8 | 8,622 | 41.4 | 4.6 / 4.7 |
| 1 × 1M | timescale | 8,671 | 35.8 | 9,108 | 40.9 | 4.6 / 4.7 |
| 8 × 100k | chunks | 52,602 | 41.1 | 35,250 | 103.3 | 53.5 / 53.6 |
| 8 × 100k | points | 43,670 | 49.9 | 35,268 | 73.3 | 37.4 / 37.6 |
| 8 × 100k | timescale | 44,617 | 48.9 | 36,357 | 73.2 | 37.4 / 37.6 |

### Storage, responsiveness and finished runs

Sizes are from the end of round three. Finished workspace latencies are medians of three requests per cache state. The maximum health probe covers all three rounds of each workload. Every probe succeeded. Packed chunk compaction deleted 5,956 chunk rows across the single-run rounds and 42,506 across the eight-run rounds.

| Seed workload | Layout | Curve / total database (MiB) | Max health probe (ms) | Finished workspace, cache miss / memory / persisted (ms) |
| --- | --- | ---: | ---: | ---: |
| 1 × 1M | chunks | 100.9 / 280.7 | 168.4 | 134.6 / 18.0 / 34.4 |
| 1 × 1M | points | 337.9 / 517.5 | 175.3 | 4,049.2 / 32.5 / 34.4 |
| 1 × 1M | timescale | 340.3 / 520.3 | 72.5 | 4,140.3 / 22.0 / 18.9 |
| 8 × 100k | chunks | 75.8 / 267.4 | 93.7 | 126.1 / 26.6 / 24.4 |
| 8 × 100k | points | 360.6 / 551.8 | 114.5 | 4,430.8 / 25.0 / 16.9 |
| 8 × 100k | timescale | 360.9 / 552.2 | 111.7 | 4,565.9 / 22.1 / 18.4 |

The comparison ran on 2026-12-01 in a Linux x86-64 VM with an Intel Xeon Gold 6230 and a virtual disk, using PostgreSQL 18.7 on all arms. The results describe this workload and host. Every round, cache measurement and query plan is available in the [raw JSON Lines results](035-curve-storage-results.jsonl).

## Reproduce the comparison

From the repository root, with the test dependencies installed and Docker running, choose a new output filename. The runner appends each completed round and its query plans to that file.

```sh
uv run --no-sync python -m tests.app.benchmark_series --output curve-results.jsonl
```

A quick check runs the TimescaleDB arm on smaller inputs.

```sh
uv run --no-sync python -m tests.app.benchmark_series --layouts timescale_native \
  --long 1000 --parallel 150 --batches 20 --rounds 1 --output curve-smoke.jsonl
```

To check API and data parity on the point layouts, run the regression tests with the extension available.

```sh
FLOCK_TEST_POSTGRES_IMAGE=timescale/timescaledb:2.32.1-pg18 \
  uv run --no-sync python -m pytest -q -n 0 tests/app/test_metric_points.py
```

The runner creates a fresh container and anonymous disk volume for each layout and workload, binds an ephemeral port on loopback and removes the container and volume when it finishes. It pins the TimescaleDB 2.32.1 image by digest. Each database gets four CPUs, 4 GiB RAM, 256 MiB shared buffers and 32 MiB work memory. PostgreSQL durability settings are enabled. The API and HTTP clients run on the host.

To reproduce the native comparison, run the two profiles sequentially. The irregular profile repeats some steps, varies the spacing of timestamps and adds deterministic noise and occasional spikes to loss. Both layouts receive identical requests within each profile.

```sh
uv run --no-sync python -m tests.app.benchmark_series --profile irregular \
  --layouts chunks timescale_native --output native-results.jsonl
uv run --no-sync python -m tests.app.benchmark_series --profile regular \
  --layouts timescale_native chunks --output native-results.jsonl
```

## What each arm measures

| Layout | Writes | Reads |
| --- | --- | --- |
| `chunks` | Flock's existing per-series blobs and background compaction | NumPy joins axes and samples curves |
| `points` | One PostgreSQL row per scalar, using binary COPY | Indexed range reads and SQL sampling |
| `timescale` | The same point rows in a TimescaleDB rowstore hypertable with 65,536 lines per partition | The same queries as the ordinary point table |
| `timescale_native` | Open rowstore chunk, historical columnstore segmented by series and ordered by line, and a continuous aggregate | Batched reads of materialized 1,024-line blocks and the live suffix, with exact sampling and extrema |

Each point has a `series_id`, a W&B line number and a float64 value. The series catalog identifies the run, stream and metric. Line numbers align sparse metrics with their axes, including repeated steps and missing timestamps. A write holds the run lock until its points, raw lines, updated cursor and notification commit together. The native arm resolves the keys from both streams together and uses one binary COPY per file stream request. A resend may update a raw line while retaining the original plotted point. Seed and import use the same point writer. Run metadata, raw lines, logs and the two existing sample caches use their existing PostgreSQL tables.

On a dashboard cache miss, the two rowstore point arms execute one SQL sampler per present curve. The sampler opens two index-ordered scans to align x and y by line before sampling. Each downsampled point carries the existing FLK2 minimum and maximum envelope. Axis knots use the existing NumPy algorithm on a worker thread. The JSON history endpoints load the selected series and axis and apply the requested cap in NumPy. An SSE reconnect queries the missing line range. Finished runs still read samples by line count from memory or PostgreSQL. The sampler preserves the [dashboard sampling rules](../../../../docs/source/app/point-sampling.md).

Concurrent writers crossing a new chunk boundary exposed a deadlock when the hypertable had a foreign key back to the catalog. Creating the chunk needed a stronger lock on the same catalog that writers had already modified. The point layouts resolve IDs within the run transaction and use a catalog delete trigger to remove points on purge. Direct SQL inserts into the experimental point table bypass that check.

### Native TimescaleDB reads and maintenance

The native layout groups each series by `time_bucket(1024, line)`. The continuous aggregate stores the count, first line, exact positions of sparse points, values and extrema. Regular values occupy two float64s per block only when every original value can be reconstructed exactly. Other blocks retain the original values for full-history exports, custom axes and the edges of display buckets. The dashboard combines the extrema of whole blocks and reads individual values at sample positions and inside blocks split by a display boundary. It still fetches the packed historical block payloads. An irregular axis uses the original alignment and knot algorithm. Short SSE reconnects query the raw index directly.

Each run starts at line zero. A short run can insert into already-materialized history for a much longer run. TimescaleDB's real-time aggregate alone does not expose those historical inserts until a refresh. Flock records a separate refreshed line count for each run and stream, and reads every newer line directly from the hypertable in the same database snapshot. Background workers coalesce overlapping refresh ranges. The worker advances each run's recorded count after the refresh succeeds and converts closed raw chunks with at least 4,096 newer lines to columnstore. New runs can write to those chunks. On purge, the catalog delete removes raw segments and queues the retired series for an aggregate refresh. The worker also clears materialized data after a reset. [Real-time aggregate semantics](https://www.tigerdata.com/docs/learn/continuous-aggregates/real-time-aggregates) and [columnstore conversion](https://www.tigerdata.com/docs/reference/timescaledb/hypercore/convert_to_columnstore).

## Workload and measurements

For each workload the runner first loads deterministic data through HTTP in batches of 5,000 lines, flushes background work and refreshes PostgreSQL statistics. Each history line carries step, runtime, timestamp and loss. Validation loss is sparse and a GPU sample arrives every 50 lines. The benchmark runs three measurement rounds.

1. Append 128 consecutive 50-line requests per run. Record acknowledged metric points per second and end-to-end request p50, p95 and p99. Flush background work before measuring the WAL generated.
2. Append another 128 requests per run in bursts. Start each burst together with an HTTP read. Measure the inline workspace, curves including system metrics, 500-point loss history and full loss history five times each. Writers can finish their burst before a long read completes.
3. Reconnect to SSE exactly 100 lines behind and verify every replayed line. Probe `/healthz` every 100 ms throughout the measured load. Record the largest probe latency, errors, total database size, curve storage including indexes, WAL and the count of deleted chunk rows.
4. After all three rounds, finish the runs. Measure a workspace with both sample caches empty, with a memory hit, and with a persisted sample hit after clearing the memory cache. Repeat each state three times. PostgreSQL and OS file caches remain warm.

The JSON Lines output includes each read duration and the `EXPLAIN (ANALYZE, BUFFERS)` plans for the loss range read and point sampler. Throughput counts every stored scalar, including axis values. HTTP history timings include decoding JSON on the client. Workspace timings include receiving the binary response. Total database sizes include common raw data, indexes and space PostgreSQL can reuse.

## Moving an existing installation

The comparison installs each point layout in an empty database. The shipped online upgrade from packed chunks is documented in [Migrating metric curves](../../../../docs/source/app/operations.md#migrating-metric-curves). The benchmark results above are for isolated layouts. The deployment also maintains packed chunks during its rollback window.

A local upgrade rehearsal on 2026-12-02 started on a PostgreSQL 18.4 volume with eight irregular runs of 35,000 history lines each, generated through the benchmark file-stream client. On the same volume, PostgreSQL 18.7 with TimescaleDB 2.32.1 and the new API verified 1,139,688 metric points. Measured from API process startup, the API served requests after 0.70 s and activated TimescaleDB after 13.26 s. The 24 workspace curves, 24 axis mappings and envelopes matched across the upgrade, and the next 100 lines were accepted. These timings exclude the database container restart. The regression suite also upgrades an actual pre-0030 volume in CI.

1. Take and restore a backup. Install the matching PostgreSQL extension binaries on the primary and replicas. Create the point schema alongside the existing chunks, with enough free space for both layouts, WAL and indexes.
2. Roll out transactional dual writes while reads continue using chunks. Backfill the retained chunk values in bounded batches, with a restartable per-series cursor. Reading the chunks preserves the plotted values of overwritten W&B lines. Handle concurrent appends and purges under the same run lock as live writes.
3. Compare counts and line/value pairs for every series, then compare FLK2 curves, mappings, envelopes, full histories and SSE replays across both layouts. Exercise a failed batch, restart, purge and rollback on the restored copy.
4. Time the write pause, drain, final parity check, read switch and resume together. The self-hosted maintenance budget is 15 minutes. Keep dual writes and the original chunks through the rollback window so reads can switch back immediately. Retire the old data only after the operator accepts the migration.
