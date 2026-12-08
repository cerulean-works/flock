# 060: One score for Paloma

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-08 |
| Builds on | [`Suite`] and its `macro` and `micro` scores (003, 057), Paloma's sources as suites of domain tasks (008), the results file (041) |
| Keeps | every task's requests, hash and scores; the nine `paloma:<source>` suites' members, scores and hashes; every other suite's hash but `report`'s |
| Result | `paloma` is scored: bits per byte pooled over the bytes of its 309 tasks. A perplexity task's result records its bytes, and `results.json` is schema 13 |

The decision numbers are provisional: `060.D1` to `060.D4` take the next free global numbers after every stage merged before it.

## 1. Goal

A board that shows one column per benchmark had nothing to show for Paloma: 008 left `paloma` unscored, because the paper reads each source by itself. Readers pooled the nine sources by hand, each in their own way. `paloma` now has one score, computed by the suite, so every board and every reader gets the same number. Tables and claims still read Paloma per source.

**Out of scope:** a pooled score for any other suite, how the Flock app shows the column, refreshing the Paloma regression bank.

---

## 2. Design decisions

### 060.D1. Paloma's score is total bits over total bytes, code included

The score is the summed bits of every doc in the nine sources over their summed UTF-8 bytes. This is the paper's "ordinary perplexity", computed "over all data" (2312.10523, sec. 4.1), in bits per byte, the unit each task already reports (App. B). The paper names its limit: it "represents fit to domains in proportion to the number of tokens we have chosen to sample from each domain". Here three sources hold 82% of the 139,545,238 bytes (`c4_100_domains` 31%, `dolma_100_subreddits` 30%, `dolma_100_programing_languages` 21%) and `ptb` 0.3%, so a model that reads one small source badly barely moves the score. On six baselines the pooled score and the mean of the nine sources differ by under 0.01 bits per byte for five, and by 0.16 for the sixth. The paper's figure leaves the code sources out; here they stay, so that the score covers the suite a run scored and needs no list of exceptions. OLMES's `paloma::paloma` is the `macro` mean of its sources, which this is not. The score orders models on a board and opens to the sources; no claim cites it.

### 060.D2. `pooled` is a third way to score a suite, read from the tasks under it

`Suite(..., metric="bits_per_byte", pooled=True)` weighs each task's `bits_per_byte` by the bytes it scored, over every task under the suite at any depth. A task's bits per byte times its bytes is its bits, so the result is bits over bytes for all the docs, the way each task already combines its own. Member suites keep their own scores: a Paloma source is still the unweighted mean of its domains (008). `micro` weighs by docs and holds tasks only; `pooled` weighs by bytes and reaches through member suites, since Paloma's tasks sit one level down. A pooled suite sets the `bits_per_byte` metric, which only a perplexity task reports, and is never `micro`.

### 060.D3. A perplexity task's result records its bytes, so the results file is schema 13

`score_suites` sees task results only, in `evaluate` and in a training loop that scores tasks between steps, so the weight has to travel with the task: `TaskResult.num_bytes`, `None` for a task that isn't a perplexity task. A count is not a metric, so it is a field, and a field change bumps the schema. Files of schema 8 to 12 still read: their tasks have no bytes, and a pooled suite in them has no score. A task's bytes depend only on its pinned dataset, so an older run's score is recovered exactly from its own files, by summing `num_bytes` over each task's prediction rows. A schema 13 file whose perplexity task lacks its bytes is refused as damaged. `flock eval compare` holds `num_bytes` exact between two files of schema 13, as it holds doc counts, and says nothing where one side is older.

### 060.D4. `pooled` is in the suite hash, so `paloma`'s and `report`'s hashes move

A suite's hash says how its score was made, so `pooled` joins it where it is set, as `micro` did (057), and `paloma` also becomes scored with a metric. Its hash moves, and so does that of `report`, which holds it. No task hash moves, nor any Paloma source's. Against a file written before this stage, `flock eval compare` lists `paloma` and `report` as changed and exits 2, while every task and source still compares. The Paloma regression bank is not refreshed here: its 309 tasks and nine sources are what it guards. `compare` bounds a pooled score as it bounds a mean of members, from the sources' own bounds; for Paloma that is about 2e-5 bits per byte, tighter than 1e-4 of the score.

---

## 3. Plan

1. `TaskResult.num_bytes`, written by the perplexity scorer, read as optional; schema 13.
2. `Suite.pooled`, its checks and its score; `score_suites` passes the bytes and hashes the flag.
3. `paloma` pooled; the snapshot regenerated.
4. `compare` checks bytes; the tracker logs schema 13.
5. Docs: the results file, the suites table, the tiers guide.

---

## 4. How it was actually built

- The pooled score is a loop over `Suite.tasks` inside `Suite.score`, before the mean's own loop. It names the suite and the task when a task has no bytes, and is NaN when the tasks scored none, so a training loop's validation step goes on.
- The snapshot's diff changes one suite, `paloma` (`metric`, `scored`, `pooled`), and adds `"pooled": false` to the other 123. No task entry changes.
- The check that a pooled suite holds only perplexity tasks needed no code of its own: the existing check that every member reports the suite's metric already refuses any other task.
- The Flock app's list of schemas it reads is held to `READ_SCHEMAS` by a test, so it gains 13 in the same change.

## 5. Known gaps

- The Paloma regression bank predates the score, so a rerun against it lists `paloma` as changed until the bank is refreshed.
- `compare`'s bound for a pooled score is the mean's formula, not one derived from the byte weights.
- The Flock app reads a suite score's scale by testing that it is the mean of its members, which a pooled score is not.
