# Evals

An organization keeps one leaderboard of the runs its members pin, eval runs and training runs alike, ranked by suite, and any number of [named boards](#boards) that runs join by naming them in their config. These endpoints build them, pin runs to them, set their columns, list a training run's eval steps and search the organization's runs. They are for the organization's members only: anyone else gets the same 404 as for an unknown organization.

## The leaderboard[[leaderboard]]

`GET /orgs/{org}/leaderboard` answers the whole page in one request: every pinned run, and every run whose config names one of the organization's boards in `leaderboards`. With `?board=<name>` it answers that [named board](#boards) instead. Flock reads each run as it was logged:

- **An eval run** that [`flock eval log`](../../evals/run-evaluation) logged: its summary's `<task>/<metric>` and `suites/<suite>`, and its config's hashes and settings.
- **A training run** with in-loop evals: its `eval/<task>/<metric>` and `eval/suites/<suite>` history at the pinned step, or its last eval step, read as `<task>/<metric>` and `suites/<suite>`. The [Trainer](../../training/trainer#validate-during-training) logs these.

[Choose a suite](../../evals/run-evaluation#choose-a-suite) compares the two routes and what each logs.

Ranks follow the project page's [Evals preset](../explore-runs#evals-preset): competition ranks per column, and a mean rank over the shown columns as a reading order.

| Field | Contents |
|---|---|
| `board` | The named board answered, as `{"name", "suite", "key"}`; `null` for the organization's own. |
| `boards` | The organization's named boards, by name. |
| `columns` | The headline columns in order, or the top suites when none are set, held-out suites left out. C-Eval (`ceval`) is left out too, and so is a part of a tier, such as `report:zh:mathematics`: the headline can still name them. On a named board, its suite's columns, the key column first when it has a score. Each has `key`, `scale` (`accuracy`, `bpb`, `bits_per_byte`, ...; `null` when unknown), `hash` (the hash its ranks are under), `children` (the member suites it opens to) and `heldout` (whether it is a held-out suite or a held-out task's metric). |
| `suites` | Every scored suite by name, with `scale`, `hash`, `children` and `heldout`, so a column can open. |
| `metrics` | Every task's metric a row holds, as `<task>/<metric>`, by name: what a column can be beside the suites. |
| `headline` | The headline columns as set, or `null`; always `null` on a named board, whose columns are its suite's. |
| `mean_over` | The columns the mean rank counts: the shown columns that eval runs are ranked in, or with no eval run pinned, those the training runs are ranked in. A held-out column never counts, and neither does C-Eval, which is shown for reference only. |
| `settings` | The instrument the eval rows are ranked under: `dtype`, `attention`, `sdpa_backend` and `batch_tokens`. |
| `ordered_by` | The column the rows are in the order of, or `null` for mean rank: the organization's board, and a named board whose key column is a suite with no score of its own, such as `report`. |
| `rows` | One row per model, best mean rank first; on a named board ordered by its key column, best there first. |
| `other_settings` | Eval rows scored with another instrument. They're never ranked. |

A row is one model at its newest run on the usual settings. Its other pinned runs are in `older`, unranked. An eval run's model is the model it scored, with its digest. A training run is its own model.

| Row field | Contents |
|---|---|
| `model`, `name`, `project`, `run`, `created_at` | The model and the run that stands for it. |
| `source` | `eval`, or `training` for in-loop evals. |
| `state` | The run's state: `running` or `preempting` while a training run is still training, else `finished`, `failed` or `crashed`. |
| `step` | A training row's eval step; `null` for an eval run. |
| `verified` | Whether every task and suite behind its values has a hash. A training run logged before the Trainer wrote its `validation` config has none, and neither have scores logged before the history row its `validation` holds from. |
| `settings` | An eval run's `dtype`, `attention`, `sdpa_backend`, `batch_tokens`, `device`, `add_bos`, `max_length` and `model`. A training run's `limit` (documents per task), `dtype` and `batch_tokens`. |
| `differs` | The instrument settings an eval run doesn't share with the leaderboard's. |
| `values` | Every score it holds, by `<task>/<metric>` and `suites/<suite>`. These are most of the answer's size: `?values=false` leaves them out. |
| `cells` | Per column and per scored suite: `value`, `rank` (1 is best, `null` when not ranked), `heat` (0 worst to 1 best) and `other_hash` (the hash it was scored under, when it isn't the column's). |
| `mean_rank` | The mean of its ranks over `mean_over`, or `null` without a rank in each. |
| `pinned_by`, `pinned_at` | Who pinned it, as a user brief, and when. |
| `declared`, `added` | The boards its config names, and whether a member added it to this board by hand. A row that is only declared has no one to unpin it. |
| `older` | The model's other pinned runs, with the same fields and no ranks. |

A training row is always ranked, even though it was scored on fewer documents and in the training dtype. Its `source`, `step`, `settings` and `verified` say so. An eval row is ranked only under its column's hash and on the usual settings.

```json
{
  "columns": [{"key": "base_easy:qa_rc", "scale": "accuracy", "hash": "1f3c…", "children": ["arc:rc"], "heldout": false}],
  "settings": {"dtype": "bfloat16", "attention": "sdpa", "sdpa_backend": "flash", "batch_tokens": 16384},
  "rows": [
    {"model": "run:acme/llm-pretrain/zli7myil", "source": "training", "state": "finished", "step": 11785, "verified": false,
     "settings": {"limit": 500, "dtype": "bfloat16", "batch_tokens": 16384},
     "cells": {"base_easy:qa_rc": {"value": 0.512, "rank": 2, "heat": 0.4, "other_hash": null}},
     "mean_rank": 2.0, "older": [], "...": "..."}
  ],
  "other_settings": []
}
```

## Pins[[pins]]

| Endpoint | Does |
|---|---|
| `GET /orgs/{org}/leaderboard/runs` | The pinned runs without their scores, oldest pin first: `{"runs": [{"project", "run", "step"}]}`. |
| `PUT /orgs/{org}/leaderboard/runs/{project}/{run}` | Pins a run of the organization, and answers `{"project", "run", "source", "step"}`. The optional body `{"step"}` pins a training run at that eval step; without it, its last. Pinning again moves the pin. |
| `DELETE /orgs/{org}/leaderboard/runs/{project}/{run}` | Unpins it (204). Unpinning again does nothing. |

Any member may pin or unpin any run. A pin records who added it and when. A run with no eval scores answers 409, and so does a step the training run didn't evaluate at, or a step given for an eval run.

The same three endpoints take `?board=<name>` to list, add to or take a run off a named board. An unknown board answers 404.

## Named boards[[boards]]

A named board shows the runs that enter it on the columns of one suite, ordered by one key column. Use one for a comparison that the organization's own board would bury: `canary` on `report` ordered by `report:en`, or a sweep on `decide` ordered by `tw_text`.

| Endpoint | Does |
|---|---|
| `PUT /orgs/{org}/leaderboard/boards/{name}` | Makes the board, or changes it, from `{"suite", "key"}`. `name` is lowercase letters, digits, `.`, `_` and `-`, 64 at most. `key` is a suite's name or a task's metric as `<task>/<metric>`. |
| `DELETE /orgs/{org}/leaderboard/boards/{name}` | Deletes it with the list of runs added to it (204), or 404 for an unknown board. |

A run enters a board in two ways.

- **It names the board in its config**, as a list under `leaderboards`. This is how a training run joins when it starts, with no one pinning it:

  ```python
  wandb.init(project="canary", config={"leaderboards": ["canary", "tw-text"], ...})
  ```

  A training run that names a board shows at its last eval step, until the board ranks an eval run of a checkpoint the run saved to the registry at that step or a later one: the eval run then stands for it. A training run a member added by hand always keeps its row. A name with no board does nothing until someone makes that board, on the organization's board too.
- **A member adds it**, with the pin endpoints and `?board=`. Reference models and eval runs from [`flock eval log`](../../evals/run-evaluation) join this way.

The board's columns are its suite when a run scored it, and else the member suites its runs list for it: `decide` and `report` have no score of their own, so a board on `report` shows `report:en`, `report:zh` and the suites beside them. The key column comes first, and a run that never scored it comes last. A key column that names a suite with no score of its own, such as `report` itself, orders nothing: it isn't shown, and the rows come in mean-rank order, as on the organization's board. The mean rank stays a reading order, as on the organization's board.

## Headline columns[[headline]]

`GET /orgs/{org}/leaderboard/suites` answers `{"suites"}`, the headline columns in order, or `null`. `PUT` with `{"suites": [...]}` sets them for the whole organization. Each entry is a suite name, such as `base_easy:qa_rc`, or a task's metric as `<task>/<metric>`, such as `fineweb_en/bits_per_byte`. The mean rank counts only these columns, never a held-out one. `null` or an empty list shows the top suites again. A repeated or malformed entry answers 422.

## Eval steps[[eval-steps]]

`GET /projects/{entity}/{project}/runs/{run}/eval-steps` answers `{"steps"}`: the steps at which a training run logged `eval/*` metrics, by its `global_step`. With `?step=`, it adds `step` and `values`, that step's scores read as the leaderboard reads them. A step the run didn't evaluate at answers 404.

## Run search[[run-search]]

`GET /orgs/{org}/runs/search?q=&limit=` searches every project of the organization. It ranks runs as the compare pickers do: words in any order, `-`, `_`, `.` and spaces ignored inside a word, a quoted phrase kept whole, and a typo or two forgiven. Each word must match the run's name or id. The ranking also reads its project and model. With no `q`, the newest come first. `limit` is 1 to 200, 30 by default.

Each run has `entity`, `project`, `id`, `display_name`, `created_at`, `state`, `job_type`, `model` and `score`.
