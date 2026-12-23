# Choose a tier: decide, report or held out

Cerulean scores models in three tiers, each a suite you run by name. This page says which one to run after a training run, what each holds and how to read it.

| Tier | Run it for | Suite |
|---|---|---|
| decide | choosing between proxy runs (data mixes, tokenizers, hyperparameters at 60M to 400M) | `decide` |
| report | saying how good a 1B-and-up model is: a checkpoint you keep, a baseline, a release | `report` |
| held out | checking at a milestone that the choices made with decide and report did not overfit them | `heldout` |

OLMES (2406.08446) and OLMo 3's OlmoBaseEval (2512.13961) set how every task is formatted and scored. The tiers only group the tasks.

## Run a tier

Score a proxy's last checkpoint with `decide`:

```bash
uv run flock eval run \
  --model flock:acme/proxy-400m@checkpoint-20000 \
  --suite decide \
  --batch-tokens 16384 \
  --out results/proxy-400m-decide
```

Score a 1B model with `report`, and with `decide` in the same run, since a model you report on is also compared by decide's items:

```bash
uv run flock eval run \
  --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
  --suite decide \
  --suite report \
  --batch-tokens 16384 \
  --out results/olmo2-1b-report
```

Each task runs once, even when both suites hold it. Compare only runs with the same `--dtype` and `--batch-tokens`. Both tiers read private datasets of the Cerulean organization (`tw_text`, `fineweb_zh_hant`, `tc_edu` and the 學測 mocks), so you need a Hugging Face token of a member in the environment.

`report` holds six generative tasks: `gsm8k` and the five tasks of `genqa`. They decode with a key-value cache, which a Flock model doesn't keep, so a run that reaches them on a `flock:` model fails after the model loads and before any task is scored, `decide`'s included. For a Flock checkpoint, run `decide` on its own, or `report_no_generation`: `report` without those six tasks, so without English mathematics and GenQA. Its parts keep their names (`report:en`, `report:zh` and the rest), and each compares with the same part of a `report` run. Full `report` on a Flock checkpoint waits for generation; until then, score it on a Hugging Face copy of the checkpoint.

## decide

`decide` has no score of its own. A decision names each item and compares it run against run, never a mean of the items. Every item is bits per byte, so it moves at proxy scale where accuracies sit near chance. Lower is better.

| Item | What it measures |
|---|---|
| `base_easy:qa_bpb` | OLMo 3's Base Easy question answering, as OLMo 3 defines it |
| `decide:fineweb_en` | English web text: `fineweb_en`, FineWeb-Edu in windows of 2048 tokens, read by `bits_per_byte` |
| `decide:fineweb_zh_hant` | Traditional Chinese web text from FineWeb-2, read by `bits_per_byte` |
| `tw_text` | Traditional Chinese text written in Taiwan, the mean of its 11 sources ([Scoring Taiwan Traditional Chinese text](tw-text)) |
| `decide:gsm8k_bpb` | GSM8K's human-written solutions |
| `zh_tw:bpb` | TMMLU+, DRCD and the 學測 mocks |
| `tc_edu:cap:bpb` | junior-high exam items on the 會考's five subjects¹ |
| `decide:belebele_zho_hant` | Belebele's Traditional Chinese reading questions, by the gold answer's `bpb` |
| `base_easy:math_bpb` | Minerva MATH's written solutions |
| `base_easy:code_bpb` | HumanEval, MBPP and MultiPL-E MBPP solutions |

Read `zh_tw:bpb` beside `tw_text` and `decide:fineweb_zh_hant`, never alone: it falls when a mix adds question-style text even if Chinese text in general does not improve. Mathematics and code BPB say little about a mix that holds neither.

¹ `tc_edu:cap` holds mostly publishers' items on the 會考's subjects: 34 of its 5,000 items come from real 會考 papers. Its score is not a 會考 score.

### Read decide by topic with `topics`

`topics` extends `decide` to web text split by topic. Each item is one topic of [web text by topic](topics) in one language, such as `topics:en_topics_v1__health`, and like decide's items it has no mean. Score it beside `decide` when a mix changes what a run reads about, to see which topics gain and which lose:

