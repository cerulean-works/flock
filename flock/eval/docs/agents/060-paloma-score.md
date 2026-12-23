# 060: One score for Paloma

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-08 |
| Builds on | [`Suite`] and its `macro` and `micro` scores (003, 057), Paloma's sources as suites of domain tasks (008) |
| Keeps | every task's requests, hash and scores; the nine `paloma:<source>` suites' members, scores and hashes; every other suite's hash but `report`'s; the results schema |
| Result | `paloma` is scored: the unweighted mean of the bits per byte of its 309 domains |

The decision numbers are provisional: `060.D1` to `060.D3` take the next free global numbers after every stage merged before it.

## 1. Goal

A board that shows one column per benchmark had nothing to show for Paloma: 008 left `paloma` unscored, because the paper reads each source by itself. Readers combined the nine sources by hand, each in their own way. `paloma` now has one score, computed by the suite, so every board and every reader gets the same number. Tables and claims still read Paloma per source.

**Out of scope:** a flat score for any other suite, how the Flock app shows the column, refreshing the Paloma regression bank.

---

## 2. Design decisions

### 060.D1. Paloma's score is the mean of its 309 domains, each counting once

The paper's macro average considers "all domains equally", so that "all marked domains have equal say" (2312.10523, sec. 4.1), and then reads it per source. The one score here is that average taken over every domain of the nine sources. It is over bits per byte, not perplexity, as a source's own mean is (008): one domain with a very high perplexity doesn't decide it. A source counts by its number of domains, so `c4_100_domains`, `dolma_100_subreddits` and `dolma_100_programing_languages` hold 299 of the 309 and the five one-domain sources count as one domain each. Two other candidates were measured on six baselines and not taken: bits pooled over all bytes, where three sources hold 82% of the bytes, and the mean of the nine sources (OLMES's `paloma::paloma`), where the single document of `ptb` is a ninth of the score. The three agree within 0.04 bits per byte for five models; for the sixth the mean of sources is 0.17 higher than the other two. The score orders models on a board and opens to the sources; no claim cites it.

### 060.D2. `flat` is a third way to score a suite: the mean over the tasks under it

`Suite(..., metric="bits_per_byte", flat=True)` averages `metric` over every task under the suite, at any depth, each once. Member suites keep their own scores: a Paloma source is still the unweighted mean of its domains. The plain mean counts each member suite once and `micro` weighs tasks by docs and holds tasks only; `flat` reaches through member suites, since Paloma's tasks sit one level down. A flat suite sets its `metric`, which every member suite already reads, and is never `micro`. The score needs nothing a results file lacks, so the schema stays.

### 060.D3. `flat` is in the suite hash, so `paloma`'s and `report`'s hashes move

A suite's hash says how its score was made, so `flat` joins it where it is set, as `micro` did (057), and `paloma` also becomes scored with a metric. Its hash moves, and so does that of `report`, which holds it. No task hash moves, nor any Paloma source's. Against a file written before this stage, `flock eval compare` lists `paloma` and `report` as changed and exits 2, while every task and source still compares. The Paloma regression bank is not refreshed here: its 309 tasks and nine sources are what it guards.

---

## 3. Plan

1. `Suite.flat`, its check and its score; `score_suites` hashes the flag.
2. `paloma` flat; the snapshot regenerated.
3. Docs: the suites table, the results page, the tiers guide.

---

## 4. How it was actually built

- The flat score is two lines in `Suite.score`, before the mean's own loop.
- The snapshot's diff changes one suite, `paloma` (`metric`, `scored`, `flat`), and adds `"flat": false` to the other 123. No task entry changes.
- A first version pooled bits over bytes. It needed each perplexity task's byte count in the results file and a new schema, and was dropped for the mean of domains before it merged.

## 5. Known gaps

- The Paloma regression bank predates the score, so a rerun against it lists `paloma` as changed until the bank is refreshed.
- `flock eval compare` bounds a flat score as a mean of its members, since a results file doesn't say how a suite is scored. For Paloma that bound is looser than the mean of 309 tasks would give.
- The Flock app reads a suite score's scale by testing that it is the mean of its members, which a flat score over member suites of unequal size is not; the app needs its own rule for it.
- On a board, a run scored before this stage has the nine sources but no `paloma` score, so it has no rank in that column until its results are scored and logged again. The task scores it holds are enough to do that.
- A training run that validates every Paloma task logs a new `paloma` hash after this stage, so a resumed run's validation boundary moves though no task changed.
- With the Paloma bank as it is, `flock eval compare` exits 2 for every rerun, which hides the exit code of a breach.
