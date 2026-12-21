# 034: the Runs page's first load carries only some curves

| | |
| --- | --- |
| Status | **partly rolled back: D247, D249 and D250 were faulty** (see below). D238 to D242 shipped in #202, D243 in #203, D244 to D246, D248 and D251 in #206 and stay. D249's zoom reads come back in [038](038-zoom-detail.md), at the page's point cap |
| Date | 2026-11-29 |
| Builds on | [018](018-workspace-panels.md) (the workspace snapshot and its panels), [020](020-zero-downtime-deploys.md) (Traefik in front of the stack) |
| Amends | the snapshot's wire format (header fields, a section of system x values), the point budget, the Runs and group pages' server-side load, the order and default state of the System section |

> **Rolled back (2026-12-01): D247, D249 and D250 were faulty.** From 2026-11-29, after #206 shipped, the API on `services` stopped answering `/healthz` for 30 seconds or more, repeatedly. Swarm marked the task unhealthy and restarted it, and Flock was out until the new task was up and its caches had filled again. The decisions here sample curves in `Snapshot.build` on the event loop, and these three added the most of that work: D247 rebuilt every recently active project's Runs pages every 10 minutes and at each startup, D249 read whole series (up to 100,000 points each) for a zoom or a focused run, and D250 had every panel read its runs again at 500 points after every page load. Their code and settings (`FLOCK_WARM_HOURS`, `FLOCK_WARM_INTERVAL`, and `keys`, `x_min`, `x_max`, `points=0` and `system_points` on `/workspace/curves`) are gone. D248's envelopes stay: they cost little to compute. The sections below are kept as written, marked where rolled back. Don't build on them without moving the sampling off the event loop first.
>
> **Partly brought back (2026-12-02): D249's zoom reads, in [038](038-zoom-detail.md) (D264 to D267).** A zoomed chart reads its range again, but at the page's point cap rather than its width in pixels, never every point, with the sampling loop giving the event loop back between runs. `x_min`, `x_max`, `keys` and `system_points` are on `/workspace/curves` again; `points=0` and reads of a focused run at every point stay rolled back.

## 1. Goal

Opening a large project took from a few seconds to two or three minutes, and sometimes failed with "Internal Error 500". Measured on flock.cerulean.works on 2026-11-27, first page of 100 runs:

| | lab7-data-curation | scaling-law-pilot |
| --- | --- | --- |
| Flock builds the snapshot | 1.4 s | 1.0 s |
| Snapshot | 9.8 MB | 19.7 MB |
| HTML of the page (snapshot inlined as base64) | 15.6 MB | 27.1 MB |
| System-metric curves in the snapshot | 3.5 MB | 17.7 MB |

Flock and the UI sat near 0% CPU while the browser was still receiving the page: the time goes on moving bytes out of `services`, and the HTML went out uncompressed (Cloudflare compressed it only after that slow leg). The same document took 2.4 s or 38.8 s depending on how busy the link was. The 500 was the page's own fetch dropping mid-transfer.

1. **The first paint carries only what the viewer sees first.** The table for every run on the page, and the curves of the runs at its top and of those still running.
2. **The other curves follow,** fetched right after the page is shown, and drawn as they arrive.
3. **System metrics come last.** Their curves are 90% of scaling-law-pilot's snapshot and 36% of lab7's: they're read after everything else, and cost less when they are.
4. **Responses are compressed before they leave the server.**

**Out of scope:** sparse series metadata (lab7 spends about 1.7 MB on empty slots of logged metrics), and reading a page fetched in the browser in two parts.

---

## 2. Design decisions

### D238. The server-rendered page inlines curves for the first 20 runs and every running run

The page's server-side load asks Flock's `/workspace` for the snapshot with `inline=20`. Every number Flock derives from the page's runs stays the same: the metrics, the points per series, the x-axis keys. But it writes curves and x-axis mappings only for the runs in the page's first 20 rows and for any run that is running or preempting. The other runs keep their table cells, with empty series slots.

The header gains:

- `pending`: the IDs of the runs whose curves were left out, in page order. Absent when nothing was.
- `metric_runs`: per logged metric, how many of the page's runs have points of it. The page used to count these from the curves it received, to hide a metric with no points and to order a section's panels. With curves missing it can't, so Flock counts them for all of the page's runs.

