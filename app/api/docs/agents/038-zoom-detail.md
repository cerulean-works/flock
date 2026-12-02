# 038: point density that follows a chart's zoom

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-02 |
| Builds on | [034](034-runs-page-first-load.md) (D239: `/workspace/curves`, D245 and D246: kept samples, D248: envelopes), #215 (panels read their curves when on screen) |
| Replaces | D249's zoom reads, rolled back in 034 |
| Keeps | `points=0` and reads of a focused run at every point out (D249's other half stays rolled back), and D250's refine reads out |

## 1. Goal

A Runs page samples every curve to the page's cap, `points` (32 to 500, from the page's 2,000,000-point budget). Zooming a chart stretched those points: a run that logged every 10 steps up to 15,000, sampled at 128 points, shows about 120 steps per point however far you zoom in. Zoomed to steps 0 to 1,000, it should show every logged point, 10 steps apart.

1. **Density follows the zoom.** A zoomed chart (drag-zoom, or the panel's `xMin`/`xMax`) reads its plotted runs' curves again, only within the range, at the same cap. The narrower the range, the more of its logged points it gets, down to all of them.
2. **No new load class.** No read of every point, no persistent samples per range, and the work stays on the paths #215 and the loop fixes already bound.

**Out of scope:** reading a pinned or focused run at every point, refining panels after load (D250), and moving sampling off the event loop (036's threads were measured slower under concurrency and dropped).

---

## 2. Design decisions

### D264. A range read samples the range at the page's cap, with one point either side

`/workspace/curves` takes `x_min` and `x_max` (either may be left out), on each curve's own x: `_step` for logged metrics, `_runtime` for system metrics. `Snapshot.build` gets `x_range`. For each curve it keeps the points within the range, plus the last point before it and the first after it, so lines reach the chart's edges, and samples those at `points` (or `system_points`) as it samples whole curves, envelope (D248) included. A curve with no point in the range but a line across it gets its two neighbours; a curve that ends before the range or starts after it gets none. A range read has no mappings: the page draws it on its own.

The cap is the page's, not the chart's width in pixels as in D249, and `points=0` stays refused. So a range read costs at most what the page's read of the same panel costs in points, and reads the same series from PostgreSQL. A range read of a chart whose x axis is a step metric, or relative time, is mapped back to `_step` in the browser, over every run plotted. System metrics on wall time aren't mapped back and keep the page's points.

### D265. Range samples are kept in memory only

A range read's samples go into the replica's sampled-curve LRU (`FLOCK_SAMPLED_CACHE_MB`, D245) under names that add the range, so viewers zooming to the same range, or a chart redrawn, share them. They never go to `series_samples`: ranges are as many as there are zooms, and kept rows would grow without bound. Active runs' ranges are sampled each time, as their whole curves are.

### D266. The browser reads a zoom once it holds, per range, and aborts what it supersedes

A panel's zoom (or its set range on its own axis) becomes a request: its plotted runs, its metrics, the range on the curves' x and the page's cap. Requests wait 200 ms; panels zoomed to the same range, cap and runs in that time (synced zooms) share one read, with every panel's metrics. A panel zooming again leaves its read, and a read no panel waits for is aborted, sent or not. The page's teardown aborts them all. The points read replace the page's within the span read, until the zoom is reset; points that stream in later are kept after it, so live runs keep growing.

---

## 3. Plan

1. API: `x_min`/`x_max` on `/workspace/curves`, `x_range` in `Snapshot.build` (D264), memory-only range samples (D265), through the same sampling loop and its per-run yield.
2. Web: `zoom-reads.ts` (requests, the read queue, the overlay), `showZoom` beside `showCurves` in `page-reads.ts`, `Workspace.zoomed`, and `LinePlot` drawing over the page's curves (D266). Relay `x_min`/`x_max` through the UI's curves route.
3. Tests, docs, and a load check on the production copy.

## 4. How it was built

- Built on `fix/api-loop-watchdog` (the loop watchdog, a yield per run in `Snapshot.build`'s sampling and in `Store.histories`' decoding, and the write and pool limits), so range reads give the loop back between runs too.
- `Snapshot._within` picks the range with `searchsorted` on the curve's x (falling back to a mask, without neighbours, if x isn't in order) before `_piece`. Range mode skips `series_samples`, the SQL sampler and the rollup sampler: it reads the series and samples them with NumPy, as the default packed-chunk storage does.
- Reused from D249 (revert 5830811d, and 1f4550fe on the abandoned 036 branch): the range filter's place in `build`, the browser's mapping of a zoom back to steps, and `withZoomed`. Dropped: `points=0`, `readAll` (focused runs), refine reads, `system_points=0`, and the per-chart pixel cap.
- Load check on the production copy (`eval_groups`, packed chunks): see the table below.

The newest 50 runs, the 4 and then 20 next metrics most runs logged (disjoint sets), the page's cap (`points` 152 on lab7-data-curation, 54 on embedding-ml-transfer), and a zoom to the first tenth of the longest run's lines. "Cold": `series_samples` truncated and a fresh server (PostgreSQL's and the OS's caches not dropped). 5 viewers send at once; "spread" zooms each to a different range. `/healthz` was polled every 50 ms from another process. No watchdog stall (≥1 s) in any step.

| project | read | keys | viewers | wall cold / warm (s) | server CPU cold (s) | `/healthz` max cold (s) |
| --- | --- | --- | --- | --- | --- | --- |
| lab7 | page (branch 1) | 4 / 20 | 1 | 0.21 / 0.03, 0.24 / 0.03 | 0.04, 0.07 | 0.001 |
| lab7 | page (branch 1) | 4 / 20 | 5 | 0.28 / 0.04, 0.21 / 0.07 | 0.27, 0.22 | 0.118, 0.017 |
| lab7 | zoom | 4 / 20 | 1 | 0.03 / 0.02, 0.04 / 0.03 | 0.04, 0.05 | 0.001 |
| lab7 | zoom | 4 / 20 | 5 | 0.06 / 0.05, 0.13 / 0.04 | 0.07, 0.14 | 0.004, 0.005 |
| lab7 | zoom, spread | 4 / 20 | 5 | 0.07, 0.13 | 0.08, 0.13 | 0.003, 0.011 |
| embedding | page (branch 1) | 4 / 20 | 1 | 0.69 / 0.03, 0.25 / 0.03 | 0.05, 0.10 | 0.001, 0.009 |
| embedding | page (branch 1) | 4 / 20 | 5 | 0.40 / 0.04, 0.34 / 0.05 | 0.39, 0.33 | 0.106, 0.027 |
| embedding | zoom | 4 / 20 | 1 | 0.03 / 0.03, 0.08 / 0.04 | 0.04, 0.07 | 0.003 |
| embedding | zoom | 4 / 20 | 5 | 0.08 / 0.07, 0.22 / 0.05 | 0.08, 0.22 | 0.004, 0.013 |
| embedding | zoom, spread | 4 / 20 | 5 | 0.07, 0.18 | 0.08, 0.19 | 0.003, 0.012 |

A zoom read costs no more than the page's read of the same panel, and the page reads on branch 2 matched branch 1's. The Runs pages of these projects hold short runs (at most 1,122 and 2,297 lines among the newest 50), so a zoom to a wide range of a project with long runs (castor, 16k lines) costs about a cold page read each time; it wasn't measured.

## 5. Known gaps

- Zooms on wall time in a system panel keep the page's points (no mapping back from `_timestamp` to `_runtime`).
- A zoom read after a page reload is sent again, even when the range was read before; the server's memory answers it.
- Every distinct range costs a read of its runs' series: a viewer zooming repeatedly reads as often as it zooms (after 200 ms each), bounded by aborting superseded reads, not by a per-page limit.
- Range samples of finished runs take room in the same LRU as the page's samples, and can push them out under heavy zooming.
