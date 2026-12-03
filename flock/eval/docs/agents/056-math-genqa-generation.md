# 056: Minerva MATH and GenQA scored by generation

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-03 |
| Builds on | [`GenerativeTask`] and `gsm8k` (055) |
| Keeps | every other task's requests, hash and scores, `gsm8k`'s included; every existing suite; the results schema |
| Result | `minerva_math_<subject>_gen` (7 tasks, pass@1 over 4 samples) and `drop_gen`, `jeopardy_gen`, `naturalqs_gen`, `squad_gen`, `coqa_gen` (greedy F1), as OLMES's `minerva_math_<subject>::olmes:n4:v2` and `<task>::xlarge` |

The decision numbers are provisional: `056.D1` to `056.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

OLMo 3 Base Main scores MATH by sampled solutions graded for equivalence, and five question-answering sets by the F1 of a greedy answer. 055 added generation for GSM8K, whose grader compares one number with one reference. This stage generalizes the grader so that a task can score F1 against several references or compare LaTeX expressions, adds two ways of choosing docs that OLMES uses, and defines the twelve tasks.

**Out of scope:** Base Main suites, other generative tasks, pass@k above 1, generation for Flock models.

---

## 2. Design decisions

### 056.D1. A grader takes the text and every reference, and returns an answer and a score

055's `answer(text)` read an answer that the run compared with the doc's single reference. F1 needs the references themselves and gives a fraction; Minerva's equivalence needs sympy on both sides. `GenerativeTask.grade(text, references)` now returns a [`Grade`]: the answer read from the text, for the predictions file, and a score in [0, 1]. The task names its metric, `pass_at_1` (pass@1 over the samples whose score is 1) or `f1` (the mean score), and reports it with its standard error. `gsm8k_grade` is 055's comparison under the new signature; `gsm8k`'s requests and hash are unchanged. The requests of a task run on from doc to doc, so with several references per doc the hash also covers each doc's reference count: `[A, B], [C]` and `[A], [B, C]` grade differently and now hash differently. A task with one reference per doc hashes as before.

### 056.D2. A doc's references are its choices, sharing one context

A generative doc keeps 055's shape: its choices hold the prompt as their context and one reference each as their continuation. Several choices mean several references. Preparation refuses a doc whose choices have different contexts, and decodes each doc once. The predictions row keeps `answer` as the first reference and adds `references` when there are more. DROP's references are span lists, stored as JSON strings, since a choice's continuation is text.

### 056.D3. `expand` makes several docs of one row

CoQA asks several questions about one story and OLMES scores each question as a doc, with the earlier turns in its prompt. `MultipleChoiceTask.expand` maps a row to the rows that become docs. Every doc keeps its source row's position and hash, so the predictions file points back at the dataset. Like `keep`, it is not hashed; the docs it makes are.

### 056.D4. `sample` draws OLMES's docs

OLMES's `*::xlarge` tasks score `random.Random(1234).sample(docs, 10000)` when a split holds more docs (Jeopardy, SQuAD, CoQA). `MultipleChoiceTask.sample` does the same after `keep` and `expand`, in the drawn order, before `limit`. It is not hashed; the docs drawn are. Python's `Random.sample` depends only on the list's length and the seed, so the same docs come out whatever the rows hold.

### 056.D5. A split may join several

CoQA reads `validation` then `train`, as OLMES's split `all` does. `Dataset.split` may name several splits joined by `+`, loaded in order from the hub's staged copy or from Hugging Face; `row_index` counts through them.

---

## 3. Plan

1. `Grade` and the grader signature; references in preparation and in the predictions rows; `gsm8k` on it.
2. `expand`, `sample` and joined splits.
3. The GenQA tasks, their examples written out from OLMES's, and the DROP and SQuAD F1.
4. The Minerva grader and the seven generative MATH tasks.
5. Compare with OLMES: request strings, the grader on OLMES's generations, greedy FP32 continuations on its Hugging Face backend, and BF16 metrics on its vLLM backend, on OLMo 2 1B and Qwen3 0.6B base.

---

## 4. How it was actually built

- The Minerva grader ports lm-evaluation-harness v0.4.3's `minerva_math` utilities that OLMES calls: `last_boxed_only_string`, `remove_boxed`, `normalize_final_answer`, `is_equiv` (sympy's `parse_latex` with a 5-second alarm) and Hendrycks et al.'s `strip_string`. OLMES's exact match also compares `[invalidanswer]` with the reference when a solution states no answer; sympy parses it as a product of letters that no MATH reference equals, so that comparison is left out. On 10,000 pairs of MATH solutions and references, its verdicts and extracted answers equal OLMES's on every pair.
- `parse_latex` refuses any ANTLR runtime but 4.11, and the lock held 4.13.2 through a test dependency, so the root dependencies pin `antlr4-python3-runtime==4.11.*` and add `sympy`.
- DROP's `query_id` repeats once in validation, so its doc ids are row positions and `query_id` is its native id.
- The generative tasks are named `<name>_gen`, since `drop`, `squad` and the others already name the multiple-choice versions.
- The GenQA examples are OLMES's first five fixed examples per task, written out in `tasks/shots/genqa.py` with only the fields the prompts read.
