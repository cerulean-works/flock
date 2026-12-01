# 035: an org leaderboard of pinned runs, eval and training alike

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-01 |
| Builds on | [032](032-eval-runs-by-suite.md) (D211 to D213: top suites, scales, one instrument, ranks) |
| Keeps | the project's Evals preset, the compare page, the `run-choices` web route and every existing API route unchanged |

## 1. Goal

The Evals section of the web app needs one place to rank models across projects, and to put a training run's in-loop evals beside the bank's eval runs. Today they can't be lined up: a training run (`job_type` null) logs `eval/<task>/<metric>` at each eval step from `Trainer.evaluate`, with no task or suite hashes and no suite scores, on a capped document subset in the training dtype. An eval run from `flock eval log` holds `<task>/<metric>` and `suites/<suite>` in its summary and its provenance and hashes in its config. The per-project Evals preset (032) ranks only one page of one project's eval runs, in the browser.

1. **One leaderboard per organization,** holding only the runs its members pin, built by the server so one request draws the page.
2. **In-loop evals ranked beside eval runs,** marked with their step, document limit, dtype and whether they can be checked.
3. **Headline columns** the organization chooses, which the mean rank counts.
4. **A training run's eval steps,** for a step picker, and **org-wide run search** for the compare pickers.

**Out of scope:** the web UI (built separately), removing the `run-choices` route, a default "bank" project (the bank's runs are pinned by hand), and any change to how `flock eval log` writes runs.

---

## 2. Design decisions

### D252. One org leaderboard of pinned runs; any member pins

`leaderboard_pins` holds `(org, run, step, added_by, added_at)`, one row per run. `step` null means a training run's last eval step, so the pin follows the run as it trains. Pinning again moves the pin; unpinning twice does nothing. Any member may pin or unpin: the leaderboard is shared, and the pin's author and time say who put a run there. Deleting the run, its project or the org drops the pin, and a run soft-deleted with its project leaves the board at once.

### D253. A pin reads an eval run's summary or a training run's in-loop evals

A run whose config holds `task_hashes` is an eval run, as `flock eval log` writes it, and is read from its summary and config. Otherwise a run with `eval/*` history is a training run, read at its step: `eval/<task>/<metric>` becomes `<task>/<metric>` and `eval/suites/<suite>` becomes `suites/<suite>`, the keys an eval run's summary has, so one scale reading and one ranking serve both. A step is the row's `global_step`, which the Trainer logs beside its evals, falling back to wandb's `_step`; a step logged twice keeps its last values. A run with neither, or with no finite score to read (an empty summary, eval keys that only hold NaN), is refused with 409, as is a step the run didn't evaluate at, or a step given for an eval run. A step that isn't finite is no step.

### D254. `verified` means every score names its documents; old runs are kept, unverified

The Trainer now writes a `validation` config key in `flock eval log`'s shapes: `task_hashes`, `suite_members`, `suite_hashes`, then `limit`, `dtype` and `batch_tokens`, and `since` and `since_row`, the step and the history row (wandb's `_step`) from which they hold. A run keeps one config, so a resume that changes them writes a new boundary, and scores logged before it read as having no provenance rather than borrowing the new one. The row decides, not the step: a run resumed from an earlier checkpoint evaluates its steps again, and a step's old score must not claim the new hashes. A row is `verified` when every one of its scores came from a history row at or after `since_row` and every task and suite behind its values has a hash. Provenance is read only where it has `flock eval log`'s shapes: a config is whatever a script logged, and an odd value leaves the row unverified instead of failing the board. That says the scores trace to exact documents, not that they match the bank's: with a `validation_limit`, the hashes cover only those documents, so they never equal a full evaluation's. A run logged before this, such as the November canary, has no hashes and comes back with `verified: false`, its limit, dtype and batch tokens read from its Trainer config (`validation_limit`, `model_dtype`, `validation_batch_tokens`).

### D255. Headline columns are an org setting and may name a task's metric