```bash
uv run flock eval run \
  --model flock:acme/proxy-400m@checkpoint-20000 \
  --suite decide \
  --suite topics \
  --batch-tokens 16384 \
  --out results/proxy-400m-decide
```

It holds only the topics whose numbers separate proxy runs beyond seed noise, so a difference on any of them is worth reading.

## report

`report` runs one accuracy macro per language, `report:en` and `report:zh`, and the scores shown beside them. Higher is better for every macro.

A macro is averaged in two steps, OLMES's `macro` aggregate applied twice:

1. A domain's score is the unweighted mean of its benchmarks. A benchmark with many subjects, such as MMLU or TMMLU+, counts once through its own suite.
2. A language's score is the unweighted mean of its domains, so a domain doesn't count for more by holding more benchmarks.

There is no chance correction. A domain of four-option questions starts near 25 percent and one of two-option questions near 50, so compare a domain across models, not one domain against another. No English score is ever averaged with a Chinese one.

### English

| Domain | Suite | Benchmarks |
|---|---|---|
| commonsense | `report:en:commonsense` | `csqa`, `hellaswag`, `winogrande`, `socialiqa`, `piqa` |
| reading | `report:en:reading` | `coqa`, `drop`, `squad`, `qasper_yesno`, `lambada` |
| knowledge | `report:en:knowledge` | `arc_easy`, `arc_challenge`, `sciq`, `sciriff_yesno`, `lab_bench_dbqa`, `lab_bench_protocolqa`, `medmcqa`, `medqa_en`, `jeopardy`, `naturalqs`, `mmlu` |

`report:en` is the mean of these three domains. Mathematics, `report:en:mathematics`, is `gsm8k`: 8 worked examples, then 8 solutions the model writes per problem. Its `pass_at_1` isn't on the accuracy scale suites average, so it is shown beside `report:en`, not inside it. `mmlu` counts inside knowledge and is also shown alone.

### Traditional Chinese

| Domain | Suite | Benchmarks |
|---|---|---|
| reading | `report:zh:reading` | `belebele_zho_hant`; tc-edu's 國文 and English (`report:zh:reading:tc_edu`)²; the mocks' 國文 and English (`report:zh:reading:tw_mock_exams`) |
| knowledge | `report:zh:knowledge` | `tmmluplus`; tc-edu's science, social studies, arts, health and PE, and integrative activities (`report:zh:knowledge:tc_edu`)²; the mocks' other eight subjects (`report:zh:knowledge:tw_mock_exams`) |
| mathematics | `report:zh:mathematics` | `tc_edu_jh_math`² |

`report:zh` is the mean of these three domains. No Traditional Chinese commonsense task exists, so that domain is left out rather than counted as zero.

² tc-edu's items are mostly publishers' question-bank items: of its 9,000 test items, 34 come from real 會考 papers and 185 from 基測 papers. Its scores tell you how a model does on school subjects as publishers test them, not how it would score on the 會考.

### Beside the macros

These are scored in the same run and never averaged into a macro:

| Suite | What it shows | Better |
|---|---|---|
| `report:en:mathematics` | GSM8K, as above | higher |
| `base_easy:code_bpb` | code, as bits per byte of reference solutions | lower |
| `paloma` | English text, one score per source, and the mean of all 309 domains to order a board | lower |
| `tw_text` | Taiwan text, one score per source and their mean | lower |
| `report:zh:drcd_bpb` | DRCD reading comprehension, as the gold answer's `bpb` | lower |
| `genqa` | five question-answering sets with answers the model writes, scored by F1. Their multiple-choice forms already count in reading and knowledge. | higher |
| `ceval` | C-Eval, in Simplified Chinese. Shown for reference: don't base a claim about a model on it. | higher |

## Held out

`heldout` holds BIG-Bench Hard, MMLU-Pro, DeepMind Mathematics and LBPP ([Tasks](tasks#suites)). Run it at a milestone, such as the end of a run or before a release, and never use it to choose a run, a mix or a checkpoint. LBPP runs code the model writes, so the run needs `--run-code`.
