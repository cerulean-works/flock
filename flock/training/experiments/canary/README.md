# canary-11w4

Llama 3.2 1B trained from scratch for 200 tokens per parameter (≈247B tokens, 235,713 steps of ~1M
tokens) on 16 GB200 GPUs. The run finished on 2026-11-28 after 39 h 04 m.

| Item | Value |
| --- | --- |
| Entry point | `train_llama32.py` (all config baked in, no CLI) |
| Launcher | `train_llama32.sbatch`, with its environment in `train_llama32.env.sh` |
| Checkpoints | `/work/u4982363/canary/11w4` |
| Hub | org `cerulean-labs`, project `canary`, model `canary-11w4`, versions tagged `checkpoint-<step>` |
| W&B | project `canary`, run `canary-11w4` |

## Launch

From the repository root:

```bash
sbatch flock/training/experiments/canary/train_llama32.sbatch
```

- **Resources:** 4 nodes × 4 GB200 on the hidden `gb200_72gpu` partition, with every CPU and all memory on each node. The partition rejects `--exclusive`, so the script requests `--cpus-per-task=136 --mem=0` instead. Without that, Slurm gives the job one CPU per node and the data loader starves. `srun` is also passed `--cpus-per-task`, because it doesn't inherit it from `sbatch`.
- **Process limits:** `srun --propagate=NONE` stops the login node's 2048-process limit from being copied onto the job. The script also raises `ulimit -n` to 65535.
- **Restarts:** the script resumes from the newest checkpoint in the output dir by itself, and continues the same W&B run. `--requeue` and up to 3 relaunches inside the allocation cover node failures.
- **Finishing:** a completed run writes `DONE` to the output dir, and any later launch exits at once.
- **Environment:** the GB200 settings in `train_llama32.env.sh` come from the trainer end-to-end validation:
  - `ATEN_CPU_CAPABILITY=default`
  - `NCCL_IB_HCA=mlx5_0,mlx5_1,mlx5_4,mlx5_5`
  - FA4's kernel cache on a shared directory
  - an aarch64 venv at `~/experiments/.venvs/canary-11w4-gb200`, built by `uv sync` on the first launch

## Model and data

| Setting | Value |
| --- | --- |
| Architecture | `LLAMA32_1B_CONFIG`, tied embeddings, N = 1,235,814,400 parameters |
| Tokenizer | Llama 3 (128,256 vocab) |
| Dataset | `/work/harrychang08/pilot-mixes/mix-llama400b-tc10-nohplt-x250-seed0-253`, Lance version 1, `text` column |
| Dataset size | 455.4M rows; ~352B tokens by `consumed` (~303B English, ~48B Traditional Chinese) |
| Document length | Truncated at 4,096 tokens; longer documents are not split |
| Packing | Documents in shuffled order are packed into one row of up to 65,536 tokens per GPU per step, with `cu_seq_lens` for per-document attention and positions |
| Tokens per step | 16 × 65,536 = 1,048,576 at most; a step falls slightly short when the next document doesn't fit |
| Total | 200 × N = 247.16B tokens, about 70% of one pass |
| Precision | BF16 autocast with FP32 master weights, `torch.compile`, FlashAttention |

## Optimizer

Muon trains the hidden 2D matrices. An AdamW companion trains the tied embedding and the RMSNorm
gains. Following OLMo 2, weight decay is 0.1 on everything except the embedding.

| Parameters | Optimizer | Peak LR | Weight decay | Other |
| --- | --- | --- | --- | --- |
| Attention and MLP matrices | Muon | 6e-3 | 0.1 | momentum 0.95, Nesterov, `adjust_lr_fn="original"` |
| Tied embedding / lm_head | AdamW | 3e-3 | 0 | betas (0.9, 0.99), eps 1e-8 |
| RMSNorm gains | AdamW | 3e-3 | 0.1 | betas (0.9, 0.99), eps 1e-8 |

Gradients are clipped at a global norm of 1.0, and the seed is 42.

## Learning-rate schedule

The schedule is warmup-stable-decay. Both optimizers share the same multiplier.

