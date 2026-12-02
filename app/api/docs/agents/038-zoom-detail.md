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

The cap is the page's, not the chart's width in pixels as in D249, and `points=0` stays refused. So a range read costs at most what the page's read of the same panel costs in points, and reads the same series from PostgreSQL. A range read of a chart whose x axis is a step metric or a time is mapped back to the curves' own x in the browser, over every run plotted: `_step` through each run's mapping, or, for system metrics on wall time, `_runtime` through each run's `_timestamp` knots.

### D265. Range samples are kept in memory only

A range read's samples go into the replica's sampled-curve LRU (`FLOCK_SAMPLED_CACHE_MB`, D245) under names that add the range, so viewers zooming to the same range, or a chart redrawn, share them. They never go to `series_samples`: ranges are as many as there are zooms, and kept rows would grow without bound. Active runs' ranges are sampled each time, as their whole curves are.

### D266. The browser reads a zoom once it holds, per range, and aborts what it supersedes

A panel's zoom (or its set range on its own axis) becomes a request: its plotted runs, its metrics, the range on the curves' x and the page's cap. Requests wait 200 ms; panels zoomed to the same range, cap and runs in that time (synced zooms) share one read, with every panel's metrics. A panel zooming again leaves its read, and a read no panel waits for is aborted, sent or not. The page's teardown aborts them all. The points read replace the page's within the span read, until the zoom is reset; points that stream in later are kept after it, so live runs keep growing.

### D267. A zoom reads nothing where it adds little detail

A range read gets at most the page's cap per curve, so its gain over the page's points is about the page's span over the range's. A zoom spanning more than half of what the panel's plotted curves span on the page reads nothing, since it would at most double the density; nor does a panel whose curves the page already has at every point (none sampled), or a range past every curve. The page's points are drawn then. This keeps a wide zoom of long runs, which costs about as much as the panel's own cold read, from being spent on a few percent more points.

### D268. A run's page and evals compare read a zoom from the run's history

A run's page (and evals compare) has no workspace snapshot: it reads each run's curves once, from `GET …/runs/{run}/history?max_points=2000` (1,500 on compare), so until now its zooms read nothing and a run of 23,593 lines stayed at about 12 steps a point however far it was zoomed. `GET …/runs/{run}/history`, and the project's `GET /history` and `POST /history/query` with it, take `x_min` and `x_max` on the requested x (`_step`, or `_runtime` for system metrics, by default). `History.sample` keeps the same points D264's range read keeps (`in_range`, now shared with `Snapshot._within`), then samples them to `max_points` with their envelope (D248), as for a whole curve. A curve with no line in the range is left out; `x_min` past `x_max` answers 422. Rollup histories take the same NumPy path for a range.

