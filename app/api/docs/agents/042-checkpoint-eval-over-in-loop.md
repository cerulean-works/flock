# 042: a checkpoint's eval run stands for its training run on a board

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-09 |
| Builds on | [035](035-org-leaderboard.md) (D253: a training run's in-loop row), [041](041-leaderboard-boards.md) (D279: a run joins a board by its config), the model registry's eval links (025, D182) |
| Amends | the leaderboard's rows: a training run's in-loop row is left out of a board that holds an eval run of a checkpoint it saved |

## 1. Goal

A training run on a board shows its in-loop evals: a limit of docs per task, on the Trainer's settings. When a checkpoint it saved is scored in full, the eval run is the better row for the same weights, and a board that shows both ranks one model twice, once by a preview. The board should rank the eval run and leave the preview to the run's own page.

**Out of scope:** the run's page, which keeps its in-loop evals as before; any change to how a run joins a board.

---

## 2. Design decisions

### D283. On a board that holds a checkpoint's eval run, the in-loop row of the run that saved it is left out

The rows of a board are read as before. Each eval run among them that scored a registry checkpoint then carries the training run that saved the version and its step, from the registry's eval links. A training run's in-loop row is left out when such an eval run scored a checkpoint saved at the row's step or a later one. An eval of an earlier checkpoint leaves the row, since the row then shows later weights. The rule is per board: an eval run that is on no board, or on another one, hides nothing.

Three limits keep a model from leaving the board with its preview:

- **Only a ranked eval run stands for the row.** It is its model's row (not a run nested under a newer one), finished, on the board's usual settings (D212), and it scores a suite the in-loop row scores. On a named board it has a score in the key column under the hash that column settles on. An eval on other settings is hidden and unranked, so it replaces nothing.
- **Only the version the eval run names now counts.** A run keeps its link to every version it ever named, and the same bytes can be two versions, so the link is matched to the name, number and digest in its config.
- **A row a member added by hand stays.** A pin is a deliberate act, often at an earlier step to compare an early model, and its menu must keep removing a row the member can see. Only a row the run's own config put on the board is left out.

---

## 3. Plan

1. `Leaderboard.scored`: after the rows are built, one query over `model_version_runs` and `model_versions` gives each eval row the run and step that saved its checkpoint (`Scored.saved`).
2. `leaderboard`: once the usual settings are known, the in-loop rows a ranked eval stands for are dropped before the rows are grouped by model.
3. Tests: the rule on plain entries (step, a row added by hand, other settings, a running eval), and through the API with a registry (two training runs that name a board, a checkpoint at each of two steps, an eval of each, an eval run pointed back at the earlier version).

## 4. How it was actually built

- One query per read of a board, over the eval rows' primary keys. No migration: the links and the versions' `run_pk` and `step` exist since 025.
- A deleted version hides nothing, so deleting a checkpoint brings the in-loop row back.

## 5. Known gaps

- The in-loop row and the eval run are tied only through a saved version. A checkpoint scored from a local folder or an exported copy has no link, so both rows show.
- Nothing on the board says that a training run's row was left out for its eval run.
- Steps are compared as numbers. A run rewound below a saved checkpoint and trained again logs new in-loop evals at steps the old checkpoint covers, and the old checkpoint's eval run still stands for them until a new checkpoint is scored.
- The eval run stands for the whole row. Where it scores fewer suites than the in-loop row, the board loses the model in the columns only the preview had.
- On the organization's own board the eval run needs a shared suite, not a rank in it: one scored under a minority hash in every shared suite still stands for the row.
- The in-loop row's step is `global_step`, or the history row for a run that logs none, while a checkpoint's step is the one it was pushed with. A run that logs no `global_step` compares two counters.