Twenty fills the first screen of charts, and running runs are the ones being watched. The inline part is as large as before for a page of 20 runs or fewer.

Only the server-side load asks for `inline`. A page fetched in the browser (paging, sorting, filtering, prefetching the next page) still fetches the whole snapshot as binary, so a page read from the cache is complete.

### D239. The other curves come from `/workspace/curves`

`GET /api/v1/projects/{entity}/{project}/workspace/curves?runs=a,b,…&points=N&system=true` returns the curves and mappings of the named runs of the project, in the snapshot's format with no table columns. `points` is the per-series cap the first part was sampled with (its header's `points`), so both halves are drawn at the same resolution. The group pages fetch from it too, since a group's runs are runs of its project.

Once the page is shown, the browser asks for its `pending` runs and adds their curves to the page in place, as live updates do: by run ID and metric key, so a page whose metrics or row order have moved on still gets the right curves. Each metric that received curves gets one version bump, so only its panels repaint. A run that logged live points before its curves arrived (one resumed in the meantime) keeps them: they are appended after the fetched points. When that's done the page has no `pending` runs left, so a cached page shown again fetches nothing. If the fetch fails, the page keeps its partial curves and tries again the next time it's shown.

### D241. No snapshot carries system curves; the page reads them after everything else

Every snapshot the UI asks for, server-rendered or not, has `system_curves=false`: Flock lists the page's system metrics but sends neither their curves nor their mappings, and runs have no series slots for them (the header says `system_curves: false`). The System section and its panels are laid out from the names as before.

- Once the logged curves are all in (the pending ones of D238, if any), the page asks `/workspace/curves` for every run's system metrics (`system=true&history=false`) and merges them like the others. Live system points that came first are kept after them.
- The System section starts folded while its curves are still to be read, and is always the last section, whatever order a viewer saved. A viewer who opens it early sees its panels fill in when the read lands.
- A run's page and evals compare do the same since 038's D269: System starts folded, and its curves are read from each run's history when its panels are shown.
- Logged metrics no longer share their point budget with system metrics, so dropping the system series gives the logged curves the budget they'd have had alone. For scaling-law-pilot that lifts the cap from 172 to 500 points: sharper logged curves, and about 2 MB more of them across a page of 100 runs.

Estimated from the measurements above, a page of 100 runs: lab7's snapshot goes from 9.8 MB to about 5.3 MB, and scaling-law-pilot's from 19.7 MB to about 3.3 MB, before the inlining of D238.

### D242. System curves have their own cap of 150 points, and their runtimes travel as f32 offsets

GPU and CPU monitoring is noisy and read at a glance:

- A system metric's series has at most `SYSTEM_POINTS` = 150 points (less if 2,000,000 points over the page's system series is fewer), in the header's `system_points`.
- Its x values, seconds of `_runtime`, are rarely evenly spaced: they went as f64, two thirds of the system bytes. They now go in a section of their own as f32 offsets from the slot's `x0`, the series' first x. f32 keeps them within 0.1 s over 11 days of runtime. Evenly spaced ones stay as `x0` and `dx`; the `_timestamp` mapping keeps f64 knots, as wall times need them.

Estimated read of the System section for a page of 100 runs: lab7 3.5 MB → about 0.7 MB, scaling-law-pilot 17.7 MB → about 10.3 MB.

### D243. A logged metric's uneven steps travel as u32 offsets

Measured on flock.cerulean.works after D241 and D242 shipped (2026-11-29): the 80 runs lab7's first page reads after hydration came to 14.1 MB, 8.2 MB of it the f64 x values of metrics logged at uneven steps (evals every few hundred steps, metrics that start late). Steps are whole numbers, so:

- A logged metric's uneven x values go in a section of their own, after the f64 x section, as u32 offsets from the series' first step (`x0`). `dx` = 1 marks a slot that uses it; `dx` was always 0 for uneven series, so older snapshots read as before.
- A series whose steps aren't whole, or span 2³² or more, keeps f64 x values.
- Decoded back into f64 for the page, exactly.

