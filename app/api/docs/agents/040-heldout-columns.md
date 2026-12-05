# 040: held-out suites start hidden and never count in a mean rank

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-04 |
| Builds on | [035](035-org-leaderboard.md) (D252 to D256: the leaderboard's columns and mean rank) |
| Amends | the leaderboard's columns (adds `heldout`), the workspace snapshot's columns, the browser's column settings |

## 1. Goal

`flock.eval` is gaining OLMo 3's four held-out benchmarks (2512.13961): BBH, MMLU-Pro, DeepMind Mathematics and LBPP, as the suite `heldout` with the members `heldout:bbh`, `heldout:mmlu_pro`, `heldout:deepmind_math` and `heldout:lbpp`. They are reported beside the other suites and never used to pick a run. Once a run logs them, the project's Evals table and the org leaderboard would show them as top columns and count them in every mean rank, so a held-out score would move the order the team reads.

1. **Held-out suites stay readable but start hidden** in the leaderboard and the tables.
2. **A held-out column never counts in a mean rank**, shown or not.

**Out of scope:** the run's own page, the compare page and its item views, and group Compare, which show held-out suites like any other: someone opening one run or one pair asked for them, and nothing there ranks. Uploads are unchanged: a run's results are stored whole.

---

## 2. Design decisions

### D275. Held-out is decided on the server, by the suite's name and what it holds

`core.leaderboard.heldout` names the held-out suites, `heldout` and anything under `heldout:`, as `flock.eval` names them, and every suite and task their members list. It is the one definition: the leaderboard and the workspace snapshot both call it, and the web reads only the flag they send. The tasks come from each run's own `suite_members`, so a task added to a held-out suite or left out of it needs no change here.

### D276. The leaderboard lists held-out columns but never shows or counts them by default

Held-out suites are never among the top suites the leaderboard shows with no headline. They stay in `suites`, flagged `heldout`, so the headline menu lists them; ticking one adds it for the organization, as any headline column. `columns` and `suites` carry `heldout` on every entry, true for a held-out suite or a held-out task's metric. `mean_over` leaves held-out columns out even when the headline names them, so a board's mean ranks are the same with or without held-out scores pinned. A held-out column is still ranked within itself, with its tint.

### D277. The tables start held-out columns hidden, per browser

The snapshot marks a held-out column with `"heldout": true`: a held-out suite's score, members and hash, and the metrics and task hashes of every task the page's runs list under one. Members are read for the page's runs even when the layout doesn't send them, so the marks are the same in every layout. The browser hides a marked column until the viewer checks it in the Columns menu; the column settings kept per project in the browser gain `shown`, the held-out columns the viewer showed. Hiding one again drops it from `shown`, and Show all shows them too. The Evals preset's mean rank leaves held-out suites out as it leaves hidden ones out, shown or not.

---

## 3. Plan

1. `core/leaderboard.py`: `heldout`; the top suites and `mean_over` leave held-out suites out; `heldout` on each column.
2. `api/dashboard.py`: the snapshot's columns carry `heldout`.
3. Web: `ColumnDef.heldout`, `ColumnPrefs.shown`, `Workspace.hiddenColumns` and the column toggles, the Evals preset's mean rank, `BoardColumn.heldout`.
4. Docs: the Evals preset, the HTTP API's Evals and dashboard pages.

## 4. How it was actually built

- `heldout` walks members with a set of names already opened, as an uploaded config may nest suites in a loop.
- Each run's own members are walked and the results unioned, never members merged across runs, so a suite one run lists under a held-out suite and another doesn't hides nothing of the other's. Held-out suites are also named from member keys (`flock eval log` writes members for an unscored suite too), from the headline and, in the snapshot, from the project's column keys.
- A held-out task named only by the headline (`bbh_x/acc_raw`) is flagged and left out of the mean too.
- The snapshot reads members only when a held-out suite is named in the project's columns, so a project without one does no extra read.
- A training run can't log held-out scores (the Trainer refuses held-out validation tasks), so the in-loop `eval/` keys are not matched.
- Tests: a board with held-out scores answers the same columns, `mean_over` and mean ranks as the same board without them, flags the suite and still ranks it; a headline naming a held-out suite and task shows them and counts neither. A snapshot test checks the marks in every layout, including one that doesn't send the members. Web unit tests cover the column settings: hidden by default, shown and remembered, hidden again, Show all.
