# 071: behaviour tests as tasks, and their suite

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-22 |
| Builds on | [058](058-tier-suites.md) (a one-task suite names the metric a tier reads), [055](055-gsm8k-generation.md) (a task kind that reports its metric's standard error), [069](069-plain-descriptions.md) (every suite and task says what it measures) |
| Keeps | every existing task, request, hash and score; `results.json`'s schema; the multiple-choice metrics |
| Result | `BehaviourTask` and `Grid`; four measures; tables shipped in the package (`Dataset` with `repo` `cerulean-works/flock`); six tasks and the unscored `behaviour` suite |

The decision numbers are provisional: `071.D1` to `071.D7` take the next free global numbers after every stage merged before it.

## 1. Goal

Every run should report, beside its bits per byte, whether the model behaves consistently: whether it keeps an answer across scripts and wordings, and moves it when a negation or a place should move it. A read of 62 banked checkpoints (the 200M and 400M runs and three released models) tried six behaviours and found four measures that separate training recipes more often than seeds of one recipe: script exposure, Taiwan against Mainland terms after a place, and negation and paraphrase consistency on cloze facts. This stage makes them tasks of the instrument, scored by the same code and settings as every other task, and groups them in one suite.

**Out of scope:** grammar pairs, in-context copying, greedy repetition and invented names (no separation, saturated, or not yet trustworthy in that read); new behaviours; any change to a training run.

---

## 2. Design decisions

### 071.D1. A behaviour test is a multiple-choice task whose doc is a grid

A doc's choices are `contexts` rows, each a context with the same candidate continuations, row after row, and `measure` reads every doc's grid at once into a margin and a pass rate. `BehaviourTask` subclasses `MultipleChoiceTask`, as `GenerativeTask` does, so loading, request building, tokenizing, the resegmentation check, truncation counts and the predictions file are the multiple-choice path unchanged: every choice already carries its own context. Scoring differs in one place, `score_prepared`, which asks the task for its per-doc values instead of `multiple_choice`.

A new behaviour of an existing shape is one task definition: a list, a row-to-doc function with its templates, `contexts` and one of the four measures.

### 071.D2. One doc is the unit whose errors are shared

A fact (one country and relation) under all its paraphrases is one doc; a word pair under all eight cities is one doc. Each doc's margin and pass rate are means over its rows, and the task reports the mean over docs with its standard error over docs. With every doc holding the same number of rows, the mean over docs equals the mean over the per-template items, and the standard error over docs equals the error clustered on the fact (the CR1 sandwich with equal cluster sizes reduces to the standard deviation of cluster means over the root of their count), which Miller (2024, 2411.00640) asks an eval to report. No cluster key is needed anywhere in the code.

The cost: a per-template held-out split is not kept. In the earlier read, held-out templates gave pass rates within 0.04 of the full set.

### 071.D3. Four measures, each a torch function of the grid

- `script_exposure` (invariance, rows in Traditional and Simplified pairs): one less the total variation distance between the pair's shares; passed where the top candidates agree.
- `context_shift` (directional, rows in two halves by region, two candidates): the first term's lead in nats after the first region's places less after the other's; passed above zero.
- `negation_drop` (directional, rows in statement and negation pairs): the gold candidate's share under the statement less under the negation; passed where it drops.
- `paraphrase_agreement` (invariance): the share of row pairs whose top candidates agree; passed where all agree.

A share is a candidate's probability renormalized over its row's candidates. The grid is gathered from `ChoiceScores` once per task, padded to the widest row and masked, so the measures run on the GPU with one host copy for all four metrics. The test types are CheckList's (Ribeiro et al. 2020, 2005.04118); regional terms follow Lyu et al. (2025, 2505.22645). Script invariance by log-probability has no precedent: on models trained on Traditional text alone it measures exposure to Simplified, hence the task's name.

### 071.D4. Hand-written lists ship in the package, pinned by their sha256

The lists are three small tab-separated files in `flock/eval/tasks/lists/`. A `Dataset` whose `repo` is `cerulean-works/flock` reads its `split` as a file name there and its `revision` as the file's sha256, and refuses a file whose hash differs, as a dataset whose commit moved would fail. The task hash and `results.json` record it as any pin, so no schema changes. Such a task `reads` nothing, so `pins` gives it no pin and a run with a staging root neither checks nor pulls it. Candidates are every answer the list holds for a relation, so the row-to-doc step reads the whole (cached) table through `expand`.

The Simplified spellings are written into the Chinese list and the templates (OpenCC 1.1.9 `t2s`, checked to give the same text), so scoring needs no converter.

### 071.D5. The hash covers how choices group into grids, not the measure

`measure` reads as a metric does, so like `grade` it is left out of the hash. Each doc's number of choices is added, as a generative task adds its reference counts: with `contexts` it says which choices are read as one grid, which the requests and gold indices alone don't.

### 071.D6. Each task reports `margin`, `pass_rate` and their standard errors

`margin` is primary: the earlier read's verdicts used margins. Each test's margin is on its own scale (a share, a distance, nats), and higher is better for every one. The standard errors follow `GenerativeTask`'s (`<metric>_stderr`, NaN for one doc).

### 071.D7. `behaviour` is unscored, each test a one-task suite read by its margin

The margins don't average, so `behaviour` has no score and holds `behaviour:<test>` suites of one task each with `metric="margin"`, as `decide` reads a single task (058). The suite is in neither `decide` nor `report`, so no board or tier reads it yet, and the leaderboard treats `behaviour` as a tier of its own: a `behaviour:<test>` suite is never a default column or in a mean rank. A `behaviour:<test>` suite's `about` is its task's.

## 3. Plan

1. Package tables in `Dataset`, `reads` and `pins`.
2. `BehaviourTask`, `Grid` and the four measures; `score_prepared` reads them.
3. The lists, the six tasks and the suite; a toy prompt path; the snapshot.
4. Parity with the earlier read's levels on two models, from the same requests.

---

## 4. How it was actually built

**Same requests.** Regrouped one doc a fact, the six tasks' requests and gold indices equal the earlier read's item files exactly (85 facts per fact task, 40 word pairs).

**Parity.** The six tasks' margins and pass rates were scored on two models, a 200M run and Llama 3.2 1B at `4e20de36`, in BF16, and compared with the earlier read: 24 levels. The tolerance fixed before scoring was 0.005 on every level, and 21 of 24 met it. The three that did not:

| Model | Level | Here | Earlier read | Gap | One unit's flip | BF16 to FP32 drift |
|---|---|---|---|---|---|---|
| 200M run | negation, Chinese, pass rate | 0.5471 | 0.5529 | 0.0059 | 0.0059 (1 of 170 checks) | 0.0000 |
| Llama 3.2 1B | regional terms, margin | 0.1807 | 0.1860 | 0.0053 | not a count | 0.0103 |
| Llama 3.2 1B | regional terms, pass rate | 0.6500 | 0.6750 | 0.0250 | 0.0250 (1 of 40 pairs) | 0.0500 |

The tolerance these tests are held to is therefore not a fixed 0.005: a level matches its reference within one unit's flip (1/N) or the task's own BF16 to FP32 drift, whichever is larger. All 24 levels match under it. It was adopted after these scores were seen, so the 21 of 24 stays on record beside it. The reason is that a pass rate counts units by the sign of a difference. The same requests scored in other BF16 batches differ by up to 0.6 nats on single requests, so a unit near zero flips, and with 40 to 170 units one flip alone is 0.006 to 0.025, above 0.005. OLMES states no tolerance for counted units, so the rule has no precedent there.

## 5. Known gaps

- Script exposure and regional terms are Traditional Chinese only, by design; negation and paraphrase have no Simplified version.
- A paired comparison of two models (the read the earlier study made) is recomputed from the predictions files' per-choice log-probabilities; no paired tool is built.
- The suite has no seed null of its own: a gap between two recipes is read against the gap between seeds of one recipe, which the user has to score.
