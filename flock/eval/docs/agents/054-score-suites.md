# 054: Suite scoring as a public function

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-01 |
| Builds on | [`evaluate`]'s suite loop and the suite hash it writes to `results.json` |
| Keeps | every task and suite score, every task and suite hash, and every field `results.json` writes for them |
| Result | `flock.eval.run.score_suites`, the loop `evaluate` already ran, now public and called by `evaluate` |

The decision number is provisional: `054.D1` takes the next free global number after every stage merged before it.

## 1. Goal

A training loop that scores tasks between steps (`prepare_task` once, `score_prepared` at each step) gets task results but no suite scores. Suite scores and their hashes were computed only inside `evaluate`, so a training run had no way to log `eval/suites/<suite>` that means the same as a `flock eval` run's suite score. This stage makes that loop public so a caller holding task results scores suites with the same code.

**Out of scope:** any change to how a suite is scored or hashed, and the Trainer's use of it (a separate change).

---

## 2. Design decisions

### 054.D1. The suite loop of `evaluate` becomes `score_suites`

`score_suites(suites, tasks)` takes the suites, each after the suites it holds (as a `Suite`'s `suites` lists them), and the task results under them, and returns the `SuiteResult` list `evaluate` writes. `evaluate` now calls it. One function means a suite score logged during training and one written by `flock eval` cannot drift apart: equal hashes still mean the same members scored the same requests all the way down. A copy in the Trainer was the alternative, and the one-instrument rule rules it out. OLMES scores its aggregates in `oe_eval/tasks/aggregate_tasks.py` after a run's tasks; we know of no precedent for calling that from a training loop.

A missing task or member suite raises `KeyError`, as the loop did when it lived in `evaluate`.

---

## 3. Plan

1. Move the loop out of `evaluate` unchanged into `score_suites`, and call it from `evaluate`.
2. Add it to the Python API page.

---

## 4. How it was actually built

- **Moved, not changed.** The loop body is the one `evaluate` ran; it only reads its inputs from the arguments. `evaluate`'s suite tests (scores, members and how a suite hash moves with the hashes below it) pass unchanged.
- **Docs.** `score_suites` is autodoc'd on the Python API page beside `score_prepared`.