| Phase | Steps | LR multiplier |
| --- | --- | --- |
| Warmup | 0 → 1,179 (1 token per parameter) | linear 0 → 1 |
| Stable | 1,179 → 212,141 | 1.0 |
| Cooldown | 212,141 → 235,713 (final 10%) | 1-sqrt from 1.0 to 0.01 |

The cooldown follows [Hägele et al., 2024](https://arxiv.org/abs/2405.18392):
`η(x) = η_peak · [0.01 + 0.99 · (1 − √x)]`, where `x` goes from 0 to 1 over the cooldown.
All step counts are computed in the script from the counted N, as follows:

- `max_steps = round(200 N / 1,048,576)`
- `warmup = round(N / 1,048,576)`
- `cooldown_start = floor(0.9 · max_steps)`

## Checkpoints, evals and logging

- **Checkpoints:** saved every 11,785 steps (5% of the run), 20 in total plus the final step, with no retention limit.
- **Hub uploads:** each checkpoint is uploaded to the hub in the background.
- **Evals:** each save is followed by `fineweb_en` and `fineweb_zh_hant` bits per byte (limit 500, 16,384 batch tokens). These run inside the trainer, so they are not comparable with a standalone `flock eval run`.
- **W&B:** the run ID is saved in `wandb_run_id.json` in the output dir and in each checkpoint's `flock.json`. A resumed job continues the same run with `resume="allow"`.

## Results

| Metric | Start of cooldown (step 212,130) | Final (step 235,713) |
| --- | --- | --- |
| Train loss | 2.66 | 2.392 |
| fineweb_en, bits per byte | 0.750 | 0.675 |
| fineweb_zh_hant, bits per byte | 1.206 | 1.054 |

Speed held at about 0.59 s per step, ~110k tokens/s per GPU, with data wait under 0.5% of step time.
### Bank eval of the final checkpoint

The final checkpoint was scored with the bank suite on 2026-11-29:
- **Checkpoint:** `flock:canary:canary-11w4@checkpoint-235713`, which is version `@19`.
- **Setup:** flock `f31e7a70`, one H200, BF16, `--batch-tokens 16384`, full splits, no BOS.
- **Comparability:** all task and suite hashes match the bank's Llama 3.2 1B run. Reference rows come from the Flock project `cerulean-labs/bank-evals`, at flock `1ff03d3`.

| Accuracy (%), higher is better | MMLU | CMMLU | C-Eval | TMMLU+ | TW exams | Basic skills | Easy QA | Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **canary-11w4** | 35.5 | 30.7 | 29.6 | 26.4 | 28.2 | 75.3 | 56.0 | **40.2** |
| Llama 3.2 1B | 38.3 | 30.9 | 30.1 | 25.1 | 28.3 | 74.5 | 57.4 | 40.7 |
| OLMo 2 1B | 40.4 | 28.0 | 27.3 | 24.0 | 27.7 | 71.8 | 59.7 | 39.8 |

| Bits per byte, lower is better | TW text | Paloma | Code | Math | MT-MBPP | Avg |
| --- | --- | --- | --- | --- | --- | --- |
| **canary-11w4** | 1.034 | 0.865 | 0.498 | 0.521 | 0.455 | **0.674** |
| Llama 3.2 1B | 1.245 | 0.784 | 0.436 | 0.552 | 0.374 | 0.678 |
| OLMo 2 1B | 1.688 | 0.818 | 0.575 | 0.516 | 0.478 | 0.815 |

Other bits-per-byte scores: `fineweb_en` 0.664, `fineweb_zh_hant` 1.110, `fineweb_zh_hans` 1.252 and `fineweb_edu` 0.676.

- **Files:** results are in `/work/u4982363/canary/11w4/evals/bank-ckpt235713/results.json`.
- **Logged:** in the private Flock project `model-evals`, as run `sen4v9fe`.

The columns match the Bank Evals Leaderboard's export:
- **Easy QA** is `base_easy:qa_rc`.
- **Code** and **Math** are `base_easy:code_bpb` and `base_easy:math_bpb`.
- **Paloma** is the unweighted mean of its 9 sources.

Two caveats on comparing these numbers:
- **Attention:** this run scored with FlashAttention 4, which the checkpoint config sets, while the bank used SDPA. On `fineweb_en` the two differ by 2e-6 bits per byte. Even so, `flock eval compare` will refuse to compare this run with the bank's.
- **Flock versus Hugging Face:** the Flock and Hugging Face model classes have not been checked against each other for Llama 3.2.

## MCQA decay: canary-11w4-mcqa

`decay_mcqa.py` and `decay_mcqa.sbatch` continue the final checkpoint for one pass over a
multiple-choice QA mix. The weights and the optimizer state carry over through
`Trainer.train(init_from_checkpoint=...)`; the step count, schedule, data order and W&B run
start over.

| Item | Value |
| --- | --- |
| Init | `/work/u4982363/canary/11w4/checkpoint-235713` (`canary:canary-11w4@19`) |
| Dataset | `/work/harrychang08/pilot-mixes/mcqa-decay-v1`, Lance version 1, 232,481 rows, `text` column |
| Batch | 4 GB200 × 32,768 packed tokens = 131,072 per step |
| Length | 332 steps, one pass: the busiest ranks (1 and 3) need 332 batches, ranks 0 and 2 need 330 and run empty for the last two |
| LR | Muon 6e-5/√8 = 2.1213e-5, AdamW 3e-5/√8 = 1.0607e-5: the main run's final rates scaled for the 8× smaller batch |
| Schedule | 1-sqrt from 1.0 to 0 over the whole run, no warmup |
| Output | `/work/u4982363/canary/11w4-mcqa`, one save at step 332 |
| Hub | `canary:canary-11w4-mcqa@1`, primary |
| W&B | project `canary`, run `canary-11w4-mcqa` (`m3jg1410`) |

- **Contamination:** before launch, the mix was checked against every multiple-choice eval task
  flock registers (305 staged, all `tc_edu` tasks unstaged). There were no native-id matches.
  The only question-text matches were generic stems such as "What does the man mean?" (DREAM and
  RACE against `tw_mock_exams_english`), and none of them shared two answer choices or a passage
  with the eval item.
- **Run:** job 882592 on 2026-11-29 took 10 min 11 s, including 3 min of compilation and a 4.5 min
  final evaluation and upload. Steps took 0.30 s, with data wait under 0.2%.
- **Loss:** 2.52 over the first 10 steps, then about 2.25 from step 200 on.

Bank eval of `canary:canary-11w4-mcqa@1`, with the same command as the main run's at flock
`428dd9b7`. Every task hash matches the main run's eval.

| Accuracy (%) | MMLU | CMMLU | C-Eval | TMMLU+ | TW exams | Basic skills | Easy QA | Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| canary-11w4 | 35.5 | 30.7 | 29.6 | 26.4 | 28.2 | 75.3 | 56.0 | 40.2 |
| **canary-11w4-mcqa** | 35.1 | 30.7 | 29.3 | 26.4 | 28.2 | 75.3 | 55.7 | **40.1** |

| Bits per byte | TW text | Paloma | Code | Math | MT-MBPP | Avg |
| --- | --- | --- | --- | --- | --- | --- |
| canary-11w4 | 1.034 | 0.865 | 0.498 | 0.521 | 0.455 | 0.674 |
| **canary-11w4-mcqa** | 1.040 | 0.869 | 0.493 | 0.524 | 0.456 | **0.676** |

Results are in `/work/u4982363/canary/11w4-mcqa/evals/bank-final/results.json`, logged to
`model-evals` as run `p2xmfg57`.

## MCQA decay at 10x LR for two epochs: canary-11w4-mcqa-lr10x-2ep

`decay_mcqa_lr10x_2ep.py` is the same decay from the same main-run checkpoint, with 10x the
starting rates (Muon 2.1213e-4, AdamW 1.0607e-4) and two epochs, the second reshuffled with
seed 43 (`epochs=2`). A dry run of the sampler gives 663 steps: ranks 0-3 need 662, 661, 660
and 663 batches, and reach epoch 2 in step 330 (ranks 0 and 2) or 332 (ranks 1 and 3).

- **Run:** job 882850 on 2026-11-29, 11 min. Stable: the loss went from 2.40 (steps 1-10) to 2.17
  at step 50, 1.84 at step 330, then dropped to 1.72 once epoch 2 began, and ended at 1.56.
  Grad norm settled at 1.1-2.0.
- **Forgetting:** in-trainer bits per byte rose to 0.732 (`fineweb_en`) and 1.186 (`fineweb_zh_hant`),
  against 0.678 and 1.060 for the 1x run.
- **Hub and W&B:** `canary:canary-11w4-mcqa-lr10x-2ep@1` (primary); W&B run `dj3kub0b`.

| Accuracy (%) | MMLU | CMMLU | C-Eval | TMMLU+ | TW exams | Basic skills | Easy QA | Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| canary-11w4 | 35.5 | 30.7 | 29.6 | 26.4 | 28.2 | 75.3 | 56.0 | 40.2 |
| canary-11w4-mcqa | 35.1 | 30.7 | 29.3 | 26.4 | 28.2 | 75.3 | 55.7 | 40.1 |
| **canary-11w4-mcqa-lr10x-2ep** | 36.1 | 30.2 | 29.8 | 27.1 | 29.1 | 73.4 | 55.9 | **40.2** |

| Bits per byte | TW text | Paloma | Code | Math | MT-MBPP | Avg |
| --- | --- | --- | --- | --- | --- | --- |
| canary-11w4 | 1.034 | 0.865 | 0.498 | 0.521 | 0.455 | 0.674 |
| canary-11w4-mcqa | 1.040 | 0.869 | 0.493 | 0.524 | 0.456 | 0.676 |
| **canary-11w4-mcqa-lr10x-2ep** | 1.159 | 0.935 | 0.603 | 0.665 | 0.559 | **0.784** |

Bank eval at flock `428dd9b7`, task hashes equal to the main run's; results in
`/work/u4982363/canary/11w4-mcqa-lr10x-2ep/evals/bank-final/results.json`, `model-evals` run `p70s3q4x`.

## Code changes on this branch

| Commit | Change |
| --- | --- |
| `7cbba70e` | Weight decay 0.1 for AdamW and Muon; the embedding goes to the AdamW companion with weight decay 0 |
| `f8a68daf` | 1-sqrt learning-rate interpolation |
| `190a10fe` | Token-budget packing for `SafeLanceDataset` text rows |
| `df57a487` | The W&B run continues when training resumes |
| `bccfb191` | `train_llama32.py`, env file and sbatch |
| `fe3302b5` | The sbatch requests all 136 CPUs per node |
| `78b565be` | `Trainer.train(init_from_checkpoint=...)` |
| `818cd6e2` | `decay_mcqa.py` and its sbatch |
| `b2cd1402` | Multi-epoch packing (`epochs`) |
| `40c99577` | `decay_mcqa_lr10x_2ep.py` and its sbatch |

## Known issues

- **Two hub uploads stalled during training:** the checkpoints at steps 94,280 and 200,345.
  - Each upload hung for about 2 h on its two largest files, then failed with S3 error 499 when the next save started.
  - Training continued, and both checkpoints were complete on disk.
  - Both were resumed after the run with `flock models uploads resume <id>` in a Slurm job, finishing in about 35 s each.
  - They are now hub versions `@20` (`checkpoint-94280`) and `@21` (`checkpoint-200345`).
  - The cause of the stall in the multipart upload path has not been found.
- **No save on SIGTERM:** a lost node costs up to one save interval, about 1.9 h.
- **Changed AdamW defaults:** AdamW now defaults to weight decay 0.1 with no decay on embeddings. That changes the proxy and scaffold recipes, and their older checkpoints won't resume.
- **First launch cancelled:** the first launch, job 866991, ran with one CPU per node and was cancelled. It left an empty W&B run named `canary-11w4`.
