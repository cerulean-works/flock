# Point sampling in charts

A run can log hundreds of thousands of steps per metric, and a Runs page charts dozens of metrics for dozens of runs. Flock doesn't send every point. This page explains how many points a chart gets, which ones, and how you get more: by zooming, by focusing on one run, or by waiting a moment after the page appears.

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

- **Smoothing:** a smoothed line has no envelope. With **Show original** on, the faded original line keeps it.
- **Curves sent whole:** their points stand for themselves and have no envelope.
- **Live runs:** points that stream in are drawn as logged. A live line longer than 4,096 points is thinned to every other point, and each kept point takes in the envelope of the one dropped after it.

The envelope format is in the [snapshot reference](api/dashboard#envelopes).

## More detail after the page appears

The page appears with the curves of its first 20 runs and its running ones. Then the rest come, in this order:

1. The other runs' curves, sampled like the first ones.
2. Every run's system metrics, which no snapshot carries. The **System** section stays folded until they arrive.
3. If the page's budget sampled the curves below 500 points, each panel reads its metrics again at 500 points. Panels on screen go first, then the others, two at a time.

Step 3 reads only the runs the charts plot: the page's runs as filtered, without those you hid. A project you open for the first time plots its 10 newest runs. Showing another run, or filtering to others, reads just those. A finer curve replaces the page's one in place. A coarser one never does.

## Zooming in

When you drag to zoom a chart and stop for 200 milliseconds, it reads its metrics again for the runs it plots, but only the points within the range you zoomed to. It reads about as many points as the chart is wide in screen pixels, at most 4,000 per curve. Those points replace the page's ones within the range, until you reset the zoom.

A zoom on a step metric or on relative time is mapped back to each run's steps first. A zoom on wall time in a system metric's chart keeps the page's points.

## Focusing on one run

When you pin a run (click its line, or its name in a full-screen chart), or hide every run but one, the Runs page reads that run's logged and system metrics at every point. A curve longer than 100,000 points is sampled to 100,000, with envelopes.

A run's own page reads each metric at up to 2,000 points, through the [history API](api/queries#curves).

## Kept samples

Sampling a finished run's curve means reading all of its points, which is slow when PostgreSQL has to read them from disk. So Flock keeps what it samples for finished runs: in each API replica's memory, and in PostgreSQL, where every replica and every restart finds it. A page then reads a few kilobytes per curve instead of the whole series. A run that resumes and logs more lines gets new samples.

Each API replica also keeps the default Runs page of recently active projects ready: the newest 50 runs, their system metrics and their 500-point curves. These settings control the memory and the warming:

| Setting | Default | Meaning |
|---|---|---|
| `FLOCK_SAMPLED_CACHE_MB` | `256` | Memory each API replica keeps sampled curves in. `0` turns it off. |
| `FLOCK_WARM_HOURS` | `24` | Projects with a run updated within this many hours are kept warm. |
| `FLOCK_WARM_INTERVAL` | `600` | Seconds between warming passes. The first runs at startup. `0` turns warming off. |

See [Settings](configuration) for every setting. Zoomed reads and reads of every point aren't kept: they come from the series each time.
