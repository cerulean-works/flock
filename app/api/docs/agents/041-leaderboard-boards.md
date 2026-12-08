# 041: named leaderboards a run joins by its config

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-07 |
| Builds on | [035](035-org-leaderboard.md) (D252 to D256: pins, columns, ranks), [040](040-heldout-columns.md) (D275, D276: held-out columns) |
| Amends | the leaderboard's answer (adds `board`, `boards`, and `declared` and `added` on each row), its default columns and mean rank (C-Eval and tier parts), the pin routes (take `?board=`) |

## 1. Goal

Every pinned run sits on one board, ranked by a mean over unlike columns. Two things are missing. A training run can't say when it starts which comparison it belongs to: someone has to pin it afterwards. And a comparison that reads on one metric, a Canary checkpoint on `report:en` or a synthetic-text sweep on `tw_text`, has no board of its own: its rows are mixed with every other pinned run and ordered by a mean rank that isn't the question.

`flock.eval` now scores three tiers, `decide`, `report` and `heldout`. A board should be able to show one tier's columns and order by the metric its experiment named.

1. **Named boards per organization,** each with a suite (its columns) and a key column (its order).
2. **A run enters a board by naming it in its config,** with no pin, or when a member adds it.
3. **The organization's own board stays,** and also shows every run that names a board.
4. **C-Eval and a tier's parts stay off the default columns,** and C-Eval out of every mean rank.

**Out of scope:** the launcher that writes the config field and the experiment tab (built separately), the project's Evals preset and the compare page, which are unchanged, and any change to how `flock eval log` or the Trainer write a run.

---

## 2. Design decisions

### D278. A board is an organization's row: a name, a suite and a key column

`leaderboard_boards` holds `(org, name, suite, key_column, created_by, created_at)`, the name unique in the organization. Any member makes, changes or deletes one, as any member pins. The name is what a run's config writes, so it is a slug (lowercase letters, digits, `.`, `_`, `-`, 64 at most) and is never renamed: a change keeps the name and sets the suite and key column. Boards are data, not code, so an experiment gets several without a release: one on `report` ordered by `report:en`, one on `report` ordered by `report:zh`, one on `decide` ordered by `tw_text`.

Two fixed boards, one per tier, were considered and dropped: they give no board on a metric an experiment names. Boards defined only by what run configs say were dropped too: two runs could name one board with different metrics, and a reference model, which has no config of ours, could never join.

### D279. A run joins by its config's `leaderboards`, or by hand

A run whose config holds `leaderboards`, a list of names, is on each board it names. It is read from `run_values` (`config.leaderboards`), across the organization's projects, so no route or pin is needed and a run joins as soon as it has an eval score. Only a list's strings count: a config is whatever a script logged. Such a training run is read at its last eval step.

A member adds any other run with the pin routes and `?board=`: `leaderboard_board_runs` holds `(board, run, step, added_by, added_at)` as `leaderboard_pins` holds the organization's. This is how reference models and `flock eval log` runs join, and how a training run that names the board is held at an earlier step. A row says which boards it names (`declared`) and whether someone added it (`added`); taking off a run that names the board only drops its step, and the run stays. A run that names the board and was held at a step it no longer has (a rewind) reads at its last.

The organization's own board holds its pins and every run that names one of its boards, by Harry's call on 2026-12-07: nothing declared can be missed there. A name with no board joins nothing, so a typo or a deleted board doesn't leave rows no one can remove. A sweep that names a board therefore adds its rows to the organization's board too.

### D280. A board shows its suite's columns, ordered by its key column

The columns are the board's suite when a run scored it, and else the member suites its runs list for it, since `decide` and `report` have no score of their own. They are read from the runs' own `suite_members`, as held-out suites are (D275), so the app holds no copy of a tier's definition. The key column comes first and may be a task's metric (D255). The organization's headline doesn't apply to a named board.

Rows come best in the key column first, by the column's rank, and a run unranked there last. Ranks, the instrument, one row per model and the mean rank are 035's, unchanged: the mean rank stays a reading order over the board's columns and no claim cites a rank.

### D281. C-Eval and a tier's parts are never default columns; C-Eval never counts

