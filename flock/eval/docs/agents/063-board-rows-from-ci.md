# 063: an eval from CI that lands on a leaderboard

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-08 |
| Builds on | [036](036-eval-log.md) (`flock eval log`), [058](058-tier-suites.md) (`decide` and `report`), [062](062-shards.md) (the eval as shards in one Nest call), the app's named boards (`app/api/docs/agents/041-leaderboard-boards.md`) |
| Keeps | every task, request, hash and score; the results file's schema; a logged run's config and summary when no board is named |
| Result | `flock eval log --leaderboard`, `--name` and `--notes`; the Nest workflow takes a GPU count, the BOS flag and a tracker project, and logs its finished run there with its predictions |

The decision numbers are provisional: `063.D1` to `063.D4` take the next free global numbers after every stage merged before it.

## 1. Goal

The organization's `report` board is empty. A run joins a named board by naming it in its config's `leaderboards`, and nothing that logs an eval could write that key: a scored model reached a board only when a member added it by hand. The Nest workflow could score a suite in one call, but it wrote to a CI folder and a progress project, took no BOS flag and ended at 90 minutes, while `report` on a 7B model takes about two hours on its longest task alone. This stage lets a logged eval name its boards, and lets one dispatch of the workflow score a released model on `report` and put the row, with its predictions, where the board reads it.

**Out of scope:** scoring checkpoints stored in Flock from the workflow, and anything that starts the workflow by itself: both are the next stages.

---

## 2. Design decisions

### 063.D1. A logged eval names its boards in its own config

`log_to_tracker` and `log_results_file` take `leaderboards` and write it as the config's `leaderboards`, the key the app already reads for a training run. No key is written when none is named, so every run logged so far keeps its config. The board's own rule stays the app's: a name no board has joins nothing. `flock eval log --leaderboard` is the same field for a file scored by hand.

### 063.D2. A display name and notes are set when the run is logged

`--name` and `--notes` go to the run as the tracker's own display name and notes. A reference row needs both: the name people read on the board, and what makes the row different from its neighbours, such as an instruction-tuned model scored on raw requests with no chat template. Setting them later meant a script per backfill.

### 063.D3. The call's GPU count is an input, because a suite's longest task sets the wall time

Shards split tasks, never a task's docs (062.D1), so a suite cannot finish before its longest task. In `report` that task is `gsm8k`: 1,824 s of 6,237 s on OLMo 2 1B, and 7,046 s of 16,062 s on Gemma 4 E2B. On eight GPUs seven shards finish early and wait; on four the wall time is the same for a 1B model and the call holds half the GPUs. The workflow's `gpus` input (8, 4, 2 or 1) sets the call's GPUs and its shard count together. Any count is the same instrument, as 062's tests show for 1, 2, 8 and 12 shards. The call's time limit is 4 hours, above the longest task measured on a 7B model.

### 063.D4. The row is logged by the call itself, through `log_results_file`

With `project`, the worker logs the merged file with `log_results_file` after the merge: the same run `flock eval log` makes, with `results.json`, every task's predictions, a private task's under `private/`, the refusal of a public project for those, and the refusal of a file the project already holds. The run's notes name the workflow run and the results file in the hub, so each value on the board traces to both. The progress run in `eval-ci` stays as it was. The worker never takes the shared account's Hugging Face token: a gated model loads only with the token the workflow sends, and a call without one reads public repos.

The `concurrency` group of 062.D6 is gone. GitHub keeps one waiting run per group and cancels an older waiting one, so a third dispatch dropped the second. A call past the Project's GPU limit is refused at submission, so the submit step sends it again each minute for half an hour and then fails.

---

## 3. Plan

1. `leaderboards`, the display name and the notes in `log_to_tracker`, `log_results_file` and `flock eval log`.
2. The workflow's inputs and the call's GPU count, BOS flag, time limit and logging step.
3. Seconds tables for `report` and `decide`.
4. Score OLMo 2 1B on `report` through the call and compare the file with the banked one.

---

## 4. How it was actually built

**Seconds tables.** `seconds/report.json` (574 tasks) and `seconds/decide.json` (219) hold each task's scoring seconds from one run of OLMo 2 1B on one H200 at the bank's settings, as `base_easy.json` does.

**A SentencePiece-only repo, offline.** The shards run with `HF_HUB_OFFLINE`, and `load_tokenizer` chooses a repo's SentencePiece model only when the cache records that the repo has no `tokenizer.json`. `snapshot_download` writes no such record, so the call asks for that one file after the download and lets the refusal write it.

**Where the row goes.** `log_results_file` takes an `entity`, and the call passes `cerulean-labs`: the token is a person's, whose default organization need not be the one the workflow names. The call reads the project's visibility before it stages anything and refuses one that is not private (a project the run creates is private): a run's page shows the node and the job, which 061.D6 keeps out of public places, and a refusal after hours of scoring would cost the whole call. It asks again just before the row is logged.

**The scheduler's GPUs.** With fewer than 8 GPUs a call can share its node, so each shard gets one entry of the call's own `CUDA_VISIBLE_DEVICES`, not an index counted from 0.

**Nothing of a run stays on the shared account.** `WANDB_DIR` is the call's scratch folder, so the tracker's copies of the private predictions go with it, and `HF_TOKEN_PATH` and `HUGGING_FACE_HUB_TOKEN` are dropped with `HF_TOKEN`.

**Timeouts.** The wait step allows 310 minutes for a call of at most 240, so a call that queues for an hour is not cancelled near its end.

## 5. Known gaps

- A call has four hours whatever its GPU count, so `report` needs 4 or 8 GPUs; 1 and 2 are for a single suite.

- The seconds tables are OLMo 2 1B's. A larger model's long tasks grow unevenly (`drop` and `squad` on a 4B model), so its shards are less even; the scores do not move.
- Two calls at once still depend on the Project's GPU limit, which only its owners read. A call that waits longer than half an hour for a slot fails and is dispatched again.
- A run that fails while its files upload keeps its scores and its boards, and `log_results_file` lets the file be logged again, so the board can show it twice until the failed run is deleted; the board does not filter on a run's state.
- The Flock token and the tracker key are a person's, as in 061. They and the Hugging Face token travel in the call's arguments, which a member of the Nest Project can read; the Hugging Face token should be read-only.