In the browser, a page whose curves came from run history says so (`RunPage.historyOf`, each row's entity and project), with its cap in `points` and `systemPoints`. `showZoom` then reads ranges from each run's history, through the UI's history relay, instead of `/workspace/curves`; everything else is D266's: the same requests, wait, sharing, aborting and overlay (`ZoomReads` now takes a reader: `curvesRead` or `historyRead`). D267 holds too, with a curve counting as sampled when it has an envelope, since a history read doesn't say how many lines it stands for. On evals compare, each side reads its own project, so a pair across projects works.

### D269. A run's page and evals compare fold System and read its curves when shown

A run's page read both streams up front, at 2,000 points with envelopes, so a GPU run's page carried every system curve whether or not anyone opened System: 16.7 MB of HTML for `canary/zli7myil` (122 system metrics). A 500-point cap for system curves (5fe27b55) brought it to 6.6 MB; this replaces that cap, which is reverted (`systemPoints` is the page's cap again: 2,000, or 1,500 on compare).

- The server reads only the logged metrics' curves. The system metrics are named by the run itself (`RunDetail.system_keys`, which the run's read already lists from the series' names without their points), so the System section and its panels are laid out as before. Evals compare charts the system metrics both runs have.
- The page says its system curves are still to be read (`RunPage.systemPending`, as D241's projected pages do), so the Workspace starts with System folded. Its slots are empty and its `_timestamp` mappings start empty.
- `showCurves` reads a page's pending system metrics when their panels come on screen, batched per frame as #215 does, but from each run's history (`historyOf`) through the UI's history relay: `stream=system`, the panels' keys, `max_points` at the page's cap, envelopes included. The first read also asks for `_timestamp`, for wall time. `mergeHistory` puts them in the page as `mergeCurves` does: live points that arrived first are kept after the read (`Series.append` keeps only later x, so points both have aren't doubled), and later ones extend the read's lines.
- Live updates resume from `system_line_count`, read with the run after the logged curves; the system read comes later still, so nothing logged in between is missed.
- A panel's set range is read in detail (D264, D268) once its curves are in: panels re-check their range when a read after the page lands (`Workspace.curvesRead`). A drag-zoom comes after the curves anyway.
- Fold state isn't kept: a page opens folded every time. Moving to another run's page with System open reads the new run's curves as its panels show. A page left behind aborts its reads.

Measured on the production copy (`eval_groups`), `cerulean-labs/canary/runs/zli7myil`, dev server: the page's HTML is 2.7 MB in 0.19 s warm (6.6 MB in 0.36 s with the 500-point cap, 16.7 MB before it). Opening System at 1600×1000 read 8 metrics and `_timestamp` (0.66 MB); scrolling read 40 more (5.6 MB). Reading all 122 at once would be 13.9 MB in 0.1 to 0.14 s warm, about 1.4 MB and 25 ms per 12.

---

## 3. Plan

1. API: `x_min`/`x_max` on `/workspace/curves`, `x_range` in `Snapshot.build` (D264), memory-only range samples (D265), through the same sampling loop and its per-run yield.
2. Web: `zoom-reads.ts` (requests, the read queue, the overlay), `showZoom` beside `showCurves` in `page-reads.ts`, `Workspace.zoomed`, and `LinePlot` drawing over the page's curves (D266, D267). Relay `x_min`/`x_max` through the UI's curves route.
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

A zoom read costs no more than the page's read of the same panel, and the page reads on branch 2 matched branch 1's. The Runs pages of these projects hold short runs (at most 1,122 and 2,297 lines among the newest 50), so a zoom to a wide range of a project with long runs (castor, 16k lines) costs about a cold page read each time; measured next.

Long runs: the newest 50 runs of castor (16,239 steps) and scaling-law-pilot (up to 2,861), their 9 logged metrics at the page's cap of 500. "Wide" zooms to steps 5% to 95% of the longest run, "narrow" to 2% of it; "spread" moves each viewer's range by 1%. No watchdog stall in any step.

| project | read | viewers | wall cold / warm (s) | server CPU cold (s) | `/healthz` max cold (s) | points sent |
| --- | --- | --- | --- | --- | --- | --- |
| castor | page | 1 / 5 | 1.95 / 0.03, 0.74 / 0.06 | 0.18, 0.73 | 0.008, 0.107 | 155,961 |
| castor | wide zoom | 1 / 5 / 5 spread | 0.08 / 0.02, 0.31 / 0.04, 0.25 | 0.08, 0.31, 0.24 | 0.005, 0.024, 0.017 | 148,354 |
| castor | narrow zoom | 1 / 5 / 5 spread | 0.06 / 0.02, 0.21 / 0.03, 0.22 | 0.06, 0.22, 0.21 | 0.001, 0.012, 0.020 | 47,760 |
| scaling-law-pilot | page | 1 / 5 | 0.43 / 0.03, 0.38 / 0.05 | 0.07, 0.38 | 0.002, 0.117 | 165,744 |
| scaling-law-pilot | wide zoom | 1 / 5 / 5 spread | 0.05 / 0.03, 0.15 / 0.04, 0.13 | 0.06, 0.17, 0.14 | 0.006, 0.010, 0.015 | 147,753 |
| scaling-law-pilot | narrow zoom | 1 / 5 / 5 spread | 0.03 / 0.02, 0.09 / 0.03, 0.08 | 0.04, 0.08, 0.09 | 0.002, 0.005, 0.004 | 6,642 |

A zoom read never cost more than the cold page read of the same panel, and kept `/healthz` under 25 ms. Its series come from PostgreSQL's cache once the page has read them; the page's own cold read pays for that and for keeping its samples. But a wide zoom of castor sent 95% as many points as the page for 1.1 times the density: D267 skips it in the browser.

Run page (D268), checked on the production copy (`eval_groups`) with run `zli7myil` of `cerulean-labs/canary` (23,593 lines): at `max_points=2000`, its 16 per-step metrics have a point every 12 steps between steps 1,000 and 2,000; with `x_min=1000&x_max=2000` they have every logged step there (1,002 points, 999 to 2,001, no envelope), in 20 ms. Its 6 eval metrics (21 points) get their one point in the range and the one after.

## 5. Known gaps

- On a run's page and evals compare (D268), a range read isn't kept anywhere: each zoom reads the run's series again, as the page's own read does. A curve read from run history, whole or ranged, doesn't say how many lines it stands for, so smoothing treats it as unsampled, as it did before.

- A zoom read after a page reload is sent again, even when the range was read before; the server's memory answers it.
- Every distinct range costs a read of its runs' series: a viewer zooming repeatedly reads as often as it zooms (after 200 ms each), bounded by aborting superseded reads, not by a per-page limit.
- Range samples of finished runs take room in the same LRU as the page's samples, and can push them out under heavy zooming.