C-Eval is reported for reference and never compared. On every board `ceval`, with the suites and tasks its members list, is left out of the default columns and of `mean_over`, as held-out suites are (D276), without the `heldout` flag: the project tables and the single-run and pair views show it as before. The headline can still name it.

A suite named under a tier, `decide:...` or `report:...`, is a default column only on a board of that tier, and holds nothing as far as the default columns go: `mmlu` under `report:en:knowledge` stays a top column. The Trainer scores every registered suite whose tasks it validated, so a proxy that validates one tc-edu task logs `report:zh:mathematics`, which repeats that task's score: on the organization's board it would be one more top column per such suite. They stay in `suites`, so the headline can name one, and they count in a mean rank when shown.

---

### D282. The Evals page opens on every board at a glance: one short heat table per domain

A dozen scores in one long table are hard to read, and each ranking needs one metric to lead (team meeting, 2026-12-06). So the organization's Evals page opens on its boards stacked, then every run, and a board is not one long table but six short ones, three abreast: the suite's overall score, the team's four domains (commonsense, reading, knowledge, math and code) and the fit to plain text in bits per byte. Each has the models down the side and one column per language, so a domain reads across English and Chinese at a glance, with the heat kept. The domains and their order are fixed in the page, and a column the suite doesn't score yet (Chinese commonsense, code, PALOMA as one number) stays as dashes: the gap is the point. The languages come from the suite's own `<suite>:<language>:<domain>` names. A suite with no such parts, such as `decide`, is one table of its columns.

A header sorts every table of its board together, so a row is the same model across domains. A column opens to the suites under it; its table then takes the row, scrolls in its own frame with the models held, and the opened column stays beside them while its parts pass under. The long table of every column is one click away (All columns, or a board's name).

## 3. Plan

1. Migration 0034: `leaderboard_boards` and `leaderboard_board_runs`.
2. `core/leaderboard.py`: `Board`; `leaderboard()` takes one; the declared runs; the boards' reads and writes.
3. `api/evals.py`: `?board=` on the leaderboard and pin routes; `PUT` and `DELETE /orgs/{org}/leaderboard/boards/{name}`.
4. Web: a board menu on the Evals page, a form to make or edit one, and row menus that say why a row can't be removed.
5. Docs: the HTTP API's Evals page.

## 4. How it was actually built

- `leaderboard()` stays a pure function: it takes the entries, the headline and an optional `Board`. `with_members` is the walk `heldout` already did, shared with the reference suites.
- The pin routes take `?board=` rather than a second set of routes, so one validation (a run with eval scores, a step it evaluated at) serves both.
- The leaderboard's answer carries `boards`, so the page draws its menu from the one request.
- The glance (D282) is one component, `BoardGrid.svelte`, drawn from the same answer as the long table; the organization's page reads each named board once more for it.
- On the page a named board opens sorted by its key column; the Columns menu shows only on the organization's board, since a named board's columns are its suite's.
- Tests: the pure function on a tier with an unscored suite, a part and C-Eval (default columns, mean rank, a board on the tier, a board on a scored suite with a task's metric as key, a key nobody scored); an API test makes a board, reads the runs that name it, adds and moves runs by hand, reads the organization's board, and deletes the board.

## 5. Known gaps

- The glance's bits-per-byte table has no English number: PALOMA is scored per source, not as one suite score. English math (GSM8K's `pass_at_1`) has no scale, so it shows unranked and without heat. Both wait on the eval suite.
- A column opens to suites only, not to single tasks: the leaderboard's answer carries no task scores.
- The organization's page makes one more request per named board.
- An opened column's fade is the one gradient in the app, against `design.md`'s rule.

- The declared names are read on every request, one index range per project of the organization, and each row's run and in-loop history are read one by one, as for pins. A board of hundreds of declaring runs would want those reads batched and its rows paged.
- A new board and a changed one are one `PUT`, so the form, not the route, refuses a name already taken.
- A training run that names a board shows nothing until its first eval step, and nothing says so on the page.
- The form offers the suites the current board's runs scored, plus the two tiers; another suite is typed by hand.
- The app's guide has no page for the organization's leaderboard yet, so the boards are documented only in the HTTP API.
