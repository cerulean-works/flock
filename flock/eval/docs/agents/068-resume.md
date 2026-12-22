# 068: a killed run keeps its finished tasks and can be resumed

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-23 |
| Builds on | [014](014-run-provenance.md) (provenance), [062](062-shards.md) (one provenance across the parts of a run), [066](066-request-cache.md) (rows and token ids are cheap to read again) |
| Keeps | every task, request, hash, batch and score; the results file's schema (13); `score_task` and `score_prepared` |
| Result | `partial.json` while a run is unfinished; `flock eval run --resume` and `EvalConfig.resume` |

The decision numbers are provisional: `068.D1` to `068.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

`flock eval run` held every task's result in memory and wrote `results.json` after the last one. A held-out run of 98 tasks that hit its 20 hour limit inside the last task left 97 predictions files and no score. A killed run should lose only the task it was scoring.

**Out of scope:** checkpoints inside a task; rebuilding results from the predictions of older runs; resuming on another commit or machine type.

---

## 2. Design decisions

### 068.D1. Finished tasks are kept in `partial.json`, and `results.json` still means finished

After each task the run rewrites `out/partial.json`: the layout of `results.json`, with the tasks so far and no suites, so `WrittenResults.read` reads it. Rewriting `results.json` itself was rejected: callers take the file's existence as the end of a run (`flock.training.experiments.compare` does), so a killed run would pass as a complete one with fewer tasks. One file per task was rejected because each would repeat the provenance or need a second format.

`partial.json` is written to a temporary file, flushed to disk and renamed, so a reader sees the old file or the new one. A task's predictions are flushed before the file names the task. It is first written before the first task, so a run killed there can be resumed, and removed only after `results.json` is there. `results.json` is written the same way, so it is never half a file, and a folder that has one is finished even if `partial.json` is still beside it.

### 068.D2. A resumed run must be the same instrument, by the rule shards merge under

Every provenance field but `created_at` and `command` must be equal (062.D5): model and digest, dtype, batch tokens, length, BOS, attention, kernel, tokenizer, flock commit, GPU type and library versions. Both callers use one function. This is stricter than `flock eval compare`, which reports another commit or GPU type beside a breach instead of refusing it: `compare` judges two whole runs, and here the two halves become one file that can't say which half came from where. A commit that is `unknown` or `-dirty` is refused even when both sides agree, since two states of the code share the label. The cost is that a fix to flock in the middle of a long run means scoring it again.

No precedent. OLMES skips a task whose predictions and metrics files exist and checks neither the model nor a setting (`oe_eval/run_eval.py`, main at `5a51f50`). lm-evaluation-harness caches single responses under a hash of the request, in a file the user names, and leaves sampled generations out (`lm_eval/api/model.py`, v0.4.3).

### 068.D3. The finished tasks are a prefix of the plan, and each hash is computed again

The tasks in `partial.json` must be the first of this run's, in order, with the same limit. One comparison then covers another suite, another order and another shard. A run that drops the tasks it never reached can still be resumed. Each finished task's rows are read and its requests built again, and the hash must match: a copy staged under `FLOCK_EVAL_HUB` can change under one pin. Its predictions must exist, and its per-token values exactly when this run writes them. A run with no finished task has nothing to mix, so it starts over with no check. The plan isn't recorded, so a resume that forgets a suite finishes without it; the docs say so. All of this happens before the model loads; the provenance is compared after, since it describes the loaded model.

### 068.D4. A refusal changes nothing, and a resume deletes only unfinished work

Every check passes before a file is touched. Then the predictions and per-token values of every task not in `partial.json` are deleted. They are found in the folder, not from the plan: a resumed run may leave out the task the killed one was writing. Without `resume`, a folder that isn't empty is refused as before, and an unfinished run is named as one. The exception is a run that stopped in its first task without predictions, which was never refused. Such a plain rerun deletes nothing, and looks at the folder again once its model has loaded, in case another process has started there. `resume` on a new or empty folder starts a run, so a job script can pass it from the first attempt. A finished run is refused with a message that says so, since returning old results without scoring would hide a command that changed.

### 068.D5. The provenance keeps the first start and the last command

`created_at` is the first process's, as a merged run keeps its earliest shard's. `command` is the last process's, so it holds `--resume`. That says only that the flag was given, since a job script may pass it from the first attempt. A field that marks a run finished by two processes would change the schema for every reader.

---

## 3. Plan

1. `Results.write_partial`, and the predictions flushed before it.
2. `EvalConfig.resume`, the checks, and `--resume`.
3. Tests: a run killed at each task and resumed equals the uninterrupted run.

---

## 4. How it was actually built

**Tests.** A run of a multiple-choice, a sampled generative, a perplexity and a second multiple-choice task, with a suite, is killed at each task with that task's files half written. The resumed run's `results.json` equals the uninterrupted one's in all but the clock, the start and the command, and every other file is equal byte for byte. The same holds after two kills, for a run that finished no task, and for a shard resumed and merged.

**Merging plain runs.** `merge_shards` never needed `--shard`: folders of plain runs that cover a suite's tasks join the same way. That is now tested and documented, for a task known in advance to be long. It copied every file in a folder's `predictions/`; it now copies those of the tasks the folder's results list, so a stray file can't replace another folder's rows, and creates each copy with its source's mode, where a private task's copy was open to others until it was whole.

## 5. Known gaps

- A task longer than the job's time limit never finishes, however often it is resumed.
- The tokenizer's path is part of the provenance, so a local model folder, or a SentencePiece tokenizer, that moved between the two attempts is refused though its digest is the same. Merging shards has the same limit.
- `FLOCK_COMMIT` is trusted as given, and the `sentencepiece` version isn't in the provenance: a change to either the code under one label or that package between two attempts isn't seen. Merging shards has the same limits.
- Two processes using one folder at once are not kept apart: there is no lock. A plain run notices another only once that one has written predictions, so two started together can both score and replace each other's `partial.json`.
- Only a file's contents are flushed, not its folder's entry: after a node crash a filesystem may lose the predictions of a task `partial.json` names, and the resume is refused.
- A non-finite metric, such as a diverged model's infinite perplexity, reads back from `partial.json` as NaN. Both are written as null, so the file is the same.
- A task's predictions are checked to exist, not read again.