That halves the x values: about 4 MB less for lab7's late curves, and proportionally less for the curves inlined in the page.

### D244. A snapshot reads the series of the runs it sends only

D238 left the first part's numbers the same by reading and sampling every run on the page, then writing curves for 20. On a lab7-sized page (100 runs, 83 series of 5,000 steps each, seeded locally) that read about 330 MB of series from PostgreSQL to send 2 MB, taking 0.7 s warm, and much longer when PostgreSQL has to read those pages from disk. The 80 pending runs were then read again by `/workspace/curves`.

What the numbers need from the runs it leaves out is only which series each one has: the budget counts series, and `metric_runs` counts runs with a metric and `_step`. `Store.series_present` answers that from `series_chunks`' row counts (`n > 0`), without reading their data. Every run on the page is counted that way, sent or not, so `points`, `metric_runs` and the rest stay the same with or without `inline`. The first part of that lab7-sized page now takes 0.21 s. Only the counting changes from D238: a metric logged on lines without `_step`, which wandb never writes, would count where it used to not.

### D245. Finished runs' sampled curves are kept in memory

A finished run's series never change (they only grow, D78, and a resumed run logs more lines), yet every page view read them in full again to sample 500 points or fewer. Each API replica now keeps the curves and x-axis mappings it samples for finished runs in a `SampledCache` on the `Store`, up to `FLOCK_SAMPLED_CACHE_MB` (256 MB by default, least recently used out first).

- An entry's key is the run's pk, the stream and its line count, the series, its x axis and its point cap. Pks aren't reused, and a resumed run's line count names new entries, so an entry is never stale and nothing has to clear it.
- A run is read only if one of its series is missing from the cache. Running and preempting runs are read every time, as their curves change.
- Entries hold what the snapshot writes (sampled y as f32, x in its compact form), so one series costs a few KB, and a page of 100 runs like the one above about 30 MB.

On that page, shown again: the first part takes 0.04 s instead of 0.21 s, and the 80 pending runs' curves 0.04 s instead of 0.7 s. The snapshot's bytes are the same as before, checked on seeded projects with and without `inline`. Each replica fills its own cache, and a restart empties it. D246 and D247 cover the views that find it empty.

### D246. Sampled curves are kept in PostgreSQL too, and the point cap moves in steps

The slow load is the cold one: PostgreSQL reading a page's series from disk, because they were never in memory or were pushed out (a page of lab7's size doesn't fit in 128 MB of shared buffers, so even a second view re-reads them). D245 doesn't help a replica that just started or a project nobody opened lately. Measured locally with PostgreSQL restarted and the OS page cache dropped before each first load, on the page of D244, in MB PostgreSQL read from outside its buffers (`pg_stat_statements`):

| | `main` | samples not kept yet | samples kept |
| --- | --- | --- | --- |
| First part (`inline=20`) | 1.17 s, 380 MB | 0.43 s, 104 MB | 0.09 s, 5.4 MB |
| Pending curves (80 runs) | 0.73 s, 294 MB | 1.09 s, 297 MB | 0.13 s, 6.8 MB |

The local disk is much faster than the VM's, so the seconds understate the gain there; the MB read is what a cold load waits for.

