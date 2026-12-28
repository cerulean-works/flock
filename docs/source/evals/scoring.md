# Scoring behavior

This page explains how a request becomes a score, and which settings can move a score. It follows the reference code of [OLMES](https://github.com/allenai/olmes), so numbers can be checked against it.

## Tokenizing a request

A request is a context and a continuation, and its score is the summed log-probability of the continuation's tokens. The boundary between them is drawn the way OLMES draws it:

1. Whitespace at the end of the context moves to the start of the continuation.
2. The context and the continuation are tokenized together. The continuation's tokens are the ones after the context's own tokenization, so a token that spans the boundary counts as continuation.
3. No special tokens are added, unless you set `add_bos` (`--add-bos`): then every non-empty context starts with the beginning-of-sequence (BOS) token, as OLMES does for the models it configures with `add_bos_token`, all of them Gemma. Set it for Gemma models, which score poorly without BOS. An empty context becomes the BOS token, or the end-of-sequence (EOS) token if the tokenizer has no BOS. A whitespace-only context counts as empty once its whitespace has moved. lm-evaluation-harness checks for an empty context before moving whitespace, so this one case differs from it. A context that tokenizes to no tokens, such as a zero-width space under a normalizer that drops it, is treated the same way, because the first continuation token has no logit otherwise. OLMES refuses this case with an assertion, so it differs here too.
4. An input longer than the model's `max_length` loses tokens from the left, so the context is cut and the continuation is scored in full. The results file counts the cuts per task ([Truncation](results#truncation)). `max_length` defaults to the `max_position_embeddings` of the model's text config. For a multimodal checkpoint such as Gemma 4, that is the language model's, and the vision and audio parts load but never run on text.

A continuation with no tokens raises an error, since scoring it as 0 would rank it above every real choice. So does a continuation longer than `max_length` on its own.

A Hugging Face repo with `tokenizer.model` and no `tokenizer.json` at the pinned revision is tokenized by that SentencePiece model directly ([`~eval.tokenizer.SentencePieceTokenizer`]), because `AutoTokenizer` in transformers 5 would convert the model to one that segments text differently. On this path:

- Literal `<s>`, `</s>` or `<unk>` in a text are ordinary text.
- A repo's `add_bos_token` setting is not applied. `add_bos` (`--add-bos`) works as for any tokenizer, with the SentencePiece model's BOS token.
- A request raises an error if adding its continuation changes the context's tokens, since the split above would then score the wrong tokens. [`~eval.run.evaluate`] checks every multiple-choice task's requests before it scores any task. Other tokenizers keep the reference behavior, with no check.

The repo's files decide the path, so no flag changes it. Four related cases fail instead of loading a converted tokenizer:

| Case | What happens |
|---|---|
| A repo has no `tokenizer.json`, and `AutoTokenizer` gives a tokenizer class built on a SentencePiece model under another name, such as `spiece.model` | [`~eval.model.load_tokenizer`] raises `ValueError`. These classes can remap the model's ids. |
| A Flock model's `hf_repo` gives such a tokenizer, `tokenizer.model` included | `get_hf_tokenizer` raises `ValueError`, in training and in scoring. |
| A request to the Hub fails while choosing | [`~eval.model.load_tokenizer`] raises `LocalEntryNotFoundError`, so a failed request can't change the tokenizer. |
| Offline, `tokenizer.model` is cached and the cache doesn't record whether the repo has `tokenizer.json` | [`~eval.model.load_tokenizer`] raises `LocalEntryNotFoundError`, so an interrupted download can't change the tokenizer. Load the model once online to record it. |

## Scoring a whole text

A [`~eval.tasks.PerplexityTask`] scores each doc's text whole with [`~eval.model.ScoringModel.rolling_loglikelihood`], as lm-evaluation-harness's `loglikelihood_rolling` does:

1. The text is tokenized with no special tokens.
2. It is split into windows of at most the task's `window` tokens, and every token is predicted exactly once. The first window predicts the first `window` tokens after one prefix token: BOS, or EOS if the tokenizer has no BOS. Each later window predicts the next `window` tokens from an input of exactly `window` tokens. The last window predicts what is left, and its input reaches back into the previous window.
3. The windows of all texts are batched together like requests, and each text's windows are summed in FP64. Every position of a window is scored, so a batch of windows reaches the full `batch_tokens` times the vocabulary in logits. Lower `batch_tokens` if that doesn't fit beside a training run.

The window belongs to the task, not the model, so every model sees the same context. A model whose `max_length` is below the window raises an error. Nothing is cut, so a perplexity task's truncation is always 0.

OLMES starts the first window from EOS, whatever the tokenizer. That is the same token as BOS for OLMo 2, but not for Llama 3.2.

## Batching and precision

Requests are sorted longest first and packed into batches of at most `batch_tokens` padded tokens ([Command line](commands) gives the default). Rows are left-padded, so every continuation ends at the last position. The model then computes logits only for the continuation positions, never for the few-shot context, which keeps memory at about `batch_tokens` times the vocabulary size.

Log-softmax runs in FP32, whatever the weights' dtype. In FP32, a batched score matches the same request scored alone within 2e-4 nats. In BF16, the default for [`~eval.model.ScoringModel.from_pretrained`], a score depends slightly on which requests share its batch: about 0.05 nats on average and 0.49 at most, measured with OLMo 2 1B on 300 ARC-Easy docs at budgets of 32768 and 512 tokens.

On CUDA, scoring pins PyTorch's scaled dot product attention (SDPA) to its memory-efficient kernel, so two BF16 runs of one model at one flock commit, on the same GPU type and library versions, give byte-equal scores. Left to choose, PyTorch runs cuDNN attention on some padded batches, and those scores move from run to run: up to 0.28 nats on ARC-Easy with OLMo 2 1B. In FP32 PyTorch already picks the efficient kernel, so the pin changes no FP32 score. It doesn't apply on the CPU, which has no such kernel, or to attention other than `sdpa`. There is no option to turn it off: another kernel gives other BF16 numbers, so it would be another instrument. If the kernel can't run a model on CUDA, the run stops with PyTorch's error rather than fall back.

So compare runs only when they used the same:
- `batch_tokens` and `limit`, which decide the batches
- dtype, attention implementation and SDPA kernel, which change BF16 arithmetic
- `max_length`, which decides where long inputs are cut
- `add_bos`, which changes every context

`results.json` records all of them: `limit` with each task, and the rest in its provenance. See [Results files](results#provenance).

## 4-bit formats

`--quant FORMAT` (`EvalConfig.quant`) scores a model as Blackwell's FP4 tensor cores would run it: every linear layer but the output head takes 4-bit weights, and with a `w4a4` format 4-bit inputs too. Embeddings, norms, attention and the output head stay in BF16. The formats are emulated in PyTorch, so a run says nothing about speed, only about the scores such a model would give.

| Format | Weights | Inputs |
| --- | --- | --- |
| `w4_nvfp4` | NVFP4 | BF16 |
| `w4a4_nvfp4` | NVFP4 | NVFP4, one tensor scale per token |
| `w4_flip256` | each 256 x 64 tile E2M1 or E0M3, as a map learned for the model picks | BF16 |

NVFP4 keeps one FP32 scale per tensor, one E4M3 scale per block of 16 values and each value on the E2M1 grid, rounded to the nearest with ties to the even code. `w4_flip256` follows FlipQuant ([arXiv 2611.18769](https://arxiv.org/abs/2611.18769)): before scoring, the run learns which tiles read better on the uniform E0M3 grid, by matching the BF16 model's next-token distribution on 1,024 pinned texts of web mathematics and Python, which adds a few minutes and one backward pass per step. The 256 x 64 tile is the one a GB200 runs at about NVFP4's speed.

Every task and suite of a quantized run is named `<name>@<format>`, such as `tw_text@w4_nvfp4`, and so has its own hash. A comparison with an unquantized run finds no shared names, so a 4-bit score can't stand in for a BF16 one in any table. Weights load in BF16, where every 4-bit value is exact, and a quantized run isn't sharded, logged to the tracker or, for `w4_flip256`, resumed.

## The request store

Before a run scores anything, it reads each task's rows and tokenizes every request. Neither depends on the model, only on the suite and the tokenizer. Set `FLOCK_EVAL_STORE` to a folder, and a run keeps both there: the next run of the same suite with the same tokenizer reads them from the folder instead. Scores don't change: a stored entry holds the same rows and the same token ids the run would have made, so the batches are the same too.

```bash
export FLOCK_EVAL_STORE=~/.cache/flock/eval-store
flock eval run \
  --model allenai/OLMo-2-0425-1B@a1847dff35000b4271fa70afc5db10fd29fedbdf \
  --suite decide --out decide-1
```

Unset or empty, there is no store, and every run reads and tokenizes everything. The folder holds two kinds of entry:
- `rows/`: a dataset split's rows, keyed by the repo, the commit, the subset, the split and the versions of `datasets`, `pyarrow` and `pandas` the run imported. Only rows read from Hugging Face at a commit hash, and found in the cache folder of that commit and subset (`default` when the task names none), are stored. Rows read at a branch name can change, rows `datasets` falls back to when the Hub can't be reached may be another commit's or another subset's, and a copy staged under `FLOCK_EVAL_HUB` can be pulled again under the same path, so all three are read again every time.
- `token_ids/`: the ids of one task's texts, keyed by the texts themselves and by everything the tokenizer's output depends on: its whole definition, its class, `split_special_tokens`, and the versions of `transformers`, `tokenizers` and `sentencepiece`. Change any of them and the entry misses, so it is never read stale. A tokenizer with no fast version has no definition to hash, and a tokenizer class defined outside `transformers` and flock could change its ids with no change to the key, so neither is stored.

Each entry is written to a temporary file and renamed into place, so a run that crashes or two runs that write the same entry never leave half an entry to read. Entries are readable only by you, since they hold the tasks' text, private sets' included. The folder and its two entry folders must be yours and writable only by you: rows are stored as pickles, and a pickle someone else wrote could run their code. Otherwise `flock eval run` stops with a `PermissionError` before the model loads. An entry that isn't yours, or that others can write to, is refused the same way when it is read: delete a store that was ever shared rather than only making it private again. A store path that is, or lies under, a file or a broken link stops the run with a `NotADirectoryError`. An entry that can't be written (a full disk) only logs a warning, and the run goes on without storing it. A folder that can't be created stops the run.

Nothing is ever removed from the store. To clear it, delete the folder. Each task's results show how long it took to load, build its requests, tokenize and score, in `stages` (see [Results files](results)).

## Metrics on the device

Scores stay on the GPU while a task runs. The metrics are tensor operations over every doc's choices at once, and nothing is copied to the host until the task's means are computed. [Metrics](metrics) defines each one.
