# 066: a suite's rows and token ids are read and tokenized once per tokenizer

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-21 |
| Builds on | [030](030-bf16-bank.md) (the bank's settings), [062](062-shards.md) (`TaskResult.seconds`) |
| Keeps | every task, request, hash, batch and score |
| Result | `flock.eval.store`; `Dataset.load` and `ScoringModel.tokenize` read through it; `_pad_batch` on tensors; each task's `stages` in `results.json` (schema 13) |

The decision numbers are provisional: `066.D1` to `066.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

A `decide` run of a 200M checkpoint on one H200 took about 22 minutes, and more than half of that did not depend on the model: reading each task's dataset, tokenizing its requests and building them. Every checkpoint of every run paid it again, though the suite and the tokenizer were the same. Padding each batch in Python lists cost another two minutes. A run should pay the model-free part once per suite and tokenizer, without moving any score.

**Out of scope:** the forward pass; any task, prompt or metric; generation; a store shared between machines or users.

---

## 2. Design decisions

### 066.D1. The store keeps rows and token ids, keyed by their content, and nothing built from code

A key over a task's definition cannot see a change to `to_doc`, `keep` or `expand`: they are functions, and the task hash leaves them out. So the store keeps only what is a pure function of an input that cannot change, and everything else runs from the current code each time:
- **Rows** of a dataset split, keyed by the repo, the revision, the subset, the split and where they are read from (Hugging Face, or the staged root of `FLOCK_EVAL_HUB`). Stored only when the revision is a commit hash. Few-shot examples come from the same rows, so they need no key of their own.
- **Token ids** of one call to `ScoringModel.tokenize`, keyed by the exact texts and the tokenizer's identity: its class, the definition `tokenizer_hash` hashes, `split_special_tokens`, and the versions of `transformers`, `tokenizers` and `sentencepiece`. For a `SentencePieceTokenizer` the key also holds its class's source, since its `__call__` is flock code. A tokenizer whose `tokenizer_hash` is `None` (a Python tokenizer) is never stored.

`add_bos`, the prefix token, the split into context and continuation, the resegmentation check and truncation all run after `tokenize`, from the current code. A changed prompt or few-shot choice changes that task's texts, so it misses and no other task does. Nothing is invalidated by hand, and an entry is found only under the hash of what it was made from.

### 066.D2. On by default, in a private local folder

`$FLOCK_EVAL_STORE`, or `~/.cache/flock/eval-store`; `off` turns it off. On by default, since no entry can be read stale (066.D1). The folder and every entry are owner-only, since token ids of an exam set are the exam's text. A folder that another user owns or can write to is refused: rows are pickles, and a pickle someone else wrote could run code. Nothing is shared between machines, so private sets never leave the one they were read on.

### 066.D3. An entry is whole or absent

Each entry is written to a temporary file in its own folder, flushed to disk, then renamed onto its name. A reader opens final names only, so a crash leaves at most a stray temporary file, and two runs that build one entry write equal bytes and the last rename wins.

### 066.D4. Rows as pickles, ids as arrays

Only pickle gives back the exact objects `datasets` produced (nested lists, `None`, bytes), which the doc hash and `to_doc` read. Token ids are one flat int32 array and its offsets in an `.npz`, read with `allow_pickle=False`.

### 066.D5. Padding on tensors, the same batches

`_pad_batch` places the joined windows into the left-padded batch by a mask built from the lengths, and derives the attention mask, positions, targets and `scored` from the same lengths. A test compares every field with the list-built version on random batches.

### 066.D6. Each task records where its time went

`TaskResult.stages` holds the wall seconds of `load` (rows and docs), `requests` (prompts; none for perplexity), `encode` (tokenizing) and `score` (equal to `seconds`). A task entry gains a field, so `schema_version` is 13; readers accept 8 to 13, the tracker 6 to 13, the app 8 to 13. Padding overlaps the GPU and is not a stage of its own.

---

## 3. Plan

1. `flock.eval.store`, and `Dataset.load` and `ScoringModel.tokenize` through it.
2. `_pad_batch` on tensors.
3. `stages` and schema 13.
4. Tests: a run from the store equals one without it, changed texts, settings or tokenizers miss, a half-written entry is never read, a shared folder is refused.

---

## 4. How it was actually built

**Where the store sits.** `Dataset.load` and `ScoringModel.tokenize` are the only callers. Every other path (few-shot picking, request building, encoding, scoring, the stoop engine's windows) reads what they return, so none of them knows the store exists.

**Measured.** See below; filled from the timing runs.

## 5. Known gaps

- Nothing is ever removed; the store grows by one copy of the rows per pin and one copy of the ids per tokenizer and task text.
- A warm run still hashes every task's texts and builds every request from the current code.
- Rows read at a branch name, and tokenizers with no hash, are read and tokenized every run.
