# 036: a stopped training run on the leaderboard, and items when only one side has them

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-02 |
| Builds on | [035](035-org-leaderboard.md) (D252 to D256: pinned training runs, their in-loop rows) |
| Amends | a leaderboard row's fields (adds `state`), a training row's label, the compare page's Items view |

## 1. Goal

A finished training run pinned on the leaderboard read `@236k · in training`, which says the run is still training. The words were meant as "scored during training". And comparing that run with an eval run showed scores and charts but never the eval run's items: the compare page loads items only when both runs are eval runs.

A training run logs scores only, with no per-item answers, so there is nothing to diff. Until a checkpoint gets an eval run of its own beside it, the eval side of such a pair should still show its items.

1. **A training row says whether its run is still training.**
2. **Compare offers the eval side's items** when the other side has none.

**Out of scope:** saving per-item answers from training, adding a training row's tasks as columns, starting evals from the app, and any change to how two eval runs or two training runs compare.

---

## 2. Design decisions

### D258. A training row's label follows its run's state

A leaderboard row now carries its run's `state`. While a training run is live (`running` or `preempting`, the web's `LIVE_STATES`), its row reads `@48k · in training`. Once it has stopped, finished, failed or crashed, it reads `@48k · in-loop`. The hint is unchanged: "Scored during training at step N" with the document limit, dtype and whether it is verified. Only the words change, not what the row means (E19). An eval row carries `state` too, though the page does not show it.

### D259. One eval side shows its own items, the other side blank

When exactly one run of a pair is an eval run (`job_type` `eval`) with a results file that holds item text (schema 11 or later) and at least one accuracy task, the compare page offers an Items tab. The tab lists that run's items with the single-run items view from its own page, using the same tasks, counts and Wrong, Right and All keeps. A plain line above the list names the other run: "`<name>` is a training run: it logged scores during training, no per-item answers", or "is not an eval run" when it logged no in-loop evals. The pair still opens on Scores, else Charts: Items is offered, not opened by default. Two eval runs still open on their diff, and two runs that are neither still have no Items tab.

The results file is read with the pair's scores, before the page renders, as a run's own page reads it: the page must know whether to offer the tab. The task list and its counts are computed once in `#lib/evals.ts` (`itemTasks`), shared with the run page's Results tab.

---

## 3. Plan

1. `core/leaderboard.py`: `Scored.state`, set from the run and returned on every row.
2. `#lib/leaderboard.ts`: `BoardEntry.state`; `trainingLabel` reads it.
3. `#lib/evals.ts`: `ITEMS_SCHEMA`, `RUN_KEEPS` and `itemTasks`, moved out of `RunResults.svelte`.
4. The compare page's load reads the lone eval run's results file, and the page shows its items.
5. Docs: the HTTP API's Evals page lists `state`.

## 4. How it was actually built

- From the leaderboard, a row's name opens the run's own page, and its menu's "Compare with…" and "Compare with leader" open Compare on the pair, as two ticked rows do. These links are unchanged. A training row compared with an eval run now opens on Scores with an Items tab beside it.
- Tests: an API test pins a finished and a live training run and reads each one's `state`. Unit tests cover the label for every state. Browser tests on the compare page check that a one-sided pair offers Items without opening on it, that Items shows the eval run's counts, asks only for that run and shows the line, and that a pair with no items has no Items tab.
