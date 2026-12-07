# 058: The decide and report suites

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-06 |
| Builds on | [`Suite`] and its `macro` mean (003), the Traditional Chinese suites (017), `heldout` (057) |
| Keeps | every task's requests, hash and scores; every existing suite's members, score and hash; `scale()`; the results schema |
| Result | the unscored suites `decide` and `report`, the macros `report:en` and `report:zh` over domain suites, and a guide page saying which to run when |

The decision numbers are provisional: `058.D1` to `058.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

A teammate who finishes a run should not have to assemble OLMo 3's suite by hand to see how it did. Two names now do it: `decide` for a proxy, where every item is bits per byte so it moves at 60M to 400M, and `report` for a 1B-and-up model, with one accuracy number per language. `heldout` (057) stays the third tier, for milestones.

**Out of scope:** any new task, a Traditional Chinese commonsense task, leaderboard groups, new held-out sets, putting `pass_at_1` on the accuracy scale.

---

## 2. Design decisions

### 058.D1. decide is unscored, and a single task it reads gets a one-task suite

A proxy decision names each of decide's items against each rival, never a mean of them, so `decide` has no score. An unscored suite holds only suites, so the four single tasks it reads each get a suite of one, named `decide:<task>`, which also sets the metric read: `fineweb_en` and `fineweb_zh_hant` rank by perplexity, which depends on the tokenizer, and `belebele_zho_hant` by accuracy, which sits at chance at proxy scale; all are read here by bits per byte. The rest are existing suites as they are: `base_easy:qa_bpb` (OLMo 3's definition, not split or reweighted), `tw_text`, `zh_tw:bpb`, `tc_edu:cap:bpb`, `base_easy:math_bpb` and `base_easy:code_bpb`. `zh_cn:bpb` is not in it. `fineweb_edu` (window 8192) stays for older comparisons; `fineweb_en` reads the same documents in windows of 2048 tokens, which every compared model has.

### 058.D2. A report macro is OLMES's `macro` applied twice: benchmarks within a domain, then domains

A domain's score is the unweighted mean of its benchmarks, and a language's the unweighted mean of its domains, so neither a benchmark with many subjects nor a domain with many benchmarks counts for more. A benchmark with subjects is one member through its own suite (`mmlu`, `tmmluplus`), as in `base_easy:qa_rc` (003). There is no chance correction, as OLMES applies none: a domain's level compares across models, not across domains. English and Chinese are never averaged together, and no domain left without a task is counted as zero. The grouping by domain of skill has no precedent; the nearest is OLMo 3's capability groups of Base Main (2512.13961, Table 46). Its reason is that a 1B model's weak mathematics should count as one domain in four.

### 058.D3. Each benchmark sits in the domain OLMo 3 gives its capability; tc-edu and the mocks split by subject

English tasks follow OLMo 3's capability for each task (Table 45), read as commonsense, reading or knowledge. ARC and SciQ ("Science QA") are knowledge, as a 1B model answers them from science facts. QASPER and LAMBADA are reading, since each gives the text the answer comes from. tc-edu and the 學測 mocks each split by subject: 國文 and English are reading (a foreign-language reading test for a Taiwanese student), mathematics is mathematics, the rest knowledge. Each part is one benchmark of its domain, the mean of its subjects, under `report:zh:<domain>:<benchmark>`, so the split adds suites and changes no task. Basic Skills is left out of report: its six tasks would split over four domains, its arithmetic is on another scale than GSM8K's, and it already counts in `base_easy:qa_bpb`. Minerva MATH's generative form is left out too: it takes several times as long as the rest of report on a 1B model, where it scores near the floor; `minerva_math_gen` still runs by name.

### 058.D4. English mathematics is shown beside `report:en` until `pass_at_1` is on the accuracy scale

`report:en:mathematics` is GSM8K (8 worked examples, 8 written solutions per problem, OLMES's `gsm8k::olmo3:n8:v2`). `scale()` puts only `acc_*` metrics on the accuracy scale, so a suite that averaged `pass_at_1` with accuracies would be refused. Whether a pass rate counts as an accuracy is a public choice this stage doesn't make: `report:en` is the mean of three domains, and mathematics is a member of `report` beside it. If `pass_at_1` joins the accuracy scale, `report:en:mathematics` joins `report:en`'s members, and a banked `report:en` is rescored from its task results with no new forward pass. Chinese mathematics (`tc_edu_jh_math`, multiple choice) is an accuracy, so `report:zh` holds it now.

### 058.D5. What is shown beside a macro is never inside it

`report` is unscored and holds the two macros and, beside them, English mathematics, `base_easy:code_bpb`, `paloma` (per source, as Paloma defines no mean), `tw_text`, `drcd_bpb` through `report:zh:drcd_bpb`, `genqa` (whose multiple-choice forms already count in reading and knowledge) and `ceval` (Simplified Chinese, shown for reference and never the basis of a claim; `flock eval compare` and the leaderboard still read it like any suite). Text and code are bits per byte, lower is better, and don't average with accuracies.

---

## 3. Plan

1. `decide` and its one-task suites.
2. The domain suites, `report:en`, `report:zh` and `report`, registered.
3. The snapshot regenerated: new suites only, no task or existing suite changed.
4. A guide page on the tiers, and the suites in the reference table.

---

## 4. How it was actually built

- `decide` and `report` are each one module, `tasks/decide.py` and `tasks/report.py`, whose suites the registry lists through `.suites`. Every task they hold was registered already.
- The tc-edu and mock parts name each subject by its dataset subset, so a subject added to either set later joins no domain until it is placed in one.
- The snapshot's diff adds 20 suites and removes or changes nothing.
- `report` holds generative tasks, so a Flock model, which keeps no key-value cache, is refused before scoring with `--suite report`; the guide says to score a Hugging Face copy.
