# 057: OLMo 3's held-out benchmarks

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-04 |
| Builds on | [`GenerativeTask`] and the graders of 055 and 056 |
| Keeps | every other task's requests, hash and scores; every existing suite's score and hash; the results schema |
| Result | `bbh_<subtask>` (27), `mmlu_pro_<category>` (14), `deepmind_math_<category>` (56) and `lbpp`, in the unscored suite `heldout`, as OLMES's `olmo3:heldout` |

The decision numbers are provisional: `057.D1` to `057.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

OLMo 3 reports four benchmarks it never used to choose between models: BIG-Bench Hard, MMLU-Pro, DeepMind Mathematics and LBPP. They are a check on the choices the other suites drive. This stage adds them as tasks in OLMES's formats, groups them in a suite that nothing deciding reads, and adds what they need that flock lacked: running model-written code, a doc-weighted suite average, and answers that fill a model's whole length.

**Out of scope:** the chat format of OLMES's DeepMind Mathematics config, pass@k above 1, other languages of LBPP, a sandbox stronger than OLMES's guard.

---

## 2. Design decisions

### 057.D1. Held-out tasks are reported only

`heldout` is an unscored suite of four suites, one per benchmark, so `--suite heldout` runs them all and no single number mixes them. Nothing that picks a model, a mix or a checkpoint may read them: a trainer refuses any of their tasks as a validation task, and the docs say they are reported only. Each benchmark's suite reports OLMES's aggregate, so a number compares with OLMo 3's report where the format is the same.

### 057.D2. A `micro` suite weighs its tasks by their docs

OLMES averages BBH, MMLU-Pro and DeepMind Mathematics over docs, not over subtasks. `Suite.micro` does the same: the suite's score is its tasks' scores weighted by their doc counts. A micro suite is scored and holds only tasks. The suite hash covers `micro` only where it is set, so every earlier suite keeps its hash.

### 057.D3. Code is run in a child interpreter under OLMES's guard

LBPP is graded by running each program with its tests. `flock.eval.execution.passes` copies OLMES's `check_correctness`: a fresh `python -I` with no environment, so no token reaches it, in an empty temporary directory, under OLMES's `reliability_guard` (destructive `os`, `shutil` and `subprocess` calls disabled) and a 3-second limit. The program passes only if it runs to its end, shown by a random value the child prints afterwards, so `os._exit(0)` or `sys.exit(0)` fails. OLMES's worker is forked from a process that already holds numpy and pandas; the child loads those a program names before the guard, since loading them calls what the guard disables. The guard is not a sandbox, as OLMES says of its own, so no suite's name implies running code: a task that does says so (`GenerativeTask.runs_code`, not hashed), and `evaluate` refuses it before the model loads unless the run passes `run_code` (`--run-code`). `score_task` and `score_prepared`, which every route to a grader passes through, refuse it the same way without their keyword-only `run_code`. OLMES runs Python 3.12, which evaluates a function's annotations where it is defined, so a program that annotates with `List` and never imports it fails there; Python 3.14 defers them (PEP 649), so before running, the child evaluates each function's annotations just before it and each variable's outside a function just after it, unless the program imports `annotations` from `__future__`. A program that catches the alarm and runs on fails once its time is up. What the program writes is kept nowhere, even what it writes to its descriptors; the child writes the value to a copy of its stdout kept before the program starts.

### 057.D4. An answer longer than the model's room ends at the model's length

LBPP allows 4,096 new tokens and OLMo 2 1B holds 4,096 positions. Generation refused that before. Now, when `max_new_tokens` leaves no room, the prompt is kept whole and each row stops at the model's length, counted as a cap hit, as OLMES's vLLM backend does with `truncate_context` false. A batch holds rows of one cap, so it pads to at most the model's length and never past `batch_tokens`; where every cap is `max_new_tokens`, the batches are the earlier ones. Every other case keeps the earlier rule: the prompt is cut from the left to leave `max_new_tokens`. A model of one position can't generate and is refused.

### 057.D5. Data only OLMES carries comes from private copies

OLMES bundles DeepMind Mathematics' 100-question sample per category, and LBPP's public rows are encoded so crawls don't pick them up. Each task reads a private Hugging Face copy, pinned by revision: `cerulean-works/deepmind-math-sample100` (parquet of OLMES's sample) and `cerulean-works/lbpp-decoded` (decoded, the encoded test file dropped). BBH and MMLU-Pro read their public datasets.

---

## 3. Plan

1. Generation to the model's length.
2. `Suite.micro` and its hash.
3. The executor, the four tasks and their examples written out from OLMES, the suite, the trainer's refusal.
4. Compare with OLMES: request strings, each grader on OLMES's generations, greedy FP32 continuations on its Hugging Face backend, and BF16 metrics on its vLLM backend, on OLMo 2 1B and Qwen3 0.6B base; MMLU-Pro by FP32 log-probabilities.

---

## 4. How it was actually built

- BBH's answers are read with OLMES's `OLMO_3_REGEXES`. OLMES appends two last resorts to that shared list in place, a lone capital letter for letter subtasks and the bare answer pattern; its letter pattern is written `"\b([A-Z])\b"` in a plain string, so its `\b` is a backspace and never matches. Ours keeps both as there. The grader takes its subtask through `functools.partial`, which the snapshot pins by function and keywords.
- BBH's and DeepMind Mathematics' examples exist in OLMES's code only (`FEWSHOT_SOURCES`), so they are written out in `tasks/shots/bbh.py` and `tasks/shots/deepmind_math.py`, generated from OLMES and formatted.
- DeepMind Mathematics' grader is OLMES's: the answer after `Therefore, the final answer is` or else the whole text, cleaned, then equal ignoring case, as yes or no for a boolean, or by sympy. Two departures: sympy parses a model's answer only when it is plain math, as `parse_expr` runs its input as Python, and the random point it compares at is seeded, so a grade repeats; OLMES draws it unseeded. Plain math is checked on Python's syntax tree before anything is evaluated: only arithmetic, integers and finite decimals (`1e3` included), one-letter names, `sqrt` of one argument as the only call, no power within a power, no integer over 100 digits, exponents that are a name or a number (signed, or over a positive whole denominator), and powers whose exponents times their bases' digits stay under a million, as `9**9**9` would exhaust memory where the alarm can't interrupt integer arithmetic. Every reference passes that check. OLMES removes the sign-off `I hope it is correct` with a pattern whose backtracking is cubic over a long run of spaces; ours makes the same cut in one pass (checked equal on 300,000 random strings). OLMES's cleanup removes `<|eot_id|>` as a pattern, which removes every `<` and `>`; it is kept as there.
- LBPP's tests are OLMES's: the setup, then every test, without the first line, meant to drop `from code import <function>`. Where that line is another import (5 problems) the program loses it, as there. The canary problem has no setup and one test, so nothing is left to run; `pass` stands for it.
- OLMES shows LBPP a test drawn with Python's unseeded generator, so its prompts change from run to run. Ours draws it from a generator seeded by the problem's id.
- A micro suite's tolerance in `flock eval compare` still combines its members' as a macro suite's does, since the results file doesn't record `micro` and this stage keeps its schema. The only micro suites are the held-out ones, which no bank holds.
- MMLU-Pro's category filter is a named function under `functools.partial`, as a lambda can't be pinned by the snapshot.
- Compared with OLMES on OLMo 2 1B and Qwen3 0.6B base: every request string is equal; each grader agrees with OLMES's on every sample of OLMES's own BF16 generations; FP32 greedy continuations are identical on DeepMind Mathematics and LBPP and on all but one BBH doc, a near-tie; MMLU-Pro's log-probabilities agree within 2e-4 nats with equal accuracy; BF16 scores agree within twice their combined standard error. OLMES's Hugging Face backend has to be given the model's own `max_length`, as it keeps 2,048 otherwise and cuts long prompts and answers, and LBPP needs batch size 1 there, as it caps new tokens by the longest prompt in a batch. OLMES runs Python 3.12 and flock 3.14, which is why the child evaluates annotations.
