# 065: tagged runs' checkpoints reach a leaderboard by themselves

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-09 |
| Builds on | [021](021-compare-changed-suites.md) (`compare`), [030](030-bf16-bank.md) (the bank), [063](063-board-rows-from-ci.md) (a board row from the Nest workflow), [064](064-hub-checkpoints-from-ci.md) (a registry checkpoint as the model, `auto`) |
| Keeps | every task, request, hash and score; the workflow's dispatch inputs |
| Result | `flock.eval.watch.missing`; the workflow's `watch` step on an hourly schedule; a push to `main` that touches the eval code scores the reference model and compares it with the bank |

The decision numbers are provisional: `065.D1` to `065.D7` take the next free global numbers after every stage merged before it.

## 1. Goal

A checkpoint reached a board only when someone dispatched the workflow for it. The person who trains a run should do one thing, once, when the run starts, and find its row on the board after each checkpoint that matters. And a change to the eval code should be caught by the instrument itself, on `main`, before it moves a row.

**Out of scope:** any change to the Trainer; an eval of a run that never saved a checkpoint to the registry; boards other than the organization's named ones.

---

## 2. Design decisions

### 065.D1. A run opts in with a tag, `board:<name>`

A training run tagged `board:report` asks for its checkpoints on the `report` board. A tag needs no Trainer change and no new config key, can be added or removed on a running run from its page, and is visible in the runs table. The run query matches a tag only whole, so the watcher reads the organization's boards and asks for exactly those tags: a tag that names no board is never looked at. An untagged run is never touched.

By default only the run's last saved checkpoint is scored, and only once the run has finished: while it trains its last checkpoint changes, and each would get an eval, and a preempted or crashed run may resume. `eval:all` asks for every saved one, and `eval:step-<n>` for the one saved at a step; `suite:<name>` replaces `auto` (064.D2).

### 065.D2. A checkpoint is done when a linked eval run holds its suite under the bank's hashes

The registry links an eval run to the version it scored. A linked run counts when it sits in the training run's project and on its boards, its config names the version's digest, its settings are the bank's (BF16, 16,384 batch tokens, the pinned SDPA backend, no BOS), its command sets no doc limit, it holds a wanted suite, and every suite hash it shares with the bank's current rows is equal. So a suite that changes on `main` makes every tagged checkpoint missing again once the bank has a row under the new hash, and not before: the bank is what says which instrument is current.

### 065.D3. An eval's key is the checkpoint's bytes, the suite and the bank's hashes

`<digest, 16 hex>-<suite>-<hash of the bank's current suite hashes, the run and its boards, 8 hex>`. The step sends a call under `flock-watch-<key>-<try>`, and Nest returns the existing call for a key it has seen. A cycle that finds a call still running under the key leaves it; one that finds it failed sends the next try, three in all, and then raises an error on the run and stops trying. A call whose state Nest does not know is left alone too: it may still run, and a second eval of the same bytes would log a second row. A second cycle over an unchanged organization therefore submits nothing.

### 065.D4. A cycle starts at most two evals of four GPUs each

A 1B checkpoint takes about one H200-hour; each call has the workflow's four-hour limit, so a 7B checkpoint ends too and a cycle commits at most 32. None when nothing is missing, and the Project's GPU limit refuses anything past it. The step starts the evals and ends: it neither waits for them nor cancels them, so a cycle takes seconds, a cycle that fails halfway stops no eval an earlier one started, and a cancel never uses up a try. Each call has its own time limit on Nest. The schedule is hourly with one `concurrency` group, so cycles never overlap.

### 065.D5. The row goes beside the training run, and only into a private project

The eval run is logged to the training run's own project with `leaderboards` set to the run's boards, named by the checkpoint and its step. `log_results_file` refuses a project that is not private when the suite holds private tasks, and a run's page shows the node and the job (061.D6), so the watcher skips a run in a public project and says why by its id.

### 065.D6. The scheduled run's log names ids only

The repository is public and so are its workflow logs. The step prints a run's id, a checkpoint's step, the key and the execution's id. Project, model and run names stay in the private progress run.

**A correction to 064.** Its masking covered a `flock:` dispatch's model, project, name and notes, whole. Every eval dispatch now masks its model, project, name, notes, leaderboards and bank inputs, line by line (a mask covers one line, and a Hugging Face repo may be private too), and a checkpoint whose config names no Hugging Face repo for its tokenizer is refused with the classes that have no parity.

### 065.D7. A push to `main` that touches the eval code is checked against the bank

On a push that changes `flock/eval/**` or `uv.lock`, the workflow scores OLMo 2 1B on `base_easy` on eight GPUs and the worker runs `compare` against the bank's newest row of that model. The reference is the bank's newest finished run of the model at the same dtype, batch tokens and BOS flag that holds the suite: the bank keeps the model's rows on other suites too, which share only some tasks. Stage files and other pages under `flock/eval/docs` start no check. A task or suite scored differently on purpose (another hash) is listed on the progress run and fails nothing, as 021 has it; a score that moves under an unchanged hash fails the run with `Regressed`, whose message lists task names only. Why two files could not be compared goes to the worker's log, since the reason names paths on the node. About 1.5 H200-hours a push.

---

## 3. Plan

1. The push check: the bank's reference read before any scoring, `compare` after the merge.
2. `flock.eval.watch`: the tagged runs, their versions, the linked eval runs, the bank's hashes, the key.
3. The `watch` step and the schedule.

---

## 4. How it was actually built

**No heavy import.** `flock.eval.watch` imports the API client only, so the step runs on the GitHub runner, where neither torch nor the task registry is installed.

**Measured.** One cycle over the organization with nothing tagged takes about six seconds and submits nothing.

## 5. Known gaps

- A run in a public project gets no row. Its checkpoint can be scored by dispatch into a private project.
- The watcher does not delete or supersede an older eval run under old hashes; the board shows a model's newest comparable run (the app's rule).
- With no `suite:` tag, a linked eval run that holds either `decide` or `report_no_generation` counts, whichever the checkpoint's size calls for: the registry's listing of a run's versions carries no file sizes. A checkpoint scored by hand on the other suite is therefore not scored again.
- An eval's key changes whenever any bank hash does. A bank row logged while a checkpoint's eval is still running makes the next cycle start a second eval of the same bytes, and the board then holds two runs of one model, the older nested under the newer.
- A `suite:` tag is checked for its characters only. One that names no suite, or a suite with generative tasks, fails on the worker, three times.
- A checkpoint the worker refuses (another model class or attention) is learnt only from a started call, so it takes one of a cycle's two sends three times before it is given up. The registry's listing of a run's versions does not carry the class.
- The bank's current hashes are read with one request per finished bank run, each cycle.
- The checkpoints come back by project, then oldest run first, so a project listed early with many checkpoints is served before an older run elsewhere.
- A run that saves two models at its last step gets one of them scored.
- Three failed tries end a checkpoint's evals until the bank's hashes change or the failed calls are looked at; the error names the key.
- Nest's service principal admits a fixed number of sessions at a time. A cycle that starts while another run of the workflow holds them is refused at sign-in and fails; the next cycle tries again.
