# Tasks

A task is a [`~eval.tasks.MultipleChoiceTask`] or a [`~eval.tasks.PerplexityTask`] registered by name in `TASKS`, and a suite is a [`~eval.tasks.Suite`] of tasks registered in `SUITES`. [Adding a task](add-task) shows how to write one.

## Available tasks

| Name | Benchmark | Split | Docs | Few-shot | Primary metric |
|---|---|---|---|---|---|
| `arc_easy` | [ARC-Easy](https://huggingface.co/datasets/allenai/ai2_arc) | `test`, all of it, as OLMo 3's Base Easy scores it | 2376 | 5, the curated OLMES examples | `acc_per_char` |
| `arc_challenge` | [ARC-Challenge](https://huggingface.co/datasets/allenai/ai2_arc) | `test` | 1172 | 5, the curated OLMES examples | `acc_uncond` |
| `csqa` | [CommonsenseQA](https://huggingface.co/datasets/tau/commonsense_qa) | `validation` | 1221 | 5, the curated OLMES examples | `acc_uncond` |
| `hellaswag` | [HellaSwag](https://huggingface.co/datasets/allenai/hellaswag) | `validation` | 10042 | 5, the curated OLMES examples | `acc_per_char` |
| `winogrande` | [WinoGrande](https://huggingface.co/datasets/allenai/winogrande) (xl) | `validation` | 1267 | 5, the curated OLMES examples | `acc_raw`, no PMI |
| `socialiqa` | [SocialIQA](https://huggingface.co/datasets/allenai/social_i_qa) | `validation` | 1954 | 5, the curated OLMES examples | `acc_per_char` |
| `piqa` | [PIQA](https://huggingface.co/datasets/ybisk/piqa) | `validation` | 1838 | 5, the curated OLMES examples | `acc_per_char` |
| `mmlu_<subject>` (57) | [MMLU](https://huggingface.co/datasets/cais/mmlu) | `test` | 14042 in all | the subject's first 5 `dev` rows | `acc_per_char` |
| `coqa` | [CoQA](https://huggingface.co/datasets/allenai/coqa-gen2mc), as multiple choice | `validation` | 7728 | none | `acc_per_char` |
| `drop` | [DROP](https://huggingface.co/datasets/allenai/drop-gen2mc), as multiple choice | `validation` | 8380 | 5, written by OLMES | `acc_per_char` |
| `jeopardy` | [Jeopardy](https://huggingface.co/datasets/allenai/jeopardy-gen2mc), as multiple choice | `test` | 2099 | 5, written by OLMES | `acc_per_char` |
| `naturalqs` | [Natural Questions](https://huggingface.co/datasets/allenai/nq-gen2mc), as multiple choice | `validation` | 3293 | 5, written by OLMES | `acc_per_char` |
| `squad` | [SQuAD](https://huggingface.co/datasets/allenai/squad-gen2mc), as multiple choice | `validation` | 10205 | 5, written by OLMES | `acc_per_char` |
| `sciq` | [SciQ](https://huggingface.co/datasets/allenai/sciq) | `validation` | 1000 | 5 from `train` | `acc_per_char` |
| `qasper_yesno` | [Qasper yes/no](https://huggingface.co/datasets/allenai/qasper-yesno) | `train` | 319 | 5 from `train`, the scored split | `acc_raw` |
| `sciriff_yesno` | [SciRIFF yes/no](https://huggingface.co/datasets/allenai/sciriff-yesno) | `train` | 1582 | 5 from `train`, the scored split | `acc_raw` |
| `basic_skills_<skill>` (6) | [Basic skills](https://huggingface.co/datasets/cerulean-works/basic-skills) | `validation` | 5967 in all | 5 of 6 from `validation`, never the doc itself | `acc_per_token` |
| `lab_bench_dbqa` | [LAB-Bench](https://huggingface.co/datasets/futurehouse/lab-bench) DbQA | `train` | 520 | 3 from `train`, the scored split | `acc_per_char` |
| `lab_bench_protocolqa` | [LAB-Bench](https://huggingface.co/datasets/futurehouse/lab-bench) ProtocolQA | `train` | 108 | 3 from `train`, the scored split | `acc_per_char` |
| `medmcqa` | [MedMCQA](https://huggingface.co/datasets/openlifescienceai/medmcqa) | `validation` | 4183 | 5 from `train` | `acc_per_char` |
| `medqa_en` | [MedQA](https://huggingface.co/datasets/davidheineman/medqa-en) (English) | `test` | 1273 | 5 from `train` | `acc_per_char`, no PMI |
| `lambada` | [LAMBADA](https://huggingface.co/datasets/EleutherAI/lambada_openai) | `test` | 5153 | none | `acc_greedy`, greedy match of the last word |
| `minerva_math_<subject>` | [MATH](https://huggingface.co/datasets/EleutherAI/hendrycks_math), one of 7 subjects | `test` | 5000 in all | 4, OLMES's fixed Minerva examples | `bpb` of the solution |
| `gsm8k_bpb` | [GSM8K](https://huggingface.co/datasets/openai/gsm8k) `main` | `test` | 1319 | 8, OLMES's fixed chain-of-thought examples | `bpb` of the solution |
| `gsm8k` | [GSM8K](https://huggingface.co/datasets/openai/gsm8k) `main` | `test` | 1319 | 8, OLMES's fixed chain-of-thought examples | `pass_at_1` over 8 sampled solutions |
| `minerva_math_<subject>_gen` | [MATH](https://huggingface.co/datasets/EleutherAI/hendrycks_math), one of 7 subjects | `test` | 5000 in all | 4, OLMES's fixed Minerva examples | `pass_at_1` over 4 sampled solutions |
| `drop_gen` | [DROP](https://huggingface.co/datasets/EleutherAI/drop) | `validation` | 9536 | 5, written by OLMES | `f1` of a greedy answer |
| `jeopardy_gen` | [Jeopardy](https://huggingface.co/datasets/soldni/jeopardy) `all_questions` | `train` | 10000 of 216930 | 5, written by OLMES | `f1` of a greedy answer |
| `naturalqs_gen` | [Natural Questions Open](https://huggingface.co/datasets/google-research-datasets/nq_open) | `validation` | 3610 | 5, written by OLMES | `f1` of a greedy answer |
| `squad_gen` | [SQuAD](https://huggingface.co/datasets/allenai/squad) | `validation` | 10000 of 10570 | 5, written by OLMES | `f1` of a greedy answer |
| `coqa_gen` | [CoQA](https://huggingface.co/datasets/EleutherAI/coqa), one doc per question | `validation` and `train` | 10000 of their turns | none, earlier turns in the prompt | `f1` of a greedy answer |
| `bbh_<subtask>` (27) | [BIG-Bench Hard](https://huggingface.co/datasets/lukaemon/bbh), held out | `test` | 6511 in all | 3, the paper's chain-of-thought examples | `pass_at_1` of one sampled answer |
| `mmlu_pro_<category>` (14) | [MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro), held out | `test` | 12032 in all | the category's first 5 `validation` rows | `acc_raw`, the letter of one of up to 10 options |
| `deepmind_math_<category>` (56) | [DeepMind Mathematics](https://huggingface.co/datasets/cerulean-works/deepmind-math-sample100) (private), held out | `test`, OLMES's 100 per category | 5600 in all | 5, OLMES's fixed examples | `pass_at_1` of one sampled answer |
| `lbpp` | [LBPP](https://huggingface.co/datasets/cerulean-works/lbpp-decoded) Python (private), held out | `test` | 162 | none | `pass_at_1` over 32 programs run against the tests |
| `cap_<subject>` (5) | Real 會考 (CAP) papers, Taiwan's junior-high exit exam: `chinese`, `english`, `math`, `science` and `social` (private dataset), held out | `test`, the papers' single-answer items that pass tc_edu's text filter and deduplication, each read and passed | 1033 in all (199, 313, 46, 183, 292) | `tc_edu_jh_<subject>`'s 5 | `acc_per_char` |
| `humaneval` | [HumanEval](https://huggingface.co/datasets/openai/openai_humaneval) | `test` | 164 | 3, from `test`, never the doc itself | `bpb` of the solution |
| `mbpp` | [MBPP](https://huggingface.co/datasets/google-research-datasets/mbpp) | `test` | 500 | 3, from `prompt` | `bpb` of the code |
| `mt_mbpp_<language>` | [Multilingual MBPP](https://huggingface.co/datasets/allenai/multilingual_mbpp), one of 17 languages | `test` | 500 each | 3, from `prompt` | `bpb` of the code |
| `tmmluplus_<subject>` (66) | [TMMLU+](https://huggingface.co/datasets/ikala/tmmluplus) v1.1, in Traditional Chinese | `test` | 19646 in all, 85 to 989 per subject | the subject's dev rows in file order: 5, or 3 or 4 for twelve subjects, and one fewer for the 14 test docs that repeat a dev row's question and answer | `acc_per_char` |
| `tw_mock_exams_<subject>` (10) | Taiwanese senior-high mock exams for 學測 and 指考 (internal, private dataset), in Traditional Chinese, and English for 英文. The set is internal because Taiwan's Copyright Act art. 9 exempts exams held under law (official and school papers) but not publisher practice tests, and quoted passages keep their own copyright. | `test`, single-answer items answerable from the text | 18912 in all, 571 to 3713 per subject | the subject's 5 `dev` rows, its shortest self-contained items | `acc_per_char` |
| `tc_edu_<subject>` (9) | Taiwanese junior-high (8 subjects) and senior-high Chinese questions from publishers' question banks (internal, private dataset), in Traditional Chinese, and English for `jh_english`. Internal because most items are publishers' copyrighted teaching material. | `test`, 1000 single-answer items per subject, each read and passed before the set was frozen | 9000 in all, 1000 per subject | the subject's 5 shortest self-contained `dev` items | `acc_per_char` |
| `tc_edu_manyshot_<budget>_<subject>` (17) | The same items and format as `tc_edu_<subject>`, with many examples before each question: a long-context test of in-context learning (Agarwal et al. 2024). Budgets `4k`, `8k` and `32k` hold every complete request within 4,096, 8,192 and 32,768 tokens under each of nine reference tokenizers, for the subjects that fill them with at least 10 examples (`hs_chinese` 32k; `jh_chinese` 8k and 32k; `jh_science` and `jh_social` all three; `jh_english` and `jh_math` 4k). `5shot` is each of those six subjects' baseline. Compare a budget with its `5shot` task, not with `tc_edu_<subject>`. | `test`, as `tc_edu_<subject>` | 1000 per task | the first 5 to 228 rows of the subject's `long_context` split, a fixed order of held-out items that share no question group, passage, source file or near-duplicate with `dev` or `test` | `acc_per_char` |
| `drcd_bpb` | [DRCD](https://huggingface.co/datasets/cerulean-works/drcd), in Traditional Chinese | `test` | 3493 | 1 from `validation`, `1172-3-2` | `bpb` of the first gold answer |
| `belebele_zho_hant` | [Belebele](https://huggingface.co/datasets/facebook/belebele) `zho_Hant`, in Traditional Chinese | `test`, without the questions on the examples' articles | 890 | 5 from `test`, the first question on each of the first five passages | `acc_per_char` |
| `ceval_<subject>` (52) | [C-Eval](https://huggingface.co/datasets/ceval/ceval-exam), in Simplified Chinese | `test` | 12341 in all, 108 to 497 per subject | the subject's 5 `dev` rows in file order, one fewer for the one test doc that repeats a dev row's question and answer | `acc_per_char` |
| `cmmlu_<subject>` (67) | [CMMLU](https://huggingface.co/datasets/haonan-li/cmmlu) v1.0.1 (private mirror), in Simplified Chinese | `test` | 11581 in all, 105 to 411 per subject | the subject's 5 `dev` rows in file order, one fewer for the one test doc that repeats a dev row's question and answer | `acc_per_char` |

Every English QA task's requests are identical, string for string, to OLMES's for the same OLMo 3 Base Easy task (`<task>:rc::olmes:full`, and `mmlu_<subject>:rc::olmes`). Every task scores its whole split, as the `:full` variants do; OLMES's plain `::olmes` configs for HellaSwag, PIQA and SocialIQA sample 1000 docs. WinoGrande, SocialIQA, PIQA and MMLU have no id column, so a doc's id is its row's position in its split, as in OLMES. HellaSwag's rows are numbered the same way, where OLMES keeps its `ind` column, because `ind` repeats within a split (9609 values over 10042 validation rows). SocialIQA and PIQA read the Hub's parquet conversion of their loading scripts, which `datasets` no longer runs. A few HellaSwag choices start with two spaces: removing a leading `[step]` tag leaves a space before the continuation's own, in OLMES too, so we keep it for parity.

The math and code tasks score only the gold text, after the problem, so they report `bpb` alone. The subjects are `algebra` (1187 docs), `counting_and_probability` (474), `geometry` (479), `intermediate_algebra` (903), `number_theory` (540), `prealgebra` (871) and `precalculus` (546). The languages are `bash`, `c`, `cpp`, `csharp`, `go`, `haskell`, `java`, `javascript`, `matlab`, `php`, `python`, `r`, `ruby`, `rust`, `scala`, `swift` and `typescript`. Each task renders its prompt and gold text exactly as OLMES does, quirks included: HumanEval's examples put a space before the already indented solution, which the scored solution doesn't get.

The other QA tasks' requests are identical to OLMES's too (`<task>:rc::gen2mc:xlarge`, `sciq:rc::olmo3`, `<task>:rc::olmes`, `lab_bench_<subset>`, `<task>:rc::none`, `lambada` and `lambada:bpb`). Where OLMES samples few-shot examples, the sample was drawn once with OLMES's code and is written in the task as ids, so every doc of a task sees the same examples, basic skills apart: its docs see 5 of the 6 drawn, never themselves. SciQ, MedQA and LAMBADA have no id column, so a doc's id is its row's position in its split. Basic skills reads `cerulean-works/basic-skills`, a parquet mirror of `allenai/basic-skills`, whose loading script `datasets` no longer runs.

A few behaviours follow OLMES for parity and are worth knowing:

- **The five gen2mc tasks** are OLMo 3's multiple-choice versions of short-form generative QA datasets. CoQA is zero-shot. The other four's few-shot examples exist only in OLMES's code, so they are written out as rows in `flock.eval.tasks.shots`.
- **Qasper, SciRIFF and LAB-Bench show some docs their own answer.** OLMES draws their examples from the split it scores and keeps the doc itself, so 3 to 5 docs per task are shown their own question and answer.
- **Basic skills shuffles each doc's choices** with a generator seeded by the doc's id, as OLMES does, so the order is fixed per doc. Its primary metric is `acc_per_token`; OLMES's own `acc_per_token` equals its `acc_raw`, so compare with OLMES's numbers on `acc_raw`.
- **LAMBADA is one task for two OLMES tasks.** OLMES's `lambada` reports greedy match and `lambada:bpb` reports `bpb`, on the same requests. Our `lambada` reports both: `acc_greedy` is 1 when every token of the last word is the model's most likely next token. `base_easy:qa_rc` reads `acc_greedy` and `base_easy:qa_bpb` reads `bpb`.

`gsm8k_bpb` scores grade-school math word problems by the bits per byte of the human-written solution, for a model too small to write a right one; `gsm8k` scores written solutions. Its requests are identical to OLMES's `gsm8k::olmes` with `compute_gold_bpb` set: `Question: <question>\nAnswer:` after OLMES's 8 fixed examples, then the solution with its calculator marks (`<<48/2=24>>`) and `#### <answer>` line removed, ending `So the answer is <answer>.`, with one space around each operator. The examples show their answers as written. Its suite is `decide:gsm8k_bpb`.

`gsm8k` scores the same problems by solutions the model writes, as OLMo 3 Base Main does (OLMES's `gsm8k::olmo3:n8:v2`). Each doc's prompt, with `gsm8k_bpb`'s 8 examples, is decoded 8 times at temperature 0.6 and top-p 0.6, for up to 512 tokens, each stopping at `Question:`, `</s>`, `<|im_end|>` or a blank line. The blank-line stop cuts a solution written in paragraphs, and is kept because it moves scores. A sample is right when the last number in its text equals the last number of the dataset's answer, after removing thousands separators, `$` and a final period. One difference from OLMES is deliberate: OLMES's pattern drops the minus sign of an integer, so `-3` and `3` match, and ours keeps it (olmes issue 61). Two test answers are negative. The task reports `pass_at_1` and its standard error over docs (see [Metrics](metrics#generation)). It runs on Hugging Face models only, since a Flock model keeps no key-value cache to decode with. Its suite is `report:en:mathematics`. A batch holds at most `--batch-tokens` tokens of prompts and their 512-token caps, so a small model decodes faster with a larger value.

`minerva_math_<subject>_gen` scores MATH by solutions the model writes, as OLMo 3 Base Main does (OLMES's `minerva_math_<subject>::olmes:n4:v2`). The prompt and the 4 examples are `minerva_math_<subject>`'s. Each prompt is decoded 4 times at temperature 0.6 and top-p 0.6, for up to 1024 tokens, stopping at `Problem:` or a blank line. A sample's answers are the text after `Final Answer: The final answer is` and its last `\boxed{}`, or failing both the text between its last two `$`, each normalized as the Minerva paper does. The sample is right when either answer equals the reference (the solution's last boxed answer), as strings after the MATH paper's cleanup or as expressions under sympy's LaTeX parser, as OLMES grades it with lm-evaluation-harness v0.4.3's code: OLMES's exact match or its flexible match, whichever is higher. The parser needs the ANTLR 4.11 runtime, which flock's dependencies pin. The tasks report `pass_at_1` and are in the `minerva_math_gen` suite. Like `gsm8k`, they run on Hugging Face models only.

`drop_gen`, `jeopardy_gen`, `naturalqs_gen`, `squad_gen` and `coqa_gen` score question answering by the answer the model writes, as OLMo 3 Base Main does (OLMES's `<task>::xlarge`). Each prompt is decoded once, greedily, for up to 50 tokens (100 for DROP), and the answer is scored by its F1 against the dataset's answers: SQuAD's word overlap after removing case, punctuation and articles, the best over the references, and DROP's bag-of-words F1 for DROP, where numbers must match. Their prompts follow OLMES's. Where a split holds more than 10,000 docs, the task scores the 10,000 that OLMES's `Random(1234)` draws, in that order. CoQA makes one doc per question, with the story's earlier questions and answers in the prompt, from `validation` then `train`, before that draw. These tasks are the generative forms of `drop`, `jeopardy`, `naturalqs`, `squad` and `coqa`, which score multiple-choice versions of the same data, and they are in the `genqa` suite, not in the Base Easy suites.

### Held-out tasks

The `heldout` suite holds the four benchmarks OLMo 3 reports but never used to choose between models (2512.13961): BIG-Bench Hard, MMLU-Pro, DeepMind Mathematics and LBPP. It also holds our own 會考, 學測 and civil-service papers, `heldout:cap`, `heldout:gsat` and `heldout:civil`, described after them. **Their scores are reported only.** No decision, comparison of training runs or choice of data reads them, so that they stay a check on what the decisions picked. A trainer refuses them as validation tasks, and `heldout` has no score of its own.

- **BBH** (`bbh_<subtask>`) follows OLMES's `bbh:cot::olmo3:heldout`: the subtask's header and its three examples from the paper, each `Question: <input>\nAnswer: Let's think step by step. <reasoning>`, then the question. One answer is sampled at temperature 0.6 and top-p 0.6, up to 512 tokens, stopping at a blank line or a new `Question:`. The answer is read with OLMo 3's patterns (`So the answer is (B).` and others) and compared ignoring case and punctuation, but for `dyck_languages`, whose answers are brackets.
- **MMLU-Pro** (`mmlu_pro_<category>`) follows OLMES's `mmlu_pro_<category>:mc::none`: the question with lettered options, ` A.` to ` J.`, then `Answer:`, scored by the log-probability of each letter. Each category is shown its own first five `validation` rows.
- **DeepMind Mathematics** (`deepmind_math_<category>`) is OLMES's `deepmind_math::olmo3:heldout` without its chat format, which needs a chat template base models lack: five examples `Problem:\n<question>\n\nAnswer: <answer>`, then the question; one answer up to 2,048 tokens at temperature 0.6 and top-p 0.6. It is right when equal to the reference ignoring case, as a yes or no for a true or false, or by value under sympy. A model's answer goes to sympy only when it is plain math (digits, operators, brackets, commas, one-letter names and `sqrt`), as sympy's parser runs its input as Python. OLMES's sample of 100 test questions per category is copied to a private dataset, since its rows come only with OLMES. Its rows keep a `b'...\n'` wrapper from a conversion from bytes, which the prompt removes as OLMES does; `algebra__sequence_nth_term`'s questions are wrapped `b"...\n"`, which OLMES doesn't remove, so they show it, as there.
- **LBPP** (`lbpp`) follows OLMES's `lbpp::olmo3`: the problem and one of its tests in a code block, then `Here is the completed function:` and an open Python block. 32 programs are sampled per problem at temperature 0.6 and top-p 0.6, up to 4,096 tokens, and each is run with the problem's tests by `flock.eval.execution.passes`: a fresh `python -I` with no environment, in an empty directory, under OLMES's guard against destructive calls, with 3 seconds to finish. Annotations are evaluated where they stand, as in OLMES's Python 3.12, so a program that annotates with a name it never imports fails. One problem's tests use `pytest`, so score `lbpp` in an environment that has it, as flock's development install does. **That guard is not a sandbox,** so `flock eval run` scores `lbpp` only with `--run-code`: pass it only on a compute node whose files you can lose, never on a shared login node. OLMES shows a test drawn without a seed, so its prompts change from run to run; ours draws it with the problem's id as the seed. The dataset is a private decoded copy, as the public one is encoded so that web crawls don't pick it up.

`heldout:bbh`, `heldout:mmlu_pro` and `heldout:deepmind_math` average over every doc, not over subtasks, as OLMES's micro average does (see [Suites](#suites)). A 4,096-token answer doesn't fit next to its prompt in a model of 4,096 tokens: the prompt is kept whole and the answer stops at the model's length, counted as a cap hit, as OLMES's vLLM backend does.

`heldout` also holds `heldout:cap`, past papers of the 會考 (CAP), Taiwan's junior-high exit exam, on its five subjects other than writing (`cap_chinese`, `cap_english`, `cap_math`, `cap_science` and `cap_social`). Its items are the real exam's single-answer questions from the regular papers of 103 to 112 and the make-up papers of 109 to 111 (ROC years), as publishers transcribed them, kept only when the text alone answers them; every item was read before the set was frozen, and an item whose key the reader could not confirm but found complete is scored, as in `tc_edu`. The prompt, the five examples and the metric are `tc_edu:cap`'s, so the two differ only in their items: `tc_edu:cap` is mostly publishers' own questions on the same subjects. The dataset is private: it is held out, so it stays off the web, and its examples are tc_edu's publishers' items.

`heldout:gsat` holds past papers of the 學測 (GSAT), Taiwan's General Scholastic Ability Test, on five subjects (`gsat_chinese`, `gsat_english`, `gsat_math`, `gsat_science` and `gsat_social`). Its items are the real exam's single-answer questions from the papers of 111 to 115 (ROC years), as the College Entrance Examination Center published them, kept only when the text alone answers them; `gsat_math` takes 數學A and 數學B together. The text of 數學 and 自然, whose formulas the published files hold as embedded objects, is read from the papers by OCR, with formulas in LaTeX. Every item was read before the set was frozen, and an item whose key the reader could not confirm but found complete is scored, as in `heldout:cap`. 國文, 英文, 自然 and 社會 take `tw_mock_exams`' prompt and its five examples, so each differs from the mock exam task of its subject only in its items. The mock exams have no mathematics, so `gsat_math` shows the five shortest self-contained items of the 111 papers, held out of scoring. The dataset is private, as it is held out.

`heldout:civil` holds past papers of 高考三級 and 普考, Taiwan's senior and junior civil-service exams, in ten domains: `civil_chinese`, `civil_law_english` (the Constitution, 法學緒論 and English, set as one paper), `civil_administrative_law`, `civil_civil_criminal_law`, `civil_taxation`, `civil_accounting`, `civil_economics`, `civil_public_admin`, `civil_computer` and `civil_animal_physiology`. Its items are the single-answer questions of the papers of 113 to 115 (ROC years), as the Ministry of Examination published them, kept only when the text alone answers them and grouped by subject name. Where two exams set the same paper, its items count once. Every item was read before the set was frozen, and an item whose key the reader could not confirm but found complete is scored, as in `heldout:cap`. Six domains match a TMMLU+ subject (國文, 行政法, 稅務, 會計學, 經濟學 and 資訊工程) and take its header and its five examples, so each differs from that TMMLU+ task only in its items. The other four show the five shortest self-contained items of the 113 papers, held out of scoring. The dataset is private, as it is held out.

`drcd_bpb` scores Traditional Chinese reading comprehension as OLMo 3 scores SQuAD and DROP: the bits per byte of the gold answer after the passage and the question. It reads `cerulean-works/drcd`, a parquet mirror of DRCD's GitHub release in SQuAD's schema. A request is `文章：<passage>\n問題：<question>\n答案：` and the first of the two annotated answers, with no space before it, after one example from `validation`. There is no title line, since many DRCD titles are Wikipedia page names in Simplified script. OLMES has no DRCD task, so the reference its requests and float32 scores match is lm-evaluation-harness v0.4.3 rendering this format, as for TMMLU+. OLMo 3 shows SQuAD five examples; DRCD shows one, so that every request fits in 2,048 tokens under OLMo 2's and Qwen 2.5's tokenizers.

`belebele_zho_hant` scores Traditional Chinese reading comprehension by accuracy: four answers to a question on a FLORES passage, each scored after `文章：<passage>\n問題：<question>\n答案：` with no space, as DRCD's format and TMMLU+'s scoring. Belebele has one split, so its five examples come from it, and every question on those examples' articles (ten rows, two per article) is left out of scoring, since it would show the model a passage it has seen answered. OLMES has no Belebele task, and lm-evaluation-harness's `belebele` scores answer letters (the multiple-choice format, which OLMES finds small models do not learn), so the reference its requests and FP32 scores match is lm-evaluation-harness v0.4.3 rendering this format on the same rows, as for DRCD.

### Perplexity tasks

A perplexity task scores each doc's text whole and reports `bits_per_byte`, `loss_per_token` and `perplexity` over all of its docs (see [Metrics](metrics#perplexity)). Each [Paloma](https://arxiv.org/abs/2312.10523) domain is one task, scored on its whole `test` split in windows of 2048 tokens.

The first version has 9 of [Paloma](https://huggingface.co/datasets/allenai/paloma)'s 16 sources: those licensed under AI2's ImpACT Low Risk license or CC BY-SA, without the fringe sources. A source with one domain has one task, `paloma_<source>`. A source with several has one task per domain, `paloma_<source>__<domain>`, and `flock/eval/tasks/paloma.py` lists the domains.

| Source | Tasks | Domains | Docs | Licence |
|---|---|---|---|---|
| `c4_en` | `paloma_c4_en` | 1 | 2,124 | ImpACT LR |
| `mc4` | `paloma_mc4` | 1 | 1,202 | ImpACT LR |
| `wikitext_103` | `paloma_wikitext_103` | 1 | 61 | CC BY-SA |
| `ptb` | `paloma_ptb` | 1 | 1 | ImpACT LR |
| `falcon-refinedweb` | `paloma_falcon-refinedweb` | 1 | 1,711 | ImpACT LR |
| `dolma-v1_5` | `paloma_dolma-v1_5__<domain>` | 5 | 4,481 | ImpACT LR |
| `c4_100_domains` | `paloma_c4_100_domains__<domain>` | 99 | 14,131 | ImpACT LR |
| `dolma_100_subreddits` | `paloma_dolma_100_subreddits__<domain>` | 100 | 46,203 | ImpACT LR |
| `dolma_100_programing_languages` | `paloma_dolma_100_programing_languages__<domain>` | 100 | 7,832 | ImpACT LR |

Every task scores its domain's whole `test` split in windows of 2048 tokens, with `bits_per_byte` as its primary metric. `ptb` is one document of 98,844 OLMo 2 tokens. Paloma is gated: accept its terms on the dataset page before the first run.

`fineweb_edu` scores 5,000 documents of [FineWeb-Edu](https://huggingface.co/datasets/HuggingFaceFW/fineweb-edu), drawn with a fixed seed from one file of its newest dump, in windows of 8192 tokens, with `perplexity` as its primary metric. It reads the public dataset `cerulean-works/fineweb-edu-dev` and belongs to no suite. A model needs a context of at least 8192 tokens to run it. [Scoring the FineWeb-Edu dev set](fineweb-edu) defines the number and lists the ids training data must drop.

The `fineweb` suite scores held-out web text in three languages, all in windows of 2048 tokens, which every model the project compares supports. `fineweb_en` reads the same 5,000 FineWeb-Edu documents as `fineweb_edu`. `fineweb_zh_hant` (3,383 documents) and `fineweb_zh_hans` (5,000) read FineWeb-2's held-out Chinese, split by script, from the private dataset `cerulean-works/fineweb-2-zh-dev`. [Scoring held-out web text in three languages](fineweb) defines each member and how to read it.

`tw_text` and `tw_text_v1` score Traditional Chinese text written in Taiwan and published from 2026-04-01 on, in Paloma's shape: one task per domain of each source, `tw_text_<source>__<domain>` or `tw_text_v1_<source>__<domain>`, or `tw_text_<source>` and `tw_text_v1_<source>` for a source with one domain, each over its domain's rows of the `test` split in windows of 2048 tokens with `bits_per_byte` as its primary metric. `tw_text` reads the frozen `v0` of the private dataset `cerulean-works/tw-text-v0` (24 domains), and `tw_text_v1` the frozen `v1` of `cerulean-works/tw-text-v1` (63 domains, drawn from each source's own metadata and sampled equally). They are two measurements and never read together. Both have the same 11 sources, `judicial`, `ly`, `gov_press`, `cna`, `pts`, `ltn`, `cnyes`, `twreporter`, `ptt`, `zhwiki` and `theses`, and `flock/eval/tasks/tw_text.py` lists their domains at each revision. `theses` is not held out in time: a thesis carries only its academic year (115, dated from 2026-08-01), so its text may predate the window. `judicial` covers 2026-04-01 to 2026-08-31 only. [Scoring Taiwan Traditional Chinese text](tw-text) describes both sets, how they differ and how to get access.

### Behaviour tasks

A behaviour task scores how consistently a model answers, not how well it answers: each doc is one fact or one word pair, its choices a grid of contexts by candidate answers, and the task reports a `margin` (its primary metric) and a `pass_rate`, each with its standard error over docs. Its lists are tab-separated files in `flock/eval/tasks/lists/`, pinned by their sha256, so the tasks read nothing from a hub. [Reading behaviour tests](behaviour) defines each test and how to read it.

| Task | List | Docs | Test |
|---|---|---|---|
| `behaviour_script_exposure_zh` | `facts-zh.tsv` | 85 facts | the same cloze in Traditional and Simplified script |
| `behaviour_regional_terms_zh` | `regional.tsv` | 40 word pairs | a Taiwan word against a Mainland one, after Taiwan and Mainland cities |
| `behaviour_negation_en`, `behaviour_negation_zh` | `facts-en.tsv`, `facts-zh.tsv` | 85 facts | a statement against its negation |
| `behaviour_paraphrase_en`, `behaviour_paraphrase_zh` | `facts-en.tsv`, `facts-zh.tsv` | 85 facts | six paraphrases of one cloze |

## Suites

A suite's score is the unweighted mean of its members' scores, as OLMES's `macro` aggregate, or, for a suite marked `micro`, the mean over all its tasks' docs, as OLMES's `micro` aggregate, so a large task counts for more. A suite marked `flat` is scored from every task under it instead, each counting once (see below). A member task gives the suite's `metric`, or its own primary metric if the suite sets none. A member suite counts as one member, whatever its size, and gives its own score, so a suite that sets `metric` holds only suites that set the same one. A scored suite's members share one scale: all accuracies, or all one other metric such as `bpb` or perplexity `bits_per_byte`, since those don't average. `base_easy` has no score of its own: it groups suites whose scores don't average, so that one name runs them all.

| Name | Members | Metric | OLMES suite |
|---|---|---|---|
| `mmlu` | the 57 `mmlu_<subject>` tasks | each task's primary metric (`acc_per_char`) | `mmlu:rc::olmes` |
| `mmlu:bpb` | the 57 `mmlu_<subject>` tasks | `bpb` | `mmlu:rc:bpb::olmes` |
| `basic_skills` | the 6 `basic_skills_<skill>` tasks | each task's primary metric (`acc_per_token`) | `basic_skills:rc::olmes` |
| `basic_skills:bpb` | the 6 `basic_skills_<skill>` tasks | `bpb` | `basic_skills:rc:bpb::olmes` |
| `base_easy:qa_rc` | `arc_easy`, `arc_challenge`, `csqa`, `hellaswag`, `winogrande`, `socialiqa`, `piqa`, `sciq`, `qasper_yesno`, `sciriff_yesno`, `lab_bench_dbqa`, `lab_bench_protocolqa`, `medmcqa`, `medqa_en`, `coqa`, `drop`, `jeopardy`, `naturalqs`, `squad`, `mmlu`, `basic_skills`, `lambada` | each task's primary metric | `olmo3:base_easy:qa_rc` |
| `base_easy:qa_bpb` | the same tasks, with `mmlu:bpb` and `basic_skills:bpb` in place of `mmlu` and `basic_skills` | `bpb` | `olmo3:base_easy:qa_bpb` |
| `base_easy:math_bpb` | the 7 `minerva_math_<subject>` tasks | `bpb` | `olmo3:base_easy:math_bpb` |
| `mt_mbpp` | the 17 `mt_mbpp_<language>` tasks | `bpb` | `mt_mbpp_v2fix` |
| `base_easy:code_bpb` | `humaneval`, `mbpp`, `mt_mbpp` | `bpb` | `olmo3:base_easy:code_bpb` |
| `genqa` | `drop_gen`, `jeopardy_gen`, `naturalqs_gen`, `squad_gen`, `coqa_gen` | each task's primary metric (`f1`) | none |
| `minerva_math_gen` | the 7 `minerva_math_<subject>_gen` tasks | each task's primary metric (`pass_at_1`) | none |
| `heldout:bbh` | the 27 `bbh_<subtask>` tasks | `pass_at_1`, averaged over docs | `bbh:cot::olmo3:heldout` |
| `heldout:mmlu_pro` | the 14 `mmlu_pro_<category>` tasks | `acc_raw`, averaged over docs | `mmlu_pro:mc::olmo3:heldout` |
| `heldout:deepmind_math` | the 56 `deepmind_math_<category>` tasks | `pass_at_1`, averaged over docs | `deepmind_math::olmo3:heldout`, without its chat format |
| `heldout:lbpp` | `lbpp` | `pass_at_1` | `lbpp::olmo3` |
| `heldout:cap` | `cap_chinese`, `_english`, `_math`, `_science` and `_social`: real 會考 papers, held out | each task's primary metric (`acc_per_char`) | none |
| `heldout:gsat` | `gsat_chinese`, `_english`, `_math`, `_science` and `_social`: real 學測 papers, held out | each task's primary metric (`acc_per_char`) | none |
| `heldout` | the six `heldout:` suites, reported only | unscored | `olmo3:heldout`, plus `heldout:cap` and `heldout:gsat` |
| `base_easy` | `base_easy:qa_rc`, `base_easy:qa_bpb`, `base_easy:math_bpb`, `base_easy:code_bpb` | unscored | none |
| `tmmluplus:stem`, `tmmluplus:social_sciences`, `tmmluplus:humanities`, `tmmluplus:other` | that category's subject tasks | each task's primary metric (`acc_per_char`) | none |
| `tmmluplus` | the four category suites | each category suite's score | none |
| `tmmluplus:taiwan` | `tmmluplus_geography_of_taiwan`, `tmmluplus_ttqav2`, `tmmluplus_taiwanese_hokkien` | each task's primary metric (`acc_per_char`) | none |
| each of the above with `:bpb` | the same tasks, or the `:bpb` category suites for `tmmluplus:bpb` | `bpb` | none |
| `tmmluplus:all` | `tmmluplus`, `tmmluplus:bpb`, `tmmluplus:taiwan`, `tmmluplus:taiwan:bpb` | unscored | none |
| `tw_mock_exams` | the 10 `tw_mock_exams_<subject>` tasks | each task's primary metric (`acc_per_char`) | none |
| `tw_mock_exams:bpb` | the 10 `tw_mock_exams_<subject>` tasks | `bpb` | none |
| `tw_mock_exams:all` | `tw_mock_exams`, `tw_mock_exams:bpb` | unscored | none |
| `tc_edu` | the 9 `tc_edu_<subject>` tasks | each task's primary metric (`acc_per_char`) | none |
| `tc_edu:jh` | the 8 junior-high `tc_edu_jh_<subject>` tasks | each task's primary metric (`acc_per_char`) | none |
| `tc_edu:cap` | `tc_edu_jh_chinese`, `_english`, `_math`, `_science` and `_social`: the five subjects of the 會考 (CAP), Taiwan's junior-high exit exam, other than its writing test. These are mostly publishers' items on the 會考's subjects, not 會考 papers. | each task's primary metric (`acc_per_char`) | none |
| `tc_edu:bpb`, `tc_edu:jh:bpb`, `tc_edu:cap:bpb` | the same tasks | `bpb` | none |
| `tc_edu:all` | `tc_edu`, `tc_edu:jh`, `tc_edu:cap` and their `:bpb` suites | unscored | none |
| `zh_tw` | `tmmluplus`, `tw_mock_exams` | each member suite's score | none |
| `zh_tw:bpb` | `tmmluplus:bpb`, `drcd_bpb`, `tw_mock_exams:bpb` | `bpb` | none |
| `ceval`, `cmmlu` | the benchmark's subject tasks | each task's primary metric (`acc_per_char`) | none |
| `ceval:<category>`, `cmmlu:<category>` | that category's subject tasks, for `stem`, `social_science`, `humanities` and `other` | each task's primary metric (`acc_per_char`) | none |
| `cmmlu:china_specific` | the 15 subjects CMMLU tags China specific, each also in its category | each task's primary metric (`acc_per_char`) | none |
| each of the above with `:bpb` | the same tasks | `bpb` | none |
| `ceval:all`, `cmmlu:all` | every suite above for that benchmark | unscored | none |
| `zh_cn` | `ceval`, `cmmlu` | each member suite's score | none |
| `zh_cn:bpb` | `ceval:bpb`, `cmmlu:bpb` | `bpb` | none |
| `paloma:<source>` | the source's tasks | `bits_per_byte` | OLMES's task `paloma_<source>::paloma`: the same number for a source with one domain, and its docs pooled instead of a mean of domains for a source with several |
| `paloma` | the 9 `paloma:<source>` suites | `bits_per_byte`, as the mean of all 309 tasks | none: OLMES's `paloma::paloma` is the mean of its sources |
| `fineweb` | `fineweb_en`, `fineweb_zh_hant`, `fineweb_zh_hans` | `bits_per_byte` | none |
| `tw_text:<source>` | the source's tasks | `bits_per_byte` | none |
| `tw_text` | the 11 `tw_text:<source>` suites | `bits_per_byte` | none |
| `tw_text_v1:<source>` | the source's tasks | `bits_per_byte` | none |
| `tw_text_v1` | the 11 `tw_text_v1:<source>` suites | `bits_per_byte` | none |
| `decide:fineweb_en`, `decide:fineweb_zh_hant` | the one task named after the colon | `bits_per_byte` | none |
| `decide:gsm8k_bpb`, `decide:belebele_zho_hant` | the one task named after the colon | `bpb` | none |
| `decide` | `base_easy:qa_bpb`, `decide:fineweb_en`, `decide:fineweb_zh_hant`, `tw_text`, `decide:gsm8k_bpb`, `zh_tw:bpb`, `tc_edu:cap:bpb`, `decide:belebele_zho_hant`, `base_easy:math_bpb`, `base_easy:code_bpb` | unscored | none |
| `report:en:commonsense` | `csqa`, `hellaswag`, `winogrande`, `socialiqa`, `piqa` | each task's primary metric | none |
| `report:en:reading` | `coqa`, `drop`, `squad`, `qasper_yesno`, `lambada` | each task's primary metric | none |
| `report:en:knowledge` | `arc_easy`, `arc_challenge`, `sciq`, `sciriff_yesno`, `lab_bench_dbqa`, `lab_bench_protocolqa`, `medmcqa`, `medqa_en`, `jeopardy`, `naturalqs`, `mmlu` | each member's score | none |
| `report:en` | the three `report:en:` domain suites above | each member suite's score | none |
| `report:en:mathematics` | `gsm8k` | `pass_at_1` | none |
| `report:zh:reading:tc_edu`, `report:zh:reading:tw_mock_exams` | the benchmark's 國文 and English tasks (`tc_edu_hs_chinese`, `tc_edu_jh_chinese`, `tc_edu_jh_english`; `tw_mock_exams_chinese`, `tw_mock_exams_english`) | each task's primary metric (`acc_per_char`) | none |
| `report:zh:knowledge:tc_edu`, `report:zh:knowledge:tw_mock_exams` | the benchmark's other subjects but `tc_edu_jh_math` | each task's primary metric (`acc_per_char`) | none |
| `report:zh:reading` | `belebele_zho_hant`, `report:zh:reading:tc_edu`, `report:zh:reading:tw_mock_exams` | each member's score | none |
| `report:zh:knowledge` | `tmmluplus`, `report:zh:knowledge:tc_edu`, `report:zh:knowledge:tw_mock_exams` | each member suite's score | none |
| `report:zh:mathematics` | `tc_edu_jh_math` | `acc_per_char` | none |
| `report:zh` | the three `report:zh:` domain suites above | each member suite's score | none |
| `report:zh:drcd_bpb` | `drcd_bpb` | `bpb` | none |
| `report` | `report:en`, `report:en:mathematics`, `report:zh`, `base_easy:code_bpb`, `paloma`, `tw_text`, `report:zh:drcd_bpb`, `genqa`, `ceval` | unscored | none |
| `behaviour:<test>` | the one `behaviour_<test>` task | `margin` | none |
| `behaviour` | the six `behaviour:<test>` suites | unscored | none |

[Choose a tier](tiers) says when to run `decide` and `report` and how their scores read.

The Base Easy suites hold only the tasks that exist so far, so their scores change as tasks are added. OLMES groups ARC-Easy and ARC-Challenge into one suite with no metric of its own; here they are two members of `base_easy:qa_rc`. `basic_skills`, and so `base_easy:qa_rc`, averages our `acc_per_token`, which divides by the real token count. OLMES's equals its `acc_raw`, so these two scores differ from OLMES's by that member. In BF16, `lambada`'s `acc_greedy` can also differ by a few near-tie docs, since our argmax is taken over FP32 logits and OLMES's over its BF16 log-probabilities. See [Suites in results](results#suites) for when two suite scores compare.

The `tmmluplus` score is the mean of the four category means, as the dataset card computes its total, so each category counts once however many subjects it has. `tmmluplus:taiwan` holds the three subjects behind the Taiwan columns of the Gemma-3-TAIDE model cards.

The mock exam tasks read `cerulean-works/tw-mock-exams`, a private dataset: the papers are school and publisher mock exams whose rights don't allow a public copy, so only members of the organization can run them, with a Hugging Face token in the environment. The subjects are `english` (英文), `social` (社會), `chinese` (國文), `science` (自然), `history` (歷史), `civics` (公民與社會), `biology` (生物), `geography` (地理), `physics` (物理) and `chemistry` (化學). The items were transcribed from scanned papers, and each task scores only single-answer items a text-only model can answer: no multi-answer, character-sensitive (錯別字, 字音, 字形), listening, cloze, figure or follow-up items. A grouped item shows its passage on the line before the question. 英文 uses MMLU's English format, the others TMMLU+'s Chinese one. No reference implementation scores this data, so there are no reference numbers to compare with.

`zh_tw` and `zh_tw:bpb` give one Traditional Chinese number of each kind, next to the Base Easy suites. No benchmark suite to follow exists: OLMo 3's Base Easy is English only, and TMLU and TMMLU+ each average only their own subjects. Each benchmark is one member through its own suite, so TMMLU+ (66 subjects) and the exam set (10) each count as one member. `drcd_bpb` reports only `bpb`, so it is in `zh_tw:bpb` alone. The exam set's `english` subject is an English exam, so a small part of both scores measures English. Use `zh_tw:bpb` for small checkpoints, whose accuracy is still near chance, and `zh_tw` for larger models. Run both with `--suite zh_tw --suite zh_tw:bpb`; the tasks they share run once. Both read the private exam set, so they need the access described above.

`ceval_<subject>` and `cmmlu_<subject>` score native Simplified Chinese exam questions in the same format as TMMLU+, with `问题：` in place of `問題：`: the benchmark's own header for the subject, the subject's five `dev` rows, then `问题：<question>\n答案：` and each choice with no space before it. C-Eval's header is `以下是中国关于<subject>的单项选择题，请选出其中的正确答案。` and CMMLU's is `以下是关于<subject>的单项选择题，请直接给出正确答案的选项。`, as each paper prompts. Both papers score the answer's letter; these tasks score the answer's text, as TMMLU+ does. C-Eval scores `test`, whose labels are public since July 2025, rather than the 1346-doc `val` split that lm-evaluation-harness's `ceval-valid` scores. CMMLU's own repository is a loading script that `datasets` no longer runs, so its tasks read `cerulean-works/cmmlu`, a private parquet mirror of its v1.0.1 zip with every cell unchanged. Like the exam set, they need a Hugging Face token of an organization member. Both sets are licensed for non-commercial use only.

Unlike TMMLU+, `ceval` and `cmmlu` are the mean over all subjects, not over categories, because both papers average subjects. `zh_cn` and `zh_cn:bpb` hold one member per benchmark, as `zh_tw` does, so read a model's `zh_tw` and `zh_cn` side by side. Run them with `--suite zh_cn --suite zh_cn:bpb`.

Two docs are left out, because one of their wrong choices is a lone symbol that most tokenizers merge into `答案：`, which leaves that choice no token to score: C-Eval `operating_system` row 32 (choice `<`) and CMMLU `computer_science` row 108 (choice `%`). A few more choices start with a character that merges into `答案：` in the same way, such as `“`, or `《` under Gemma 4's tokenizer. Their first character then isn't scored, though `acc_per_char` and `bpb` still count it. The `答案：` tokens stay intact for 99.6% of C-Eval's choices and 99.2% of CMMLU's under the OLMo 2, Qwen 2.5, Llama 3.2 and Qwen3.5 tokenizers, and for 98.2% and 97.4% under Gemma 4's. OLMES has no Chinese task, so the reference these tasks' requests and FP32 scores match is lm-evaluation-harness v0.4.3 rendering this format, as for TMMLU+.

A Paloma source is a suite of its domains, scored as their unweighted mean, as the paper averages a source's domains. OLMES instead reports a source's bits per byte over all of its docs together, so a source with several domains differs from OLMES's number.

`paloma` itself is flat: its score is the unweighted mean of the `bits_per_byte` of all 309 domains, so every domain counts once, as the paper's macro average gives all domains an equal say (sec. 4.1). A source counts by its number of domains: the three with about 100 each hold 299 of the 309, and `c4_en`, `mc4`, `wikitext_103`, `ptb` and `falcon-refinedweb` count as one domain each. Use the score to order models on a board, and read and quote Paloma per source, as the paper does.

A `tw_text` or `tw_text_v1` source is a suite of its domains, scored as their unweighted mean, as a Paloma source is. Each also has a score: the unweighted mean of its 11 sources, so each source counts once whatever its size. `paloma`'s score counts each domain once instead, so the two are both bits per byte, but a mean of sources and a mean of domains.

## Classes

[[autodoc]] eval.tasks.MultipleChoiceTask

[[autodoc]] eval.tasks.GoldOnlyTask

[[autodoc]] eval.tasks.GenerativeTask

[[autodoc]] eval.tasks.BehaviourTask

[[autodoc]] eval.tasks.Grid

[[autodoc]] eval.tasks.Reading

[[autodoc]] eval.tasks.Grade

[[autodoc]] eval.requests.Sampling

[[autodoc]] eval.tasks.Dataset

[[autodoc]] eval.tasks.Fewshot

[[autodoc]] eval.tasks.MCDoc

[[autodoc]] eval.tasks.RowFields

[[autodoc]] eval.tasks.SourceRow

[[autodoc]] eval.tasks.Choice

[[autodoc]] eval.tasks.cloze

[[autodoc]] eval.tasks.MCRequests

[[autodoc]] eval.tasks.PerplexityTask

[[autodoc]] eval.tasks.TextDoc

[[autodoc]] eval.tasks.Suite
