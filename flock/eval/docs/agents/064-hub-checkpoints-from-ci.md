# 064: a checkpoint stored in Flock, scored from CI

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-09 |
| Builds on | [036](036-eval-log.md) (a `flock:` model ref in a run's provenance), [058](058-tier-suites.md) (`decide` and `report`), [063](063-board-rows-from-ci.md) (the Nest workflow logs a board row) |
| Keeps | every task, request, hash and score of `decide` and `report`; the workflow's behaviour for a Hugging Face repo |
| Result | the Nest workflow takes `flock:<project>:<path>@<version>` as its model and `auto` as its suite; the suite `report_no_generation` |

The decision numbers are provisional: `064.D1` to `064.D3` take the next free global numbers after every stage merged before it.

## 1. Goal

The workflow of 063 scores a released model from Hugging Face. The models the team trains are saved to Flock's registry, and none of them could be sent to it: the call downloaded from Hugging Face only, and `report` holds six tasks a Flock model class cannot be scored on. This stage lets one dispatch score a registry version on the suite its size calls for.

**Out of scope:** anything that starts the workflow by itself (the next stage), and generation for Flock model classes.

---

## 2. Design decisions

### 064.D1. `report_no_generation` is `report` without the tasks that need generation

Six tasks of `report` have the model write an answer: `gsm8k` (the whole of `report:en:mathematics`) and the five of `genqa`. A Flock model class has no `generate`, so `report` cannot finish on one. The new suite holds every other part of `report` under its own name and hash: `report:en` without those two parts is not `report:en`, so the suite is unscored and lists `report:en`'s remaining members and the other parts directly. Each part keeps its name and its hash, so its column on a board is the same column a `report` row fills. It is a different suite with a different name, never `report` with a flag: a row that skipped tasks must not look like one that did not.

Full `report` on a Flock checkpoint waits for generation in the Flock classes.

### 064.D2. `auto` chooses the suite by the checkpoint's parameter count, in the worker

Under a billion parameters a checkpoint is a proxy and is scored on `decide`; from a billion up on `report_no_generation` (058 sets the tiers). The count is the weight files' bytes over the saved dtype's width, read from the registry version once it is resolved. The version's total size cannot be used: it counts the optimizer's state, which is several times the weights. The runner sends the seconds table of both suites, since it does not know which one the worker will choose.

### 064.D3. Only a model class on record as matching its Hugging Face twin is scored

`AT_PARITY` lists the Flock classes whose scores on the same weights equal the Hugging Face class's. The call reads the version's `flock.json` before it stages or downloads anything else and refuses any other class with `NotAtParity`, whose message names the class only. A row from an unchecked class would rank beside rows it was never compared with. Today the list holds `Olmo2`. A checkpoint whose config names another attention than `sdpa` is refused the same way: the bank's rows go through the pinned SDPA kernel, and a FlashAttention model does not take it.

---

## 3. Plan

1. The suite and its test, the task snapshot, a line in the tiers page.
2. `flock:` refs in the call: resolve to a number, check the class, download, fetch the tokenizer's repo for the offline shards.
3. `auto` and the seconds tables by suite.

---

## 4. How it was actually built

**A version by number.** The call resolves the ref once and passes `@<number>` on, so a tag that moves while the shards load changes nothing, and the row's config names the bytes that were scored.

**A dispatch's inputs.** The repository is public, and GitHub prints each step's variables in its log. A registry checkpoint is named by its project and path, so an eval's model, project, name, notes, leaderboards and bank inputs are masked first, line by line (a Hugging Face repo may be private too), reading them from the event's file.

**The tokenizer.** A registry version's `config.json` names the Hugging Face repo of its tokenizer. The call downloads that repo's tokenizer files into the shared cache before the shards start, since they run offline.

**The seconds table.** `seconds/report_no_generation.json` is `report.json` without the six tasks: 568 tasks, 3,270 s in all on OLMo 2 1B, the longest 421 s, so four shards finish in about a quarter of an hour of scoring.

## 5. Known gaps

- `AT_PARITY` is a constant in the CI script. A class joins it by a pull request that cites its parity run.
- The parameter count trusts the saved dtype. A checkpoint saved in another width than its `flock.json` says would land on the wrong suite.
