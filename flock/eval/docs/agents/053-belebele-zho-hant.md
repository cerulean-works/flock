# 053: Belebele in Traditional Chinese

| | |
| --- | --- |
| Status | built |
| Date | 2026-11-29 |
| Builds on | [005](005-tmmluplus.md) (the Chinese cloze format and `acc_per_char`), [010](010-drcd.md) (the `文章：` passage line), [009](009-tw-mock-exams.md) (`MultipleChoiceTask.keep`), [012](012-task-snapshot.md) (the task snapshot) |
| Keeps | every existing task, request, task hash and suite; the snapshot only gains the new task |
| Result | `belebele_zho_hant`: 890 Traditional Chinese reading comprehension questions scored by accuracy, at FP32 parity with lm-evaluation-harness v0.4.3 rendering the same format |

The decision numbers are provisional: `053.D1` to `053.D4` take the next free global numbers after every stage merged before it.

## 1. Goal

The Traditional Chinese tasks score reading comprehension only as bits per byte (`drcd_bpb`, stage 010). This stage adds one scored by accuracy, so a model's reading of a Chinese passage can be read the way its exam scores are.

**Out of scope:** adding the task to `zh_tw` or any other suite, other Belebele languages, and the letter form (`A.` to `D.` shown, the letter scored).

---

## 2. Design decisions

### 053.D1. Belebele `zho_Hant`, in cloze form

Belebele (Bandarkar et al. 2024, arXiv 2308.16884) is 900 four-choice questions on FLORES passages per language variant, under CC-BY-SA 4.0. It is the only accuracy-scored Traditional Chinese reading comprehension set with a public licence we know of. No base-model suite we follow includes it: OLMES and OLMo 3's OlmoBaseEval are English. The nearest precedent is FineWeb2 (Penedo et al. 2025, arXiv 2506.20920), which selects Belebele as an early-signal task for Chinese pretraining ablations (Table 7, p.34) and scores multiple-choice tasks in cloze form, "as previous work has shown that MCF has random performance in the early stages of training" (App. A.5.2, p.32 to 33). The table does not say which Chinese script it used.

lm-evaluation-harness's `belebele_zho_Hant` scores the answer letter. OLMES finds that models learn the letter format late or from targeted data, and at 1B most scored models sit near chance on letters, so this task scores the answer text, as OLMES's cloze formulation does.

### 053.D2. DRCD's passage line, TMMLU+'s scoring

A request is `文章：<passage>\n問題：<question>\n答案：` with each answer right after it, no space, each field stripped: DRCD's format (010), with TMMLU+'s Chinese prefixes (005). The primary metric is `acc_per_char`, and PMI is scored after `答案：`, as TMMLU+'s. FineWeb2 normalizes by tokens because its models share one tokenizer; ours compare tokenizers, so per character, as OLMES's `acc_per_char`. A doc's id is its row's position in the split, as MMLU's in OLMES.

### 053.D3. Five examples from the scored split, and their articles left out

Belebele has one split. The examples are the first question on each of its first five passages (rows 0, 1, 3, 5 and 7), shown to every doc, as OLMES shows curated examples. A passage carries up to two questions, and the other question on an example's passage would be scored after seeing that passage answered, so `keep` drops every row whose article (`link`) is an example's: rows 0 to 8 and 899. 890 docs are scored. The articles are compared by link, which also catches another passage of the same article.

### 053.D4. Parity against lm-evaluation-harness rendering this format

OLMES has no Belebele task, so the reference is lm-evaluation-harness v0.4.3 with a config that restates the format in Jinja over the task's own dumped rows (the scored 890 and the five examples, read by its `first_n` sampler from a split of their own). As for TMMLU+ and DRCD, this checks the scorer and batching, not the format.

---

## 3. Plan

1. Add the task and register it; regenerate the snapshot.
2. Test the doc format and that no question on an example's article is scored.
3. Compare requests with lm-evaluation-harness, then score both in FP32 and BF16 on OLMo 2 1B.

---

## 4. How it was actually built

- **No new prompt path.** The passage line is part of the question text the Chinese `cloze` already renders, and examples by id with a `keep` filter are paths `toy:chinese` and `toy:keep` already pin, so no toy task was added.
- **Requests.** lm-evaluation-harness's 3,560 conditional requests equal ours string for string, in doc order, with the same gold for every doc.
- **Scores.** On OLMo 2 1B in FP32 both sides give `acc_raw` 0.3730 and `acc_per_char` 0.3573 on 890 docs, gold `bpb` within 2.3e-7, the same choice on every doc, and every request within 5.3e-4 nats, inside the parity tolerances (accuracy 0.1 points, `bpb` 1e-4, 99.9 percent agreement, 1e-3 nats). In BF16 the two sides differ by up to 0.34 points and agree on 99.3 percent of docs; each drifts from the FP32 reference by at most 0.22 points, so compare models on this task in one precision.

---

## 5. Known gaps

- 890 docs give a standard error of about 0.017 at an accuracy of 0.43, so two models closer than about 0.05 are not told apart.
- The examples come from the scored split: the five example passages and their siblings are not scored, so the scored set is the other 483 articles, not all of Belebele's.
- PMI (`acc_uncond`) has no reference: lm-evaluation-harness's multiple-choice scoring has no unconditional request after `答案：`.
- The passages are FLORES translations from English Wikinews, Wikivoyage and Wikibooks, so the task reads translated text, not native Taiwanese writing.