`orgs.leaderboard_columns` is the ordered list of columns, shared by the organization; null shows the top suites (D211). An entry is a suite name or, by Harry's call on 2026-12-01, a task's metric as `<task>/<metric>`: the canary logged only `fineweb_en` and `fineweb_zh_hant`, while the `fineweb` suite also needs `fineweb_zh_hans`, so with suite columns alone it ranks nowhere. A task column's scale is its metric's (`flock.eval.results.scale`: `acc_*` reads as accuracy, higher is better; anything else lower is better), and its hash is the task hash. The mean rank counts only the headline columns with a ranked cell.

### D256. The server ranks as the Evals preset does, one row per model, in-loop rows always ranked

`core/leaderboard.py` ports 032's rules and adds none of its own beyond the four below. The instrument is the settings most pinned eval runs share (D212). Columns are the top suites, each suite's scale read from its members (D211). Ranks are competition ranks under the column's hash (D213), and the mean rank is a reading order.

1. **One row per model** (E10): an eval run's model is its model ref (`model_org/project/path`, else `model`) with its digest; a training run is its own model. The newest run on the usual settings stands for the model, else its newest; the others come back nested in `older`, unranked.
2. **In-loop rows are always ranked** (E2, E11), whatever their settings or hashes, and don't vote for a column's hash or the instrument. Their `source`, `step`, `settings` and `verified` are returned on every such row so the page can say "in training · bf16 · 500 docs". This knowingly relaxes "one instrument" for this page, at Harry's decision; no claim cites a leaderboard rank.
3. **Eval runs on other settings** are returned apart, in `other_settings`, and never ranked (D212).
4. **The mean rank counts the shown columns the eval runs are ranked in,** not every column with a ranked cell as in the preset. An in-loop row may score a suite no eval run has (the live check's `fineweb`), and that column alone would leave every eval run without a mean rank. With no eval run pinned, the in-loop rows' columns count.

Every scored suite gets a cell on every row, so a column opens to its members as in the preset. A row's `values` carries every score it holds, for the compare view.

### D257. Run search on the server ranks as the compare pickers do

`GET /orgs/{org}/runs/search` replaces the web's fan-out over the 40 newest projects with one query over every project of the organization. Candidates match each word, or quoted phrase, against the run's name or id with the regexes the web's `flockFilter` builds (a separator allowed between a word's letters), newest first, up to 2,000. They are then ranked by a port of the web's `searchScore` and of bits-ui 2.19.5's `computeCommandScore`, with the id, project and model as keywords. The port's tests take their expected values from the JavaScript itself, run under Node on 26 cases, so the two can't drift silently. With nothing typed, the newest come first. The home project's precedence of `rankChoices` isn't ported: the route has no home project.

---

## 3. Plan

1. The Trainer writes `validation` and logs `eval/suites/<suite>`, scored by `flock.eval.run.score_suites`, which `flock eval` now uses too.
2. Migration 0030: `leaderboard_pins` and `orgs.leaderboard_columns`.
3. `core/leaderboard.py` (reading and ranking), `core/search.py` (the search port), `api/evals.py` (the routes).
4. Docs: the HTTP API's Evals page, the Trainer's validation section.

## 4. How it was actually built

- `leaderboard()` is a pure function over `Scored` entries and the headline list, unit tested on its own: the scale reading, top suites, ties, rows per model, the hidden runs, other and missing hashes, in-loop exemption, unverified rows, task columns and the headline-only mean rank. API tests pin an eval run, a verified training run at a step and an unverified one at its last step, move and drop pins, read the eval steps, set the headline, and check that outsiders get 404.
- The leaderboard reads each pinned run's config and summary in one query, and each training run's `eval/*` series only.
- A live 300-update proxy run with `validation_tasks` set to the whole `fineweb` suite logged the new `validation` config and `eval/suites/fineweb` at every eval step.

## 5. Known gaps

- A training row's suite hashes differ from the bank's whenever it was scored on a document limit, so its cells show `other_hash`. That is expected, and why `verified` doesn't compare hashes.
- The suite scale is read from the scores, as in 032; a training run with suite scores but no member task scores of the right metric reads as unknown scale.
- Rows carry every score they hold. A bank run of 641 tasks makes rows of a few thousand numbers each; a board of hundreds of pinned runs would want the values fetched apart.
- Run search reads up to 2,000 candidates per query before ranking, newest first: an org with more matching runs than that ranks its newest 2,000.
