# 066: loglikelihood windows scored on stoop-eval in place of PyTorch

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-22 |
| Builds on | [023](023-deterministic-scoring.md) (the pinned SDPA kernel), [030](030-bf16-bank.md) (the bank) |
| Keeps | every task, request, prompt, truncation, metric and hash; PyTorch stays the default and the reference |
| Result | `flock.eval.stoop.StoopEngine`; `--engine` and `--engine-keep` on `flock eval run`; a run on the engine names the engine's build as its `attention` |

The decision numbers are provisional: `066.D1` to `066.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

Scoring pads each batch to its longest request and runs a log-softmax over the whole vocabulary for every kept position. stoop's training engine already runs the same Llama shapes as packed documents on fused kernels, and its `stoop-eval` binary scores the windows flock.eval cuts. This stage lets a run score on it, so its speed can be measured, without moving any decision about what is scored out of flock.eval. No number from the engine is trusted until its results sit within PyTorch's own BF16 spread on the same requests; that check lives in stoop.

**Out of scope:** generation, which still needs PyTorch's key-value cache; models other than a local folder in the Hugging Face format; making the engine the default.

---

## 2. Design decisions

### 066.D1. The engine replaces `_logprobs` and nothing else

`loglikelihood` and `rolling_loglikelihood` both funnel into `ScoringModel._logprobs`. With an engine, that function cuts each window exactly as the padded path does (the context's last `max_length + 1` tokens with the continuation) and sends the windows; tokenizing, truncation counts, per-token values and every metric stay in flock.eval. The engine returns what the PyTorch path returns: each request's summed log-probability (FP32), whether it is greedy, and with values the five per-token arrays of `TokenValues`.

### 066.D2. One process, files on disk, one line per request file

`StoopEngine` starts `stoop-eval serve` once per run, holding the model on its GPU, and writes each call's windows to a safetensors request file; the engine answers with a result file and a line on stdout. Files rather than pipes keep a failed call inspectable: `engine_keep` keeps every pair, numbered in order, in a new folder only the user can read. A result of the wrong size, a missing array or a failed line raises.

### 066.D3. An engine run loads no PyTorch copy of the weights

`ScoringModel.from_pretrained(..., engine=...)` loads the tokenizer and starts the engine on the folder, and nothing else: the engine stands in for the model, with the `device`, `dtype` (BF16) and config (`max_position_embeddings`) the scoring model reads. A second copy in PyTorch would only take GPU memory from the engine and time from the run. `ScoringModel.model` raises on an engine run, so no PyTorch path can run under the engine's label, and `generate` raises with it.

### 066.D4. The run records which build scored

`attention` is `stoop-eval@` and the start of the binary's sha256. Two runs with different `attention` never compare, so an engine run never mixes with PyTorch's or with another build's.

### 066.D5. Only what the engine can do is accepted, before the weights load

A local folder only (the engine reads its files, and has no hub client), BF16 only, CUDA only, no generative task. The folder's digest is checked before the engine starts and again after it has read the files, so the run records the weights the engine holds; a change in between closes the engine and raises.

---

## 3. Plan

1. `StoopEngine`, with a fake engine in the tests that scores request files with transformers on the CPU.
2. The engine branch in `_logprobs`, compared against the PyTorch path on the tiny model: summed log-probabilities, greedy flags, truncation counts and every per-token value, for multiple-choice and rolling requests.
3. `EvalConfig.engine`, `engine_keep` and the CLI flags.
4. The engine as the scoring model itself, with no PyTorch copy.

## 4. How it was built

Built as planned. The scoring model keeps one slot for what scores, a PyTorch model or an engine, behind two typed properties: `model` (PyTorch only) and `engine`. Keeping `model`'s type unchanged means no PyTorch path, and none of the tests that read the model directly, has to tell the two apart.
