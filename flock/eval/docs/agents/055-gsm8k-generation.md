# 055: GSM8K scored by generation

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-03 |
| Builds on | [`GoldOnlyTask`] and `gsm8k_bpb` (052) |
| Keeps | every other task, its hash, requests and scores; every suite; the results schema |
| Result | `gsm8k`, 1,319 docs, pass@1 over 8 samples as OLMES's `gsm8k::olmo3:n8:v2` |

The decision numbers are provisional: `055.D1` to `055.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

OLMo 3 Base Main scores GSM8K by 8 sampled chain-of-thought solutions per problem and reports pass@1 (OLMES `gsm8k::olmo3:n8:v2`). `flock eval` scored only likelihoods, so larger models could not be compared on the number OLMo 3 reports. This stage adds a generation path for Hugging Face models with a key-value cache, a declarative generative task, and `gsm8k` on it.

**Out of scope:** generation for Flock models, other generative tasks, suites, pass@k above 1, majority voting.

---

## 2. Design decisions

### 055.D1. A generative task is a multiple-choice task with one choice

[`GenerativeTask`] subclasses [`MultipleChoiceTask`], as [`GoldOnlyTask`] does: the doc's single choice holds the prompt as its context and the reference answer as its continuation. Loading, few-shot examples, the prompt text, the hash and the snapshot then come for free, and `gsm8k` reuses `gsm8k_bpb`'s prompt and examples unchanged. The new fields are `sampling` (stops, token cap, temperature, top-p), `samples` and `answer`, the grader. `sampling` and `samples` are in the hash; `answer` is not, as no metric's code is. The hash also covers the docs' ids, since they key the samples' draws (D3), which leaves every other task's hash as it was.

### 055.D2. Decoding is ours, on the model's forward

`ScoringModel.generate` decodes batches of left-padded prompts with the model's own cache, picks the next token on the device (argmax, or top-p then inverse-CDF sampling), and checks stops on the host every 32 steps. Top-p keeps a token while the probability mass before it is below `top_p`, as transformers' and vLLM's samplers do. A row ends at any of the tokenizer's and the generation config's end-of-sequence ids or at a stop string; its text is the text through the token that completed the first stop, cut before the earliest stop in it, and its token count runs through that token, as OLMES's vLLM path counts. Prompts are cut from the left so that the prompt and the cap fit the model, as OLMES does.

`model.generate` from transformers was not used: its batch shape and sampling RNG make a sample depend on the batch, which D3 rules out.

### 055.D3. Each sample owns its random numbers

A sample's seed is a hash of the task's name and sampling settings, the doc's id and prompt, and the sample's index, and its uniform draws, one per step, come from a CPU generator with that seed. A continuation is then the same whatever batch, order or batch size it was decoded in, up to floating-point differences in the logits, and a run with a `limit` draws what the full run draws for its docs. The task hash is not in the key, since it covers every doc scored. OLMES sets no seed, so its samples are not reproducible; ours are on one machine.

### 055.D4. The grader follows OLMES but keeps the sign

`gsm8k_answer` removes thousands separators, takes the last number, then applies OLMES's `regexes_to_ignore` and lowercases, so a sample is right when OLMES's exact match says so. OLMES's pattern `[-+]?\d*\.\d+|\d+` keeps a sign only on decimals, so `-3` reads as `3`; ours, `[-+]?\d*\.\d+|-?\d+`, keeps an integer's minus sign and reads the rest as OLMES does, so `+3` still reads `3`. Two test answers are negative.

### 055.D5. pass@1 and its standard error over docs

Each doc's pass@1 is its share of right samples, the unbiased estimator of Chen et al. 2021 (2107.03374) at k 1, which OLMES's `PassAtK` computes. The task reports the mean over docs and its standard error over docs. `metrics.pass_at_k` implements the general estimator for later tasks.

---

## 3. Plan

1. `Sampling` and `Generation` in `requests.py`; `encode_contexts`, `decode`, `generate` on `ScoringModel`.
2. `GenerativeTask`, `pass_at_k`, the predictions rows and the run path.
3. `gsm8k` and a toy generative task in the snapshot.
4. Compare with OLMES: request strings, the grader on OLMES's generations, greedy FP32 continuations on its HF backend, and sampled BF16 pass@1 on its vLLM backend, on OLMo 2 1B and Qwen3 0.6B base.

---

## 4. How it was actually built

- A Flock model is refused with a `TypeError`, in `evaluate` before any task runs and in `generate`. So is a Hugging Face model whose forward returns no key-value cache, such as RWKV, at its first step.
- A stop that is a special token, such as `<|im_end|>` for a model that doesn't end on it, is matched in the decoded text, which leaves special tokens out, as vLLM matches stops by default. Such a model writes on past that token.
- A batch holds up to `batch_tokens` tokens of prompts and their token caps, longest first, which bounds its key-value cache as `batch_tokens` bounds scoring's memory. A small model decodes faster with a larger `--batch-tokens`.
- The predictions file of a generative task keeps the header of a multiple-choice one; each row holds every sample's text, the answer read from it, whether it is right, its token count and whether it hit the cap. `results.json` is unchanged, so the schema version stays.
- The tiny test Llama now sets its end-of-sequence id to the tokenizer's, since its default `eos_token_id` of 2 is an ordinary token of the test tokenizer and ended rows early.
- Against OLMES on 1,319 test problems: the request strings are identical; our grader reproduces OLMES's verdict on every one of its saved samples except those ending on a negative number; greedy FP32 continuations of OLMo 2 1B are identical on every problem; sampled BF16 pass@1 is 0.3605 against OLMES's 0.3664 on vLLM for OLMo 2 1B and 0.5712 against 0.5722 for Qwen3 0.6B base, each within twice the combined standard error.
