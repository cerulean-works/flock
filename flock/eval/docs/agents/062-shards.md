# 062: a run scored as shards on the GPUs of one node

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-08 |
| Builds on | [054](054-score-suites.md) (`score_suites`), [061](061-nest-ci.md) (the eval from GitHub Actions on Nest) |
| Keeps | every task, request, task hash, suite hash and score; the results file's schema; `flock eval run` without `--shard` |
| Result | `flock eval run --shard I/N --balance FILE` and `flock eval merge`; the Nest workflow scores its eval as eight shards in one call |

The decision numbers are provisional: `062.D1` to `062.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

`base_easy` on a 1B model takes about 35 minutes on one H200, 26 of them scoring: too slow for a check someone waits on. Its tasks are independent, so they can be scored at once on the eight GPUs of one node. This stage splits a run's tasks into shards, one process per GPU, and joins the shards' folders into the `results.json` and `predictions/` one run writes, without a second way to score a task. The Nest workflow of 061 then runs its eval as eight shards in one call, logs its progress to the tracker, and cancels its call when the workflow stops.

**Out of scope:** splitting one task's docs across GPUs, which would change how its batches are formed; calls over several nodes (a CI principal is refused them); an eval on every merge, which is a separate decision.

---

## 2. Design decisions

### 062.D1. Shards split tasks, never a task's docs

A shard scores whole tasks with the unchanged `score_task`, so every task's requests, batches and per-doc values are those of a run on one device, and a task's hash and metrics come out the same (the task-level parallel scoring the bank already accepts as the same instrument). Splitting a task's docs would balance better (`drop` alone is 7 of `base_easy`'s 26 scoring minutes on OLMo 2 1B) but would change a perplexity task's sums and every task's batch composition. With eight shards, `drop` sets the floor of the wall time.

### 062.D2. Balanced by measured seconds, longest task first

`shard_tasks` takes each task's scoring seconds as a run measured them (`TaskResult.seconds`) and fills the shards by Graham's longest-processing-time rule (Graham, "Bounds on multiprocessing timing anomalies", 1969): longest task first, each onto the shard with the least time so far. Its longest shard is within 4/3 of the best split's, and the split is a pure function of the task list, the shard count and the seconds, so every shard computes the same one with no coordination. Ties go to the earlier task and the lower shard, and each shard keeps the run's task order. A task the seconds don't name weighs the mean of those that are named, so a new task in a suite does not stall the plan; with no seconds every task weighs 1. Doc counts were not used: `hellaswag` has more docs than `drop` and takes a third of its time.

### 062.D3. A shard is a run of its tasks, with no suite

`--shard I/N` is a field of `EvalConfig`, so a shard goes through `evaluate` like any run: the same plan of tasks and suites is built and checked first (names, clashes, code-running tasks), then cut to the shard's tasks. A shard writes its tasks and no suite, since a suite's members may sit in other shards. It refuses `wandb_project`: a shard on the tracker would read as a whole run.

### 062.D4. `merge_shards` rebuilds the run from its plan, not from the shards

`flock eval merge` takes the `--task` and `--suite` the shards ran, builds the run's plan as `evaluate` does, and requires the shards' tasks to be exactly the plan's, each in one shard. It orders the tasks as one run would and scores the suites with `score_suites`, so suite scores and hashes are computed by the code a run on one device uses. The merged file is the existing schema: `read_results`, `compare` and the dashboard read it with no change. Nothing in the file says it came from shards except the provenance's command.

### 062.D5. One provenance, checked across shards

Shards of one run must share one instrument: `merge_shards` refuses shards whose provenance differs in any field but `created_at` and `command`, so another commit, GPU type, library version or setting cannot be mixed in. The merged file keeps the earliest `created_at` and the first folder's command, which names its `--shard`. Predictions are copied with their file modes, so a private task's rows stay readable by their owner only.

### 062.D6. The CI call: one node, eight shards, one tracker run, a cancel under its own key

The Nest call asks for 8 GPUs and 96 CPUs, stages the suite's pins and downloads the weights once, then starts one `flock eval run --shard` per GPU with every Hugging Face read offline, so a shard that would fetch anything fails. A failed shard stops the others and fails the call with a message naming only the shard, which the public log may print. The balance comes from `.github/scripts/seconds/<suite>.json`, each task's seconds from one H200 run at the bank's settings; seconds only, no score, since the repository is public.

Each eval opens one run in the private tracker project `cerulean-labs/eval-ci`, named from the workflow run, before anything is staged: it logs each shard's finished tasks every 30 seconds and, at the end, the scores under the names `flock eval log` uses (`tracker_summary`, shared with `log_to_tracker`), the seconds of each stage and `results.json`. A failed shard's log goes to that run, not to the public log, as it names hosts.

The call is submitted under an idempotency key from the workflow run and attempt, in its own step, so GitHub serves the step's log, with the execution id and the tracker run, while the call runs. A second step waits and prints each change of state, and a last step that always runs finds the call by its key and cancels it if it still runs: a cancelled, failed or timed-out workflow no longer leaves its GPUs held until the Slurm limit, which a cancel inside the waiting step could not guarantee when GitHub killed that step first.

The Nest Project admits 8 GPUs at a time and refuses a call past that at submission, so one eval fills it: the workflow runs in one `concurrency` group, and a second dispatch waits for the first instead of failing.

---

## 3. Plan

1. `shard_tasks`, `merge_shards`, `--shard`, `--balance` and `flock eval merge`, with tests that a merged run equals a run on one device value for value.
2. The CI call on eight GPUs, its tracker run, and the submit, wait and cancel steps.
3. Run `base_easy` on OLMo 2 1B serially and as shards, and compare the files with `flock eval compare`.

---

## 4. How it was actually built

**Tests.** A suite tree of nine toy tasks (multiple choice and perplexity) whose suites take members from different shards is run once on one device and as 1, 2, 8 and 12 shards (12 leaves three shards empty). The merged `results.json` equals the single run's in every field but the start time, the command and the clock, and every predictions and per-token file is byte for byte the same.

**The plan's checks moved into one function.** `evaluate` built its task list and checked names inline; that block is now `_plan`, used by `evaluate` and `merge_shards`, with the same checks in the same order.

**Weights once.** The call downloads the weights with `huggingface_hub.snapshot_download` into the cache `HF_HOME` points the shards at, and the shards run with `HF_HUB_OFFLINE`, so eight processes read one copy.

## 5. Known gaps

- A shard prepares its own tasks and loads its own model: eight loads of a 1B model cost little, but for a large model the load is paid eight times.
- The seconds table is measured on one model and one GPU type. A model with another tokenizer or length changes the balance, never the scores.
- The call's queue wait depends on a whole free node in the Platform's default partition, which the caller cannot choose.
