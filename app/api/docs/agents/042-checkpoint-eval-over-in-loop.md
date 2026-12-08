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

The rows of a board are read as before. Then every eval run among them is looked up in the registry's eval links: the version it scored, the training run that saved that version, and the step. A training run's in-loop row is left out when such an eval run scored a checkpoint saved at the row's step or a later one. An eval of an earlier checkpoint leaves the row, since the row then shows later weights. The rule is per board: an eval run that is on no board, or on another one, hides nothing.

A row added by hand follows the same rule. A member who pins a training run and later sees its checkpoint's eval on the board wants one row for the model, and the menu of the eval row removes it as any other.

---

## 3. Plan

1. `Leaderboard.scored`: after the rows are built, one query over `model_version_runs` and `model_versions` for the eval rows, then the filter.
2. An API test with a registry: two training runs that name a board, a checkpoint at each of two steps, an eval of each.

## 4. How it was actually built

- One query per read of a board, over the eval rows' primary keys. No migration: the links and the versions' `run_pk` and `step` exist since 025.
- A deleted version hides nothing, so deleting a checkpoint brings the in-loop row back.

## 5. Known gaps

- The in-loop row and the eval run are tied only through a saved version. A checkpoint scored from a local folder or an exported copy has no link, so both rows show.
- Nothing on the board says that a training run's row was left out for its eval run.
