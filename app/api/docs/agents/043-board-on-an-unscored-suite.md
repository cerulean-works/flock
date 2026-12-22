# 043: a board keyed on a suite with no score reads in mean-rank order

| | |
| --- | --- |
| Status | implemented, pending review |
| Date | 2026-12-09 |
| Builds on | [041](041-leaderboard-boards.md) (D278 to D280: boards, their columns and key column), [042](042-checkpoint-eval-over-in-loop.md) (D283: a checkpoint's eval run stands for its in-loop row) |
| Amends | D280's order and columns for a board whose key column names a suite with no score of its own, and D283's rule on such a board; the leaderboard's answer gains `ordered_by` |

## 1. Goal

The organization's `report` board was made with `report` as its key column. `report` has no score of its own: its parts are on unlike scales (accuracy for `report:en` and `report:zh`, bits per byte for PALOMA and TW Text), so `flock eval` writes no number for it. The board therefore showed an empty first column, "scale unknown" on every row, and its rows came in name order, since nobody is ranked in that column. A checkpoint's eval run never stood for its in-loop row there either, because D283 asks for a value in the key column.

`decide` is the same kind of suite, so a `decide` board made the same way would show the same.

## 2. Design decisions

### D285. A key column that names a suite with no score of its own orders nothing

When a board's key column is a suite that runs list members for and none has a score for, the board reads as the organization's does: the column is left out (its members are the board's columns already, D280), the rows come in mean-rank order over the shown columns, and a checkpoint's eval run stands for its in-loop row when it scores a suite the in-loop row scores (D283's rule for the organization's board). The answer's new `ordered_by` names the column the rows are in the order of, or is `null` for mean rank; the page reads it for its default sort, its leader and its "ordered by" line.

A key column nobody has scored yet and no run lists as a suite (a task's metric, a new suite, a typo) keeps 041's behaviour: it is listed empty, so the board says what it waits for.

Refusing a suite with no score as a key when the board is made was considered and dropped: whether a suite has a score is known only from runs, a board is often made before any run joins it, and the board already on prod would still need a hand fix. Giving such a suite a score of its own (a mean over unlike scales) was dropped as no measure the eval suite defines.

## 3. Plan

1. `core/leaderboard.py`: the column a board is ordered by, used for its order, its first column and D283's rule; `ordered_by` in the answer.
2. Web: the Evals page and the glance read `ordered_by`.
3. Docs: the HTTP API's Evals page.

## 4. How it was actually built

- One variable, `order`, replaces the board's key wherever the key decided something: the stand rule, the first column and the sort. The key itself is still sent in `board`, so the board's form edits what was set.
- `ordered_by` sits at the top of the answer rather than in `board`, since `board` is also an entry of `boards`.
- Tests: a board on `decide` keyed on `decide` (columns, mean rank, order, `ordered_by`), the stand rule on such a board, and `ordered_by` on the organization's board and on a board keyed on a scored suite.

## 5. Known gaps

- On a board keyed on a suite with no score, a checkpoint's eval run stands for its in-loop row by the organization board's rule: it shares a suite with the in-loop row, under any hash.
- The mean rank on the `report` board leaves out GSM8K and GenQA today, since neither has a scale. If `pass_at_1` gets the accuracy scale, `report:en:mathematics` joins the mean rank, and a checkpoint scored on `report_no_generation` there has no mean rank and comes last.
- A suite that has a score of its own but whose every shown row dropped it (a NaN is not logged) reads as a suite with no score until a row scores it.
- A board keyed on `heldout` counts no column, so its rows have no mean rank and come in name order.
