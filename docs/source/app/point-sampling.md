# Point sampling in charts

A run can log hundreds of thousands of steps per metric, and a Runs page charts dozens of metrics for dozens of runs. Flock doesn't send every point. This page explains how many points a chart gets, which ones, and how zooming in gets more.

## Points per curve

A Runs page reads one snapshot of its runs. The snapshot aims at 2,000,000 points in total for the logged metrics, shared by every curve and x-axis mapping of the page's runs that has data. Each curve gets an equal share, up to a cap:

| | Cap per curve | Fewest per curve |
|---|---|---|
| Logged metrics | 500 | 32 |
| System metrics | 150 | 32 |

When the share is below the cap, Flock rounds it down to a fixed ladder of steps about 19% apart: 32, 38, 45, 54, 64, 76, 91, 108, 128, 152, 181, 215, 256, 304, 362, 431. The steps keep the cap the same when a page gains or loses a few runs, so the samples Flock keeps for a page stay usable (see [Kept samples](#kept-samples)).

For example, a page of 50 runs that log 80 metrics each holds 4,000 curves and 100 mappings (each run's `_runtime` and `_timestamp`), so each gets 2,000,000 / 4,100 ≈ 487 points, rounded down to 431. A page of 100 such runs gets 215. A curve with fewer points than the cap is sent whole.

A page holds 50 runs unless you pick another size in the pager (25, 50, 100, 250 or 500). The size you pick is kept for every project in your browser. A link with `size` in it opens at that size instead.

## Which points

A sampled curve keeps evenly spaced points, by position among the points the run logged, always including the first and the last. With `N` points logged and `n` kept, point `i` is raw point:

```text
k_i = (i·(N−1) + (n−1)//2) // (n−1)    for i = 0 … n−1
```

The formula uses integer division only, so a client computes the same indices as Flock. The [snapshot reference](api/dashboard#curves) shows how the x values are sent.

Steps between two kept points aren't drawn as points. A spike on one of them would be lost, so each kept point also carries an envelope.

## Envelopes

Each point of a sampled curve stands for the raw points nearer to it than to its neighbors. Its envelope is the lowest and highest value among them. NaN values are skipped, unless they all are.

The chart draws a sampled line through each point's envelope, as a vertical stroke in its pixel column. That is how the line looks when every raw point is drawn, so a loss spike or a dip on a single step stays visible at any zoom. The y axis fits the envelopes too, so a spike is never cut off.

- **Other x axes:** a line plotted against `_runtime` or a step metric keeps each point's envelope.
- **Smoothing:** a smoothed line has no envelope. With **Show original** on, the faded original line keeps it.
- **Curves sent whole:** their points stand for themselves and have no envelope.
- **Live runs:** points that stream in are drawn as logged. A live line longer than 4,096 points is thinned to every other point, and each kept point takes in the envelope of the one dropped after it.

The envelope format is in the [snapshot reference](api/dashboard#envelopes).

The run page, the evals comparison and Home tiles read the same binary curves from the [single-run snapshot](api/dashboard#curves-of-one-run). Their `max_points` applies to each metric in the requested stream.

## After the page appears

The page appears with the curves of its first 20 runs and its running ones. Then the rest come, in this order:

1. The other runs' curves, sampled like the first ones.
2. Every run's system metrics, which no snapshot carries. The **System** section stays folded until they arrive.

On a single run’s **Charts** tab, panels load in your saved order as they approach the visible area. An ended run downloads its logged curves together. A running or preempting run first reads the logged metrics near the visible area, including any metric used for the x axis. Once the first chart is drawn, it fetches logged metrics up to two screens ahead in open sections, so their data can arrive before you scroll to them. Both read up to 2,000 points per metric and load system metrics when their panels approach the visible area.

## Zooming in

When you drag to zoom a chart, or set its x range in the panel's settings, and the range holds for 200 milliseconds, the chart reads its metrics again for the runs it plots: only the points within the range, and one each side of it so lines run to the edges. Each curve gets as many points as the page's cap, so the narrower the range, the denser the line. For example, a page sampled at 128 points of runs that logged every 10 steps up to 15,000 shows about 120 steps per point. Zoomed to steps 0 to 1,000, the chart reads up to 128 of that range's 100 logged points, so it shows every logged point, 10 steps apart. The points read replace the page's ones within the range, with their own envelopes, until you reset the zoom. Points that stream in from a live run still extend the line.

Charts zoomed to the same range at the same time share one read. Zooming again before a read finishes cancels it. A zoom to more than half of what the chart's curves span reads nothing, as it would get barely more points than the page has; nor does a chart whose curves the page already has at every point.

A zoom on a step metric or on time is mapped back to each run's own steps first, or to its process runtime for system metrics.

On TimescaleDB, Flock uses each historical block's x-axis minimum and maximum to locate the zoom. It reads the matching metric blocks, the nearest populated block on each side and the live tail. On the first zoom, Flock checks that the axis has a finite value on every line and stays in order. For history steps and system runtime, it records its progress after at least 1,024 new lines pass the check. Later zooms start checking from there. Rewinding a run clears its history step check. If the axis has gaps or goes backwards, Flock reads the full series to preserve the plotted points.

## Kept samples

Sampling a finished run's curve means reading all of its points, which is slow when PostgreSQL has to read them from disk. So Flock keeps what it samples for finished runs: in each API replica's memory, and in PostgreSQL, where every replica and every restart finds it. A page then reads a few kilobytes per curve instead of the whole series. A run that resumes and logs more lines gets new samples. A zoomed range's samples are kept in memory only.

`FLOCK_SAMPLED_CACHE_MB` (default `256`) sets the memory each API replica keeps sampled curves in. `0` turns it off. See [Settings](configuration) for every setting.
