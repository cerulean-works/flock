# 067: a model can be scored in an emulated 4-bit format, under names of its own

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-22 |
| Builds on | [030](030-bf16-bank.md) (the bank's settings), [066](066-request-cache.md) (the request store) |
| Keeps | every unquantized task, request, hash, batch and score |
| Result | `flock.eval.quant` (formats, `QuantizedLinear`, `quantize_model`), `flock.eval.flips` (the learned tile map); `EvalConfig.quant` and `flock eval run --quant` |

The decision numbers are provisional: `067.D1` to `067.D5` take the next free global numbers after every stage merged before it.

## 1. Goal

Blackwell's tensor cores multiply 4-bit block-scaled operands natively. A screen of many training runs needs the order between them, not each run's BF16 score, so if a 4-bit forward pass keeps that order, a screen could score in 4 bits and keep BF16 for confirmations. Whether it does is measured on scores, so flock.eval has to score a model as a 4-bit GEMM would, with every task, request and metric unchanged, and without any chance that a 4-bit score is read as a BF16 one.

**Out of scope:** native FP4 kernels and any speed claim (the formats are emulated); quantizing attention, embeddings or the output head; a format for Flock models (export them first); sharded quantized runs.

---

## 2. Design decisions

### 067.D1. A format is part of the task's name, so its results never meet an unquantized run's

With `quant`, `_plan` copies every task and suite with the name `<name>@<format>` (one copy per definition, so a member two suites share stays one task). The name is in the task hash, so the hash moves too, and the predictions files carry it. `flock eval compare` and every table join on names and hashes, so a 4-bit run against a BF16 run finds nothing to compare rather than a silent mix (one instrument). A provenance field would have needed a schema bump and every reader to check it; a name is checked by everything already.

### 067.D2. The formats are the paper's, checked bit for bit against their definition

NVFP4 as NVIDIA's recipe and arXiv 2611.18769's appendix A.2 state it: one FP32 tensor scale `amax / (6 x 448)` (per token for inputs), 16-element blocks with an E4M3 scale `max|v| / 6` clipped to `[2^-9, 448]`, each value the nearest E2M1 value, saturating at 6. Ties go to the even code, as the hardware's round-to-nearest-even conversion does; the paper does not say. FourOverSix also tries `max|v| / 4` and keeps it where the block's squared error is strictly lower. E0M3 is the uniform grid 0 to 7 with block scale `max|v| / 7` and the same tensor scale. The test builds E4M3 from its bit layout and rounds element by element in Python, and the vectorized code must match it to the last bit.

### 067.D3. The emulated GEMM rounds once, as the hardware does

`QuantizedLinear` keeps each weight as its grid value times its block scale, which has at most 7 significant bits and so is exact in BF16, and the FP32 tensor scale apart. On CUDA it multiplies BF16 operands into FP32 sums (`torch.mm(..., out_dtype=torch.float32)`), applies the tensor scales and rounds to the input's dtype once. The CPU has no such kernel; there it multiplies in FP32, where these products are exact, which rounds the same way once. Every linear layer but the output head is quantized; embeddings, norms, attention and the head stay BF16, as in the paper's appendix A.1. A layer with a bias, or with inputs that are not whole 64-wide MMA operands, is refused.

### 067.D4. The tile map is learned inside the run, from pinned public text

`w4_flip256` follows FlipQuant: each 256 x 64 weight tile is E2M1 with FourOverSix or E0M3, as a binary map learned by straight-through Adam on the tile gradients of a bucketed KL divergence to the unquantized model (the paper's algorithm 1 with table C.1's settings: 1,024 sequences of 512 tokens, half OpenWebMath and half codeparrot-clean from one pinned file each, top 1,000 teacher tokens plus a tail bucket, step size 0.02, 5 epochs of 128 steps of 8, seed 0). The map is a function of the weights and the format's name, so it is learned at the start of the run rather than stored, and its digest and flipped share are logged at INFO. Inputs stay BF16 during calibration, as they are scored; the paper calibrates W4A4. Calibration runs the math SDPA kernel, so its backward pass is deterministic. 256 x 64 is the tile a GB200 runs at about NVFP4's speed (1.7 percent more GEMM time; 374 percent at 16 x 64, the paper's figure 3b).

### 067.D5. A quantized run loads BF16 weights, is not sharded and is not logged to the tracker

Every 4-bit value is exact in BF16, and an FP32 load would only change the rounding of what is not quantized. `merge_shards` plans the run's names again without the format, so a quantized shard is refused at `EvalConfig` rather than at the merge. The tracker's run notes say the dtype and look up each suite's description by name, and the leaderboard finds tiers by the name's prefix: a 4-bit run would read there as a BF16 one, so both `EvalConfig` and `log_to_tracker` refuse it. A `w4_flip256` run is not resumed either, since the process that resumes it learns its tile map again and nothing proves it the same.

---

## 3. Plan

1. `quant.py`: grids, `quantize`, `QuantizedLinear`, `Format` and `FORMATS`, `quantize_model`.
2. `flips.py`: calibration text, teacher, candidates, the latent map and its Adam steps.
3. `EvalConfig.quant`, the renaming in `_plan`, `--quant` on the command line, `Quant` in `defaults.py`.
4. Tests on tiny random Llamas: the formats against a scalar reference, ties, the layer against a float64 product, the swap, the renamed run, the map's tiles and its repeat.

## 4. How it was actually built

As planned. `mm` with `out_dtype` exists only on CUDA, which is why the CPU path multiplies in FP32. The test model has 64-wide layers, since the shared tiny model's 32 inputs are not a whole operand. The calibration text's files are read with `hf_hub_download` and pyarrow or gzip, without `datasets`, since only their first rows are needed.

Three guards came from review: the tracker refusal and the `w4_flip256` resume refusal of 067.D5, and `quantize_model` refusing a network with no linear layer but its head, which would otherwise score BF16 under 4-bit names. A sampled generative task keys its draws by the task's name without `@<format>`, so a 4-bit run draws what the BF16 run draws and the two differ only by the model.

## 5. Known gaps

- No speed: the formats are emulated, and a native pass needs block-scaled FP4 GEMM kernels with per-token input quantization (and, for `w4_flip256`, a per-tile format tag).
- The tile map is learned again by every run of a model, a few minutes on one GPU.
- Generation works through the same layers but is untested in a quantized run.
- The tile map's digest is only logged, at INFO, which the CLI does not show by default; nothing in `results.json` names the map a `w4_flip256` score came from.
- `w4_flip256` reads its calibration files with `hf_hub_download`, outside `FLOCK_EVAL_HUB`'s staging check, so an offline run fails after the model loads unless the two files are in the Hugging Face cache.
- Weights are quantized from their BF16 load. An FP32 checkpoint is rounded to BF16 first, so its 4-bit codes can differ from a direct NVFP4 export of the FP32 weights; they are the 4-bit form of the model a BF16 run scores.
- A Mixture-of-Experts model with fused expert weights (a 3-D parameter) is refused rather than quantized; any other weight outside an `nn.Linear` stays in BF16 as the embeddings do.
- `w4_flip256` calibration keeps both candidates of every layer in FP32, about 16 bytes a weight on the GPU: fine at the hundreds of millions of parameters it was built for, out of memory near 7B on an 80 GB GPU.