- `series_samples` keeps what D245 keeps in memory: one row per finished run, stream, kind (`c` curve, `m` mapping, `p` the run's series), series and point cap, with the run's line count when sampled. A row whose line count isn't the run's is skipped and rewritten. Rows go with their run (`ON DELETE CASCADE`).
- A build looks in memory, then in `series_samples`, then reads the series. What it samples for finished runs it puts in both; the rows are written after the response, one write at a time per replica and in the order they were sampled, so an older page's rows don't land after a newer page's.
- Which series a finished run has (D244) is kept too, as kind `p`. Counting them from `series_chunks` read a table page per series, as a run's chunks are spread across the table by live writes and compaction: 104 MB for the page above.
- The cap a budget gives (`points`, `system_points`) rounds down to a ladder of steps about 19% apart, from 32, unless it reaches `max_points`. Without it a page gaining one run would change the cap, and with it every key. Curves get up to 19% fewer points than before: lab7's page, 243 → 215.

### D247. Each replica keeps recently active projects' Runs pages warm (rolled back: faulty)

**Rolled back on 2026-12-01.** See the note at the top.

Every `FLOCK_WARM_INTERVAL` seconds (600; the first pass at startup), each API replica builds the snapshots a Runs page opened with its defaults reads (the newest 50 runs, D251, with 20 inlined, the pending curves, the system curves) for every project with a run updated in the last `FLOCK_WARM_HOURS` (24). Finished runs' samples come from memory once warm, so a pass costs little; running runs are read each time, which keeps their series in PostgreSQL's memory too. The first pass after a restart reads mostly `series_samples`.

A viewer's own sort, filter or page size isn't warmed, but shares the runs' presence rows, and their samples where the cap matches.

### D248. Sampled curves carry each point's least and greatest value

**Extended on 2026-12-02 to run history.** `GET /runs/{run}/history` and `/history` with `max_points` sampled by `History.curve` and dropped everything between points, so the run page (2,000 points), evals compare and Home's tiles lost spikes. `History.sample` now adds `lo`/`hi` per kept point, from the same `bucket_starts`/`sampled_envelope` as `Snapshot` (and `BlockSeries.envelope` on rollups), only when the curve was sampled. The sampled x/y are unchanged. The web passes them to `Series` as its envelope, Home's sparks draw them, and `remap` (other x axes) now keeps envelopes.

A curve sampled to 215 of 16,000 points showed every 75th step and nothing between: a loss spike or a NaN burst on another step was gone, and zooming in stretched the same points. Each point of a sampled curve now has an envelope: the least and greatest value of the raw points nearer to it than to its neighbors (`np.fmin`/`fmax.reduceat`, so NaN ones are skipped unless all are).

- They travel in two `f32` sections after the mappings, with one `f64` per series slot saying where its envelope starts (`-1` for a curve sent whole), and the header's `env_len`. Last, so older UIs read the rest as before. Kept samples carry them too (a flag in the kind byte).
- The chart draws a sampled line's raw values through each point's envelope, as a vertical stroke in its pixel column: what drawing every raw point does. Smoothed lines don't; the faded original does. The y range fits the envelopes, so a spike is never off the chart.
- A live series halved past 4,096 points keeps the envelope of the points it drops, so spikes in long live runs survive too.

That about triples the y bytes of a sampled curve.

### D249. A zoomed chart reads its range, and a run on its own every point (rolled back: faulty; zoom half replaced by 038)

**Rolled back on 2026-12-01.** See the note at the top. The zoom half came back on 2026-12-02 as [038](038-zoom-detail.md)'s D264, at the page's point cap; reading a run on its own at every point stays rolled back.

`/workspace/curves` takes `keys`, `x_min` and `x_max` (on `_step`, or `_runtime` for system metrics), `points=0` for every point (capped at 100,000 per series, sampled with its envelope past that) and `system_points`. These reads skip D245 and D246: no page reads those caps.

- A drag-zoom that holds for 200 ms reads the panel's metrics for the runs it draws, within the range shown, at its width in device pixels (at most 4,000 points). The UI keeps them by panel and draws them in place of the page's points in that range, until the zoom is reset. A zoom on a step metric or relative time is mapped back to steps through each run's mapping; on wall time for system metrics, it isn't read again.
- The pinned run, or the only one shown, is read at every point, logged and system metrics, and replaces the page's curves. A run read this way halves only past twice what it came with.

Seen on the lab7-sized page of D244: zooming `train/m00` into steps 2,400–2,700 read 14 KB for its 10 plotted runs at 1,142 points; pinning a run read 1.5 MB, all 80 metrics at 5,000 points.

### D250. Panels read their plotted runs again at 500 points once the page is in (rolled back: faulty)

**Rolled back on 2026-12-01.** See the note at the top.

When the page's budget sampled curves coarser than 500 points (D246's 215 on that page), each panel's metrics are read at 500 once the pending and system curves are in: panels on screen first, then every other one, two reads at a time. Only the runs the charts plot are read: the page's runs as filtered, without those hidden (a project opened for the first time plots its 10 newest). Each panel remembers the runs it has refined, so showing another run, or filtering to other ones, reads just those. A finer series replaces the page's; a coarser one, such as a pinned run's full curve, doesn't. The warmer reads these 500-point samples too (D247), so for a warm project they come from memory.

