# 034: the Runs page's first load carries only some curves

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-11-29 |
| Builds on | [018](018-workspace-panels.md) (the workspace snapshot and its panels), [020](020-zero-downtime-deploys.md) (Traefik in front of the stack) |
| Amends | the snapshot's wire format (two header fields), the Runs and group pages' server-side load |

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
3. **Responses are compressed before they leave the server.**

**Out of scope:** loading system metrics only when their section is shown, sparse series metadata (lab7 spends 2.7 MB on empty series slots), and a lower point budget for system metrics. Each would shrink the snapshot further and is left for later.

---

## 2. Design decisions

### D238. The server-rendered page inlines curves for the first 20 runs and every running run

The page's server-side load asks Flock's `/workspace` for the snapshot with `inline=20`. Flock still reads and samples every run on the page as before, so every number it derives from them stays the same: the metrics, the points per series, the x-axis keys. But it writes curves and x-axis mappings only for the runs in the page's first 20 rows and for any run that is running or preempting. The other runs keep their table cells, with empty series slots.

The header gains:

- `pending`: the IDs of the runs whose curves were left out, in page order. Absent when nothing was.
- `metric_runs`: per logged metric, how many of the page's runs have points of it. The page used to count these from the curves it received, to hide a metric with no points and to order a section's panels. With curves missing it can't, so Flock counts them for all of the page's runs.

Twenty fills the first screen of charts, and running runs are the ones being watched. The inline part is as large as before for a page of 20 runs or fewer.

Only the server-side load asks for `inline`. A page fetched in the browser (paging, sorting, filtering, prefetching the next page) still fetches the whole snapshot as binary, so a page read from the cache is complete.

### D239. The other curves come from `/workspace/curves`

`GET /api/v1/projects/{entity}/{project}/workspace/curves?runs=a,b,…&points=N&system=true` returns the curves and mappings of the named runs of the project, in the snapshot's format with no table columns. `points` is the per-series cap the first part was sampled with (its header's `points`), so both halves are drawn at the same resolution. The group pages fetch from it too, since a group's runs are runs of its project.

Once the page is shown, the browser asks for its `pending` runs and adds their curves to the page in place, as live updates do: by run ID and metric key, so a page whose metrics or row order have moved on still gets the right curves. Each metric that received curves gets one version bump, so only its panels repaint. A run that logged live points before its curves arrived (one resumed in the meantime) keeps them: they are appended after the fetched points. When that's done the page has no `pending` runs left, so a cached page shown again fetches nothing. If the fetch fails, the page keeps its partial curves and tries again the next time it's shown.

### D240. Traefik compresses the UI's responses

The `ui` domain in Dokploy goes through a `flock-compress@file` middleware, defined in Traefik's dynamic `middlewares.yml` on `services`. It compresses the HTML, JSON and the binary snapshot before they leave the VM. Event streams (`text/event-stream`, the live updates) are excluded, so their events aren't held back to fill compression blocks. This lives in Dokploy, not in the repo: a Flock deployed elsewhere sets up its own proxy.

---

## 3. Plan

1. Flock: `Snapshot.build` takes `inline` and `points`; `/workspace` and the group's workspace route take `inline`; add `/workspace/curves`.
2. UI: relay `inline` and the curves route; SSR asks for `inline=20`.
3. The decoder reads `pending`, `metric_runs` and `points`. After the page is shown, it fetches the pending curves and merges them.
4. Tests for both halves and the merge.

## 4. How it was actually built

- `Snapshot.build` takes `inline`, `points` and `table`. It still reads and samples every run on the page, then skips writing curves and mappings for the runs it leaves out. So `points`, `metrics`, `axes` and `metric_runs` come out the same with or without `inline`, and a test checks that.
- `/workspace/curves` reuses `Snapshot.build` with a `name $in` filter, `table=False` and the given `points`. A run of another project, or an unknown ID, is skipped.
- The UI relays `inline` through `relaySnapshot`, and the curves through `relayCurves` at `/api/projects/{entity}/{project}/curves`. `loadRunPage` adds `inline=20` to the request it makes during SSR and replays during hydration.
- The decoder keeps `pending` and `points` on the `RunPage`, and uses `metric_runs` for hiding and ordering when present. `fillPendingCurves` (in `#lib/data/pending.ts`) runs beside the live connection in `RunView`, and its merge, `mergeCurves`, is unit tested.
- Checked locally on seeded data, `lr-sweep` (265 runs, a page of 100): the inlined snapshot went from 3.2 MB to 871 KB of base64. The 80 pending runs' curves arrived in one request after hydration, and one of them, plotted alone, drew in every chart.

## 5. Known gaps

- System metrics are still in the snapshot. For scaling-law-pilot the inline part of 20 runs is still mostly system curves.
- A page fetched in the browser is still the whole snapshot, for example the second page of scaling-law-pilot at 19.7 MB. Compression shrinks it, but its curves don't follow in two parts.
