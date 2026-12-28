# 066: instability monitors on a probe batch

| | |
| --- | --- |
| Status | built |
| Date | 2026-12-22 |
| Builds on | the training package's attention registry (`AttentionInterface`, `attention_fn` on every `GroupedAttentionWithRoPE`) and `Llama32` |
| Keeps | every task, request, hash and score; the Trainer, untouched |
| Result | `flock.eval.health`: `Probe`, `Reading`, `attention_monitors` |

The decision numbers are provisional: `066.D1` to `066.D6` take the next free global numbers after every stage merged before it.

## 1. Goal

A pretraining run can go bad slowly: a lossy attention backward, junk in the data, a rate set too high. The loss curve shows it late. A small set of readings of the model itself, taken every N updates on a fixed batch, warns earlier, and the next Trainer should be able to call them without carrying its own copy. This stage puts those readings in `flock.eval`, typed and tested, so a training loop and an experiment harness read the same numbers with the same code.

**Out of scope:** any change to the Trainer, alarm thresholds, a learned classifier over the readings, fault injection, Mixture-of-Experts router readings.

---

## 2. Design decisions

### 066.D1. The readings run on a fixed probe batch, not on the training forward

A probe call runs its own forward, with no gradient, on a batch of held-out tokens the run never trains on (the caller builds it; 8 rows of 2,048 tokens of the run's own mix was the tested size). A fixed batch makes calls comparable across updates and across runs, and the training loss can hide a data fault that the probe's loss shows: in the pilot, a small run trained with 40 percent junk tokens ended at a training loss below the healthy run's while its probe loss was almost 1 nat higher. The forward calls the decoder directly, so a compiled training model is not retraced.

### 066.D2. Seven kinds of reading, chosen by a pilot

A pilot of 138 small runs (60M and 150M, Muon and AdamW, five kinds of fault, 48 healthy runs) read fourteen kinds. Counted by how many of 58 failing runs each warned before the failure, under the same false-alarm budget (at most 2 of 48 healthy runs), the kept seven are the top seven: attention backward error (36), largest attention logit (33), logit scale (31), update-to-weight ratio (27), parameter RMS (24), probe loss (22) and mean log Z (21). Dropped: residual outlier ratio (14), attention entropy (12), the QK update spectrum (12 and 9), kurtosis (10) and mean logit (8). The QK spectrum also kept 500 updates of query and key weights and was most of a call's cost. The count was made after the fact on one data mix at two small sizes, so it is a pointer; a kind that proves itself later comes back under its own name.

| Reading | Module | Source |
| --- | --- | --- |
| `param_rms` | each parameter | |
| `update_ratio` | each parameter, and `model` over all | update norm over weight norm since the last call |
| `max_logit` | `layers.<i>`, per query head | Wortsman et al. (2309.14322) |
| `logit_scale` | `layers.<i>` | rms(Q) rms(K) with the default scale, 2609.34272 sec. 3.1 |
| `backward_error_q`, `backward_error_k` | `layers.<i>` | the layer kernel's gradient error against FP32 attention, 2609.34272's diagnosis |
| `probe_loss`, `log_z` | `model` | next-token loss; mean log partition function (Wortsman et al. sec. 3.1.2) |

### 066.D3. Attention readings come from the layer's own inputs, through its registered function

During a call each layer's `attention_fn` is swapped for a wrapper that reads the post-RoPE q, k and v, computes FP32 causal attention from them (grouped keys repeated per query head), and then calls the layer's own kernel, so the probe's forward is the model's. The wrappers are put back in a `finally`. No forward hook stays on the model.

### 066.D4. The backward error uses a fixed output gradient

`backward_error_q` is the relative L2 error of the kernel's query gradient, called in BF16, against FP32 attention's, for one output gradient drawn from a generator seeded 0 on the device. A fixed gradient makes two calls on the same weights comparable. It measures the kernel the run trains with, so a lossy backward (the pilot's truncated attention backward) shows up in it directly.

### 066.D5. Readings stay on the device and are named

`measure` returns a list of `Reading(monitor, module, values)` with `values` a tensor on the model's device: one value, or one per query head. The caller makes one copy to the host per call. A `NamedTuple` keeps tuple unpacking working for loops that already read `(monitor, module, values)`.

### 066.D6. The probe only reads

Weights are read detached under `no_grad`; the update ratios compare FP32 copies the probe keeps. A test trains a tiny model with calls between updates and without, and the losses are equal; the kernels are the same objects after a call.

---

## 3. Plan

1. `flock.eval.health`: `attention_monitors` and `Probe`.
2. CPU tests on a tiny `Llama32`: the attention readings against FP32 attention written out, a broken backward caught, batch rows independent, the probe only reading, update ratio and probe loss by hand.
3. On one GPU, the readings on a trained 60M model compared with the pilot's own implementation.

---

## 4. How it was actually built

The pilot's implementation was moved and cut, not rewritten: the operations of every kept reading are the same in the same order, so the numbers match it bit for bit where the kernel is deterministic (section 5). The residual-stream hooks went with the outlier readings, and the weight window with the QK spectrum.

**Measured.** On a trained 60M model (6 layers, 8 x 2,048 probe tokens, one H200), with SDPA's math backend, all readings equal the pilot implementation's bit for bit on two calls; with flash attention 3 the forward readings are equal and the backward errors differ by up to 4e-8 (1e-5 relative). FA3's backward is not deterministic: eight calls of the pilot's own code on the same weights spread over up to 6.5e-6 relative, and in a second check this code's values fell inside that spread for all 24 backward readings. The pilot measured a full call, with the QK spectrum, at 0.3 to 0.6 percent of training time every 100 updates at 150M and 1B shapes; this set is cheaper.

## 5. Known gaps

- The probe needs a `Llama32`-shaped decoder (`model.layers[i].self_attn.attention_fn`, `lm_head`); another class needs the same attributes.
- Thresholds are not here: they are set from healthy runs of the same size and optimizer by the caller.
- FA3's backward is not deterministic, so two calls on the same weights give slightly different backward errors.
- Nothing calls the probe in the Trainer yet; a hook every N updates that can ask for a clean stop is the Trainer's to add.
- The kept set rests on one pilot at 60M and 150M, with faults mostly present from the first update.