On the lab7-sized page a panel was about 527 KB when it refined all 100 runs (with envelopes), 42 MB for its 80 panels; for the 10 runs plotted by default it's about a tenth of that. A page whose budget already gives 500 points reads nothing more.

### D251. Pages hold 50 runs by default, and the size picked is kept

A page now holds 50 runs unless the URL says another size (25, 50, 100, 250 or 500): half the curves to read and draw for the first paint. The size picked in the pager is kept in a `flock_page_size` cookie for every project in that browser, as the view is (`flock_project_view`), so the server renders the next page at it too. URLs leave the size out when it's the one kept, and keep it otherwise, so a link opens at the size it was shared at. The warmer warms pages of 50 runs.

### D240. Traefik compresses the UI's responses

The `ui` domain in Dokploy goes through a `flock-compress@file` middleware, defined in Traefik's dynamic `middlewares.yml` on `services`. It compresses the HTML, JSON and the binary snapshot before they leave the VM. Event streams (`text/event-stream`, the live updates) are excluded, so their events aren't held back to fill compression blocks. This lives in Dokploy, not in the repo: a Flock deployed elsewhere sets up its own proxy.

---

## 3. Plan

1. Flock: `Snapshot.build` takes `inline` and `points`; `/workspace` and the group's workspace route take `inline`; add `/workspace/curves`.
2. UI: relay `inline` and the curves route; SSR asks for `inline=20`.
3. The decoder reads `pending`, `metric_runs` and `points`. After the page is shown, it fetches the pending curves and merges them.
4. Flock: separate budgets, `system_curves`, `history`, the f32 system x section. UI: fold the System section, keep it last, read its curves after the others.
5. Tests for both halves, the system read and the merge.

## 4. How it was actually built

- `Snapshot.build` takes `inline`, `points` and `table`. It counts every run on the page from its chunks' row counts (D244), and reads and samples only the runs it sends, unless their curves are cached (D245). So `points`, `metrics`, `axes` and `metric_runs` come out the same with or without `inline`, and a test checks that.
- `/workspace/curves` reuses `Snapshot.build` with a `name $in` filter, `table=False` and the given `points`. A run of another project, or an unknown ID, is skipped.
- The UI relays `inline` through `relaySnapshot`, and the curves through `relayCurves` at `/api/projects/{entity}/{project}/curves`. `loadRunPage` adds `inline=20` to the request it makes during SSR and replays during hydration.
- The decoder keeps `pending` and `points` on the `RunPage`, and uses `metric_runs` for hiding and ordering when present. `fillPendingCurves` (in `#lib/data/pending.ts`) runs beside the live connection in `RunView`, and its merge, `mergeCurves`, is unit tested.
- Checked locally on seeded data, `lr-sweep` (265 runs, a page of 100): the inlined snapshot went from 3.2 MB to 871 KB of base64. The 80 pending runs' curves arrived in one request after hydration, and one of them, plotted alone, drew in every chart.
- `Snapshot.build` counts logged and system series apart for their budgets, and takes `history` (off for the system read) and `system_curves`. The curves route takes `history` and an optional `points` (500 by default, as `/workspace`).
- The decoder reads `system_curves` (no system slots when false, `systemPending` on the page) and the f32 section when the header has `sys_x_len`; older snapshots without it decode as before. `fillPendingCurves` reads the pending logged curves, then the system ones. `Workspace` folds `system` when the page has `systemPending`, and its `sections` move it last.

## 5. Known gaps

- A page fetched in the browser carries every run's logged curves at once. Compression shrinks it, but they don't follow in two parts.
- During a rolling deploy, a UI from before D242 reading a newer Flock's system curves would misread their x values. It lasts until the old UI task stops, seconds with start-first updates.
- The System section can't be moved from last.
- A UI from before D243 reading a newer Flock's logged curves would misread uneven steps, for as long as a rolling deploy runs both.
