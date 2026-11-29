# 052: GSM8K scored on the gold solution

| | |
| --- | --- |
| Status | built |
| Date | 2026-11-29 |
| Builds on | the Minerva MATH gold-only tasks (`minerva_math.py`) and [`GoldOnlyTask`] |
| Keeps | every other task, its hash, requests and scores; every suite |
| Result | `gsm8k_bpb`, 1,319 docs, requests identical to OLMES's |

The decision numbers are provisional: `052.D1` to `052.D3` take the next free global numbers after every stage merged before it.

## 1. Goal

The team wants a grade-school math signal beside Minerva MATH. GSM8K (Cobbe et al. 2021, 2110.14168) is the standard one, but OLMo 3 Base Main scores it by 8-shot chain-of-thought generation of up to 512 tokens, and `flock eval` is a likelihood scorer. OLMo 3's Base Easy answers the same problem for small models by scoring the bits per byte of a human-written gold answer (2512.13961, p.12). OLMES has the path for GSM8K: `compute_gold_bpb` scores a normalized gold solution. This stage adds that as a task.

**Out of scope:** generation, exact-match accuracy, any suite change.

---

## 2. Design decisions

### 052.D1. OLMES's `gsm8k::olmes` with `compute_gold_bpb`, as the reference

OLMES registers no GSM8K bits-per-byte alias. The reference is `gsm8k::olmes` (8 shots, `STD:GSM8k`) with `compute_gold_bpb: true` and `bits_per_byte_corr` as primary metric, the shape of its `lambada:bpb`. With that metric OLMES sends a plain loglikelihood request (`construct_basic_generation_requests` in `oe_eval/tasks/base_task.py`), so no generation runs.

### 052.D2. The scored text is OLMES's normalized solution, quirks included

`normalize_answer_str` (`oe_eval/tasks/oe_eval_tasks/gsm8k.py`) removes the calculator marks and the `#### <answer>` line, collapses whitespace, capitalizes, ends on a period, appends `So the answer is <answer>.` and puts one space around each of `+ - * / =`, replacing double spaces once. A negative answer reads `- 24`. These are copied as they are, since a cleaner rule would break request parity, and the rule lives inline in `gsm8k_doc` with a comment, not in a helper.

### 052.D3. Examples show the answer as written

OLMES renders an example with `doc_to_target`, the row's `answer` field, not the normalized solution. The 8 `STD:GSM8k` examples are written out in `tasks/shots/gsm8k.py` and their answers are already plain sentences, so each doc sets `example` to its context and raw answer. Normalizing them would append a second `So the answer is` sentence.

---

## 3. Plan

1. Pin `openai/gsm8k` (`main`, `test`) and copy the 8 examples.
2. Add `gsm8k_bpb` as a [`GoldOnlyTask`] and register it.
3. Match OLMES's request strings, then its FP32 scores on OLMo 2 1B.

---

## 4. How it was actually built

- `openai/gsm8k` at `740312ad`, licence MIT on its card at that revision. Docs are numbered by row (`row_index`), as OLMES's `id` is the row index.
- The 1,319 request strings equal OLMES's at `5a51f50`, string for string.
- The task joins no suite: it is run by name with `--task gsm8k_bpb`.
