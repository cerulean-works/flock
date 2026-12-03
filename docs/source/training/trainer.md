# Train with Flock

`Trainer` pretrains a causal language model on a Lance text dataset, on one GPU or across many. This page shows you how to launch a run with the settings Cerulean recommends, check that it's healthy, and resume it after a failure. The [Training API](python-api) lists every field, default and method.

## How a run works

A run is one shuffled pass over the dataset, or its first `max_steps` updates. Each batch produces one optimizer update, with no gradient accumulation:

1. The collator tokenizes each row's text, truncates it to the tokenizer's `model_max_length` and shifts it into next-token targets.
2. By default, it [packs](#pack-sequences) the batch's documents end to end in one row, keeping attention and positions inside each document.
3. The model runs under BF16 autocast while its weights stay in FP32.
4. The loss is cross-entropy over the valid targets, plus a small [z-loss](python-api#configuration) that keeps the output logits from drifting large.
5. The trainer clips the gradient norm, steps the optimizer and advances the learning-rate schedule.

With several processes, every rank holds a full copy of the model and DDP averages the gradients. Rank zero logs to W&B, runs validation and writes checkpoints.

## Try a local run

This example trains a tiny model on three local rows, saves two checkpoints and resumes the latest one. It needs the [installed workspace](../installation) but no sign-in, GPU or download, so you can check your environment with it before launching a real run.

```python runnable:local-training
from pathlib import Path
from tempfile import TemporaryDirectory

import lance
import pyarrow as pa
import torch
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import TokenizersBackend

from flock.training import AdamWConfig, LRSchedulerConfig, LRScheduleSegment, Trainer, TrainerConfig
from flock.training import DatasetConfig, Olmo2Config, get_dataset
from flock.training.core.models import Olmo2


def main() -> None:
    backend = Tokenizer(
        models.WordLevel({"[UNK]": 0, "[PAD]": 1, "a": 2, "b": 3, "c": 4}, unk_token="[UNK]")
    )
    backend.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer = TokenizersBackend(
        tokenizer_object=backend,
        unk_token="[UNK]",
        pad_token="[PAD]",
        padding_side="left",
        model_max_length=16,
    )
    model_config = Olmo2Config(
        vocab_size=5,
        hidden_size=16,
        intermediate_size=32,
        num_hidden_layers=1,
        num_attention_heads=2,
        num_key_value_heads=2,
        max_position_embeddings=16,
    )
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        uri = str(root / "text.lance")
        lance.write_dataset(pa.table({"text": ["a b c", "b c", "c a b"]}), uri)
        dataset = get_dataset(DatasetConfig(uri=uri, version=1))
        config = TrainerConfig(
            run_name="local-example",
            input_column="text",
            batch_size=2,
            # SDPA can't keep packed documents apart, so pad instead.
            pack_sequences=False,
            optimizer_config=AdamWConfig(lr=1e-3, betas=(0.9, 0.95)),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[
                    LRScheduleSegment(
                        start=0, end=1.0, start_ratio=1, end_ratio=0.1, interpolation="cosine"
                    ),
                ]
            ),
            dataloader_num_workers=0,
            dataloader_prefetch_factor=None,
            wandb_project="local-example",
            wandb_mode="disabled",
            model_dtype=torch.float32,
            output_dir=str(root / "checkpoints"),
            save_steps=1,
        )
        trainer = Trainer(
            config=config, model=Olmo2(model_config), tokenizer=tokenizer, dataset=dataset
        )
        try:
            trainer.train()
            assert int(trainer.state.step.item()) == 2  # doc-builder: hide
            print(f"Completed {int(trainer.state.step.item())} updates")
        finally:
            if trainer.run is not None:
                trainer.run.finish()
        resumed = Trainer(
            config=config, model=Olmo2(model_config), tokenizer=tokenizer, dataset=dataset
        )
        try:
            resumed.train(resume_from_checkpoint=True)
            assert int(resumed.state.step.item()) == 2  # doc-builder: hide
            print(f"Restored {int(resumed.state.step.item())} updates")
        finally:
            if resumed.run is not None:
                resumed.run.finish()


main()
```

Both lines report `2` updates: the three rows make one full batch and one partial batch. The resumed pass is already complete, so it performs no further updates. The example trains in FP32 because BF16 autocast isn't supported on most CPUs. PyTorch warns that FP32 autocast is unsupported and turns it off, which is expected.

## Launch a pretraining run[[launch-distributed-training]]

This section launches a Llama 3.2 1B model from scratch with the [recommended settings](#recommended-settings). They come from `canary-11w4`, a run that trained this architecture for 200 tokens per parameter on 16 GB200 GPUs and matched Meta's Llama 3.2 1B on Cerulean's bank evals: 40.2% average accuracy against 40.7%.

### Before you start

You need:

- **GPUs** with FlashAttention support: Hopper (H100, H200) or Blackwell data center GPUs (B200, B300, GB200). Each GPU holds a full copy of the model, its gradients and its optimizer state.
- **The workspace** [installed](../installation) on every host, with the default `gpu` dependency group, which brings in the FlashAttention kernels.
- **A sign-in** on every host. Run `uv run flock login` and accept the SDK setup, so W&B logs to [Cerulean's dashboard](https://flock.cerulean.works). For a batch job, [authenticate the job](../cli/authenticate-jobs) instead.
- **Access** to the Llama 3.2 tokenizer on Hugging Face (`meta-llama/Llama-3.2-1B`), and to the dataset. `get_dataset` sets up read-only S3 credentials for `cerulean-labs` by itself.
- **A shared output directory** for a multi-host run: rank zero writes checkpoints there, and every rank reads them on resume.

### Write the training script

Save this as `train.py`. It derives the run's length, warmup and save interval from the model's parameter count and the number of tokens in each update, so you can change the model or the cluster size without redoing the arithmetic.

```python
import math
from dataclasses import replace

import torch

from flock.training import (
    AdamWConfig,
    DatasetConfig,
    LRSchedulerConfig,
    LRScheduleSegment,
    MuonConfig,
    Trainer,
    TrainerConfig,
    get_dataset,
)
from flock.training.core.distributed import distributed_run
from flock.training.core.models import LLAMA32_1B_CONFIG, Llama32

RUN_NAME = "llama32-1b-pretrain"
OUTPUT_DIR = "/shared/checkpoints/llama32-1b-pretrain"
DATASET = DatasetConfig(uri="s3://flock-datasets/finepdfs", version=1)

# Use FlashAttention-4 on Blackwell, or "flash_attention_3" on Hopper.
MODEL_CONFIG = replace(LLAMA32_1B_CONFIG, attn_implementation="flash_attention_4")
SEQUENCE_LENGTH = 4096  # Each document is truncated to this many tokens.

TOKENS_PER_PARAMETER = 200
TOKENS_PER_UPDATE = 2**20  # about 1M tokens across all ranks
MEAN_DOCUMENT_TOKENS = 770  # Measure this on your dataset.


def main() -> None:
    with distributed_run() as runtime:
        model = Llama32(MODEL_CONFIG)
        tokenizer = model.get_hf_tokenizer()
        assert tokenizer is not None
        tokenizer.model_max_length = SEQUENCE_LENGTH

        parameters = sum(parameter.numel() for parameter in model.parameters())
        max_steps = round(TOKENS_PER_PARAMETER * parameters / TOKENS_PER_UPDATE)
        warmup_steps = round(parameters / TOKENS_PER_UPDATE)  # one token per parameter
        tokens_per_rank = TOKENS_PER_UPDATE // runtime.world_size

        config = TrainerConfig(
            run_name=RUN_NAME,
            input_column="text",
            batch_size=round(tokens_per_rank / MEAN_DOCUMENT_TOKENS),
            max_steps=max_steps,
            optimizer_config=MuonConfig(
                lr=6e-3,
                momentum=0.95,
                weight_decay=0.1,
                embedding_weight_decay=0.0,
                companion_optimizer_config=AdamWConfig(
                    lr=3e-3, betas=(0.9, 0.99), weight_decay=0.1
                ),
            ),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[
                    LRScheduleSegment(start=0, end=warmup_steps, start_ratio=0, end_ratio=1),
                    LRScheduleSegment(start=warmup_steps, end=0.9, start_ratio=1, end_ratio=1),
                    LRScheduleSegment(
                        start=0.9, end=1.0, start_ratio=1, end_ratio=0.01, interpolation="1-sqrt"
                    ),
                ]
            ),
            dataloader_num_workers=8,
            dataloader_prefetch_factor=4,
            validation_tasks=["fineweb_en", "fineweb_zh_hant"],
            validation_steps=max_steps // 20,
            validation_limit=500,
            validation_batch_tokens=16384,
            wandb_project="pretrain",
            output_dir=OUTPUT_DIR,
            save_steps=max_steps // 20,
            save_to_hub_repo="pretrain:llama32-1b",
            torch_compile=True,
        )
        trainer = Trainer(
            config=config,
            model=model,
            tokenizer=tokenizer,
            dataset=get_dataset(DATASET),
            runtime=runtime,
        )
        try:
            trainer.train()
        finally:
            if trainer.run is not None:
                trainer.run.finish()


if __name__ == "__main__":
    main()
```

A few things in this script aren't obvious:

- **The `__main__` guard is required.** Loader workers start with `spawn`, which imports the script again in each worker.
- **Every rank builds the trainer and calls `train()`.** `distributed_run()` reads `RANK`, `LOCAL_RANK` and `WORLD_SIZE` from `torchrun`, picks each rank's GPU and sets up NCCL. Without `torchrun`, it runs as a single process.
- **`tokenizer.model_max_length` must be set.** Llama 3.2 accepts 131,072 positions, and the tokenizer inherits that limit, so without it a long document fills the whole packed row.
- **`batch_size` counts documents, not tokens.** A packed row holds `batch_size` whole documents, so the number of tokens in an update follows their lengths. See [Size each update](#size-each-update).
- **The W&B run isn't named after `run_name`.** `run_name` names the default checkpoint folder and the evaluation labels. W&B picks the run's name.

### Start it on one host

On a host with four GPUs, start one process per GPU:

```bash
uv run torchrun --standalone --nproc-per-node=4 train.py
```

Set `--nproc-per-node` to the number of GPUs you want to use.

### Start it across hosts

Run the same script on every host, with the same configuration. Each host needs to reach the first one at the chosen address and port. For two hosts with four GPUs each, replace `10.0.0.10` with the first host's address, then run this on the first host:

```bash
uv run torchrun --nnodes=2 --nproc-per-node=4 --node-rank=0 --master-addr=10.0.0.10 --master-port=29500 train.py
```

And this on the second:

```bash
uv run torchrun --nnodes=2 --nproc-per-node=4 --node-rank=1 --master-addr=10.0.0.10 --master-port=29500 train.py
```

This creates eight ranks. The script divides `TOKENS_PER_UPDATE` between them, so the global batch stays the same size.

### Start it with Slurm

On a Slurm cluster, start one task per node and let `torchrun` start one process per GPU. This `train.sbatch` follows the launcher `canary-11w4` used on four GB200 nodes:

```bash
#!/bin/bash
#SBATCH --job-name=llama32-1b-pretrain
#SBATCH --nodes=4
#SBATCH --ntasks-per-node=1
#SBATCH --gpus-per-node=4
#SBATCH --cpus-per-task=136
#SBATCH --mem=0
#SBATCH --requeue
#SBATCH --open-mode=append
set -euo pipefail

FIRST=$(scontrol show hostnames "$SLURM_JOB_NODELIST" | head -n 1)
# Build the environment once, before every node imports it.
uv sync --locked

srun --propagate=NONE --cpu-bind=none --cpus-per-task="$SLURM_CPUS_PER_TASK" --kill-on-bad-exit=1 \
    bash -c "
source train.env.sh
exec uv run --no-sync torchrun --nnodes=$SLURM_JOB_NUM_NODES --nproc-per-node=4 \
    --node-rank=\$SLURM_PROCID --master-addr=$FIRST --master-port=29511 train.py"
```

Each setting avoids a failure `canary-11w4` ran into:

- **`--cpus-per-task` with every CPU, and `--mem=0`.** Without them, Slurm gives the job one CPU per node and the data loader starves. Use your nodes' CPU count. `srun` doesn't inherit `--cpus-per-task` from `sbatch`, so pass it again.
- **`srun --propagate=NONE`** stops Slurm from copying the login node's process limit onto the job.
- **`--requeue`** restarts the job when Slurm loses a node. To have the restart continue the run, see [Resume after a failure](#save-and-resume-training).

`train.env.sh` sets the environment on every node:

```bash
ulimit -n 65535
# Cap the tokenizer, Lance and OpenMP thread pools, which otherwise size themselves to every CPU.
export RAYON_NUM_THREADS=4 LANCE_CPU_THREADS=4 LANCE_IO_THREADS=8 OMP_NUM_THREADS=4
export TOKENIZERS_PARALLELISM=false PYTHONUNBUFFERED=1
# FlashAttention-4 compiles its kernels on first use. Keep them across restarts.
export FLASH_ATTENTION_CUTE_DSL_CACHE_ENABLED=1
export FLASH_ATTENTION_CUTE_DSL_CACHE_DIR=/shared/cache/flash-attention
# Compute nodes without internet access read the tokenizer and eval data from a warm cache.
export HF_HOME=/shared/cache/huggingface HF_HUB_OFFLINE=1
export TORCH_NCCL_ASYNC_ERROR_HANDLING=1
```

Two more settings are specific to GB200 nodes like the ones `canary-11w4` ran on:

- **`NCCL_IB_HCA`** must list only the InfiniBand adapters. NCCL's default list includes the RoCE ports, which fail with `async fatal event on QP`. On those nodes, the setting was `export NCCL_IB_HCA==mlx5_0,mlx5_1,mlx5_4,mlx5_5`, where the leading `=` asks NCCL for exact name matches.
- **`ATEN_CPU_CAPABILITY=default`** stops compiled CPU kernels from targeting an instruction set the system compiler rejects.

### Check that it started

Rank zero logs `Trainer initialized on cuda:0`, the number of steps in the dataloader, then `Starting training`. The first steps are slow while `torch.compile` and FlashAttention-4 compile. After that, open the run in the `pretrain` project on [Cerulean's dashboard](https://flock.cerulean.works) and check:

- **`train/loss_mean`** falls steadily, with no spikes in `train/loss_window_max`.
- **`train/grad_norm_mean`** settles after warmup. Gradient norms are measured before clipping.
- **`perf/data_wait_percent`** stays near zero. A high value means the loader can't keep up: add workers, or check that the job has every CPU.
- **`perf/mfu_percent`** stays steady from one window to the next.

[Check the run](#check-the-run) describes every metric.

## Recommended settings[[recommended-settings]]

These settings trained `canary-11w4`, and the script above uses them. The ones marked as defaults need no setting.

### Model and data

| Setting                      | Recommended                                                         | Why                                                                                              |
| ---------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Model                        | `LLAMA32_1B_CONFIG`                                                 | Matches Meta's Llama 3.2 1B, with tied input and output embeddings.                              |
| `attn_implementation`        | `"flash_attention_4"` on Blackwell, `"flash_attention_3"` on Hopper | Packing needs a varlen backend. See [Choose an attention backend](#choose-an-attention-backend). |
| `tokenizer.model_max_length` | `4096`                                                              | Truncates each document. Longer documents aren't split, so their tails are dropped.              |
| `pack_sequences`             | `True` (default)                                                    | No compute is spent on padding.                                                                  |
| Training tokens              | 200 per parameter                                                   | About 247B tokens for Llama 3.2 1B.                                                              |
| Tokens per update            | about 1M, across all ranks                                          | The learning rates below were tuned for this size.                                               |

### Optimizer

| Parameters                 | Optimizer       | Learning rate | Weight decay                       | Other                               |
| -------------------------- | --------------- | ------------- | ---------------------------------- | ----------------------------------- |
| Attention and MLP matrices | Muon            | `6e-3`        | `0.1`                              | `momentum=0.95`, Nesterov (default) |
| Tied embedding             | Muon            | `6e-3`        | `0.0`, as `embedding_weight_decay` |                                     |
| Norm weights               | AdamW companion | `3e-3`        | `0.1`                              | `betas=(0.9, 0.99)`                 |

Following OLMo 2, everything is decayed except the embedding. `AdamWConfig` defaults to PyTorch's `0.01`, so set `weight_decay=0.1` explicitly.

> [!NOTE]
> `canary-11w4` trained the embedding with the AdamW companion, at `3e-3` with no decay. `MuonConfig` gives every 2D parameter to Muon, including the embedding, so the recipe above can't match that part exactly.

### Learning-rate schedule

| Phase    | Length                                       | Multiplier                |
| -------- | -------------------------------------------- | ------------------------- |
| Warmup   | one token per parameter, about 1,200 updates | linear, `0` to `1`        |
| Stable   | until 90% of the run                         | `1`                       |
| Cooldown | the last 10%                                 | `"1-sqrt"`, `1` to `0.01` |

A warmup-stable-decay schedule holds the peak rate for most of the run, so you can branch a cooldown from any checkpoint in the stable phase. The 1-sqrt cooldown follows [Hägele et al., 2024](https://arxiv.org/abs/2405.18392).

### Trainer

| Field                        | Recommended                | Why                                                                                             |
| ---------------------------- | -------------------------- | ----------------------------------------------------------------------------------------------- |
| `model_dtype`                | `torch.bfloat16` (default) | BF16 autocast, with FP32 master weights. Supply the model in FP32.                              |
| `torch_compile`              | `True`                     | Faster steps after the first few. See [Compile training](#compile-training).                    |
| `max_norm`                   | `1.0` (default)            | Clips the global gradient norm.                                                                 |
| `z_loss_weight`              | `1e-5` (default)           | Keeps the output logits from drifting large. The logged loss stays cross-entropy.               |
| `ddp_bucket_cap_mb`          | `256` (default)            | Measured on H200s; see [Choose a DDP gradient bucket size](#choose-a-ddp-gradient-bucket-size). |
| `dataloader_num_workers`     | `8`                        | Kept the data wait under 0.5% of each step on GB200 nodes.                                      |
| `dataloader_prefetch_factor` | `4` (default)              |                                                                                                 |
| `seed`                       | `42` (default)             |                                                                                                 |
| `logging_steps`              | `10` (default)             |                                                                                                 |

### Validation and checkpoints

| Field                            | Recommended                                              | Why                                                                    |
| -------------------------------- | -------------------------------------------------------- | ---------------------------------------------------------------------- |
| `validation_tasks`               | `["fineweb_en", "fineweb_zh_hant"]`                      | Cheap held-out bits per byte in English and Traditional Chinese.       |
| `validation_limit`               | `500`                                                    | Keeps each validation to a few minutes.                                |
| `validation_batch_tokens`        | `16384`                                                  |                                                                        |
| `validation_steps`, `save_steps` | every 5% of the run                                      | Twenty checkpoints, each scored when it's saved.                       |
| `save_to_hub_repo`               | a model in your project, such as `"pretrain:llama32-1b"` | Uploads each checkpoint in the background, tagged `checkpoint-<step>`. |
| `save_total_limit`               | `None` (default)                                         | Keeps every local checkpoint.                                          |

### Size each update[[size-each-update]]

`batch_size` counts documents per rank, and a packed row holds whole documents. Choose it from the mean document length of your dataset, after truncation:

```text
batch_size ≈ tokens per update / (ranks × mean tokens per document)
```

For about 1M tokens on 16 GPUs and documents that average 770 tokens, that's `65536 / 770`, about 85 documents per rank. To measure the mean, start a short run and divide `train/tokens` by `logging_steps` and by the number of ranks, which gives the valid targets per rank per update. Each document gives one target fewer than its length.

Peak memory follows the longest packed row, which can reach `batch_size × 4096` tokens if every document in a batch is long. Leave room for that.

If you change the number of tokens per update, scale both learning rates by the square root of the change. For example, at 128K tokens per update, an eighth of the recommended size, divide them by `√8`.

### Plan the run's length

The script computes the run from the parameter count `N`, with a tied weight counted once:

- `max_steps = round(200 × N / tokens per update)`
- warmup updates: `round(N / tokens per update)`
- cooldown start: the fraction `0.9`, which the scheduler rounds down to a whole update

`max_steps` ends the run before the end of the pass. Fractional times in the schedule are fractions of `max_steps`, so the cooldown always covers the last 10%. If the dataset runs out first, the run ends with it and the schedule is planned over the shorter run. Because `batch_size` is a document count, check that the dataset holds at least `max_steps × batch_size × ranks` rows.

## Resume after a failure[[save-and-resume-training]]

Pass `resume_from_checkpoint=True` to `train()` to continue from the newest checkpoint in `output_dir`:

```python
trainer.train(resume_from_checkpoint=True)
```

The trainer restores the weights, the optimizer and scheduler, the step count and every rank's RNG state, then skips the batches it already trained on. Logging and saves keep their step numbers. It also continues the W&B run the checkpoint was saved from, rewound to the save. Metrics logged after the save are replaced rather than repeated. If the run can't be rewound, the trainer logs the error and starts a new one.

To have a restarted job continue by itself, resume when the output directory holds a checkpoint. Fresh training refuses a nonempty directory, so the job's own logs must go elsewhere:

```python
from flock.training.core.checkpoint import CheckpointManager

resume = bool(CheckpointManager(OUTPUT_DIR).checkpoints())
trainer.train(resume_from_checkpoint=resume)
```

A resume must use the same:

- model configuration and tokenizer
- dataset, pinned to the same version (for a mix, the same sources and passes)
- `batch_size`, `seed`, `input_column` and number of ranks
- optimizer parameter groups and their settings
- learning-rate schedule, base rates and `max_steps`

The trainer rejects a checkpoint that differs in any of these, except the tokenizer and the dataset's contents, which it can't check. Keep those unchanged.

A rank that fails takes the job down, and the trainer doesn't save on `SIGTERM`, so a lost node costs up to one save interval. With `save_steps` at 5% of a 39-hour run, that's about two hours.

### Resume a specific checkpoint

Pass a folder to resume a particular checkpoint:

```python
trainer.train(resume_from_checkpoint="/shared/checkpoints/llama32-1b-pretrain/checkpoint-11785")
```

To resume a checkpoint from the Hub, download it with its training state, then pass the folder. In a multi-host run, make the folder readable on every host first.

```python
from flock.hub import models

checkpoint = models.download("pretrain:llama32-1b@checkpoint-11785", include_training_state=True)
trainer.train(resume_from_checkpoint=checkpoint)
```

### How checkpoints are saved

The trainer saves every `save_steps` updates, and again at the final update if it falls between intervals. A single-process run also saves when training raises an error. A distributed run saves only after the loop finishes, because a failed rank can't take part.

Each checkpoint holds the model weights and configuration, the optimizer and scheduler state, the training counters, the W&B run and every rank's RNG state and data position, in the [Hub model format](../hub/model-storage#what-a-version-holds). It appears as `output_dir/checkpoint-<step>` only once all of its files are written.

Uploads to `save_to_hub_repo` run in the background while training continues. An upload error is logged and doesn't stop training. Rank zero waits for the remaining uploads when training ends. If one fails, [resume the upload](../hub/store-models#resume-an-interrupted-upload) with `flock models uploads resume`. `save_total_limit` keeps only the newest local checkpoints, but never deletes one whose upload is still running.

[`~training.core.checkpoint.CheckpointManager`] saves and restores checkpoints by hand, without a trainer.

## Check the run

Rank zero logs metrics every `logging_steps` updates and at the final update, against `global_step`.

| Metric                                               | Meaning                                                                                                                                                                                                                             |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `train/loss_mean`                                    | Cross-entropy over the window, weighted by valid targets, across all ranks. The z-loss isn't included.                                                                                                                              |
| `train/loss_window_max`                              | The largest batch-mean loss of any rank in the window.                                                                                                                                                                              |
| `train/grad_norm_mean`, `train/grad_norm_window_max` | Gradient norms before clipping.                                                                                                                                                                                                     |
| `train/tokens`                                       | Valid targets since the previous log, across all ranks. Padding and each document's first token don't count.                                                                                                                        |
| `train/total_tokens`                                 | Valid targets over the whole run, continuing across a resume.                                                                                                                                                                       |
| `train/lr_<group>`                                   | The learning rate the logged update used, per parameter group: `train/lr_muon`, `train/lr_muon_embedding` and `train/lr_adamw` with the recommended optimizer, or `train/lr_adamw` and `train/lr_adamw_embedding` with AdamW alone. |

When nothing has configured logging yet, the trainer logs at INFO level, as `MM-DD HH:MM:SS INFO <logger> rank:<rank> <message>`.

### Read throughput

Each log also reports how fast its window trained. A window runs from the previous log to this one, including any validation or save in between, so such a window reads slower than training alone. With `torch_compile`, the first window also includes compilation.

| Metric                          | Meaning                                                                                                                                                  |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `perf/step_seconds`             | Mean seconds per update, including the wait for data.                                                                                                    |
| `perf/data_wait_percent`        | Share of the window rank zero spent waiting for the next batch.                                                                                          |
| `perf/tokens_per_second`        | Valid targets per second per GPU.                                                                                                                        |
| `perf/padded_tokens_per_second` | Input positions per second on rank zero, padding included.                                                                                               |
| `perf/tflops`                   | Model TFLOPs per second on rank zero.                                                                                                                    |
| `perf/mfu_percent`              | `perf/tflops` as a percentage of the GPU's dense 16-bit peak. Logged only with BF16 or FP16 autocast on an A100, H100, H200, B200, B300, GB200 or GB300. |

FLOPs follow torchtitan's convention, as [`~training.core.models.BaseModel.num_flops_per_token`] describes. In a packed row, attention is counted over each document. In a padded batch, it's counted over the full padded width, so padding counts as work: compare `perf/tokens_per_second` with `perf/padded_tokens_per_second` to see how much of it trained on real tokens. `canary-11w4` held about 0.59 seconds per update and 110K tokens per second per GB200.

## Validate during training

Set `validation_tasks` to registered [task names](../evals/tasks) and `validation_steps` to an update interval. Validation runs at that interval and at the final update, and logs each metric as `eval/<task>/<metric>`. When the same update also saves, the checkpoint is written first. You can also call `trainer.evaluate()` yourself, on every rank.

- **Suites.** Each registered [suite](../evals/tasks) whose tasks are all validated is scored as `flock eval` scores it, under `eval/suites/<suite>`. An unscored suite, such as `base_easy`, which groups suites whose scores don't average, has no `eval/suites/<suite>` key. [Choose a suite](../evals/run-evaluation#choose-a-suite) shows how to list a suite's tasks and what each validation costs.
- **Limits.** `validation_limit` scores the first documents of each task only, and `validation_batch_tokens` caps the padded tokens in each scoring batch. A single request can exceed that cap. Limited scores describe the selected documents rather than the full benchmark.
- **Precision.** Validation uses the training autocast, over the FP32 master weights. The eval CLI loads BF16 weights instead, so in-training scores aren't comparable with a standalone `flock eval run`. See [Scoring behavior](../evals/scoring#batching-and-precision).
- **Errors.** A `KeyError` or `FileExistsError` is logged and skips that validation. Other errors stop training on every rank.

Each task is loaded and tokenized at its first validation, then reused. Validation also writes a `validation` key to the run's config, in the shapes [`flock eval log`](../evals/run-evaluation) uses: the task and suite hashes, the limit, dtype and batch tokens, and `since` and `since_row`, the first step and history row they hold for. A resumed run that changes them starts a new boundary.

## Configure a run[[configure-a-run]]

This section explains the parts of `TrainerConfig` you're most likely to change. [Configuration](python-api#configuration) lists every field and its default.

### Choose an optimizer

`MuonConfig` pairs Muon with a companion AdamW. Muon updates every trainable 2D parameter, including the embedding and output matrices. The companion updates everything else, such as norm weights and biases. The model needs parameters of both kinds. Each optimizer has its own base learning rate, and the schedule scales both by the same multiplier.

For AdamW alone, pass an `AdamWConfig`:

```python
from flock.training import AdamWConfig

optimizer_config = AdamWConfig(
    lr=1e-3, betas=(0.9, 0.95), weight_decay=0.1, embedding_weight_decay=0.0
)
```

`embedding_weight_decay` puts the weights of every `nn.Embedding` in a parameter group of their own, with that decay. With Muon, set it on `MuonConfig`, because the embedding stays in Muon. A tied output projection shares the embedding's weight, so it gets the embedding's decay too.

### Write a schedule

A schedule is a list of segments, each with a timeframe, starting and ending ratios of the base rate, and `"linear"`, `"cosine"` or `"1-sqrt"` interpolation.

- **Times.** An integer counts optimizer updates, and a float is a fraction of the run, rounded down. `100` is update 100, and `1.0` is the end of the run.
- **Boundaries.** Adjacent segments must share a boundary, and gaps or overlaps are rejected. At a shared boundary, the later segment wins. For a constant phase, use equal ratios.
- **Outside the segments.** Before the first segment, the scheduler holds its starting ratio. After the last, it holds the ending ratio.

This schedule warms up over the first 10%, holds the peak, then decays to zero with a cosine over the last 10%:

```python
from flock.training import LRSchedulerConfig, LRScheduleSegment

schedule = LRSchedulerConfig(
    schedule=[
        LRScheduleSegment(start=0, end=0.1, start_ratio=0, end_ratio=1),
        LRScheduleSegment(start=0.1, end=0.9, start_ratio=1, end_ratio=1),
        LRScheduleSegment(start=0.9, end=1.0, start_ratio=1, end_ratio=0, interpolation="cosine"),
    ]
)
```

### Train on a mix of datasets

To train on several datasets, pass a `MixConfig` to `get_dataset`. Each source names a pinned dataset, how many times the run reads each of its rows, and its text column:

```python
from flock.training import DatasetConfig, MixConfig, MixSource, get_dataset

dataset = get_dataset(
    MixConfig(
        sources=(
            MixSource(dataset=DatasetConfig(uri="s3://flock-datasets/finepdfs", version=1)),
            MixSource(
                dataset=DatasetConfig(uri="s3://flock-datasets/ultra-fineweb", version=1),
                passes=2,
                column="content",
            ),
        ),
        column="text",
    )
)
```

- **Passes.** The mix lists every row of a source `passes` times, then the trainer shuffles all of them together. Passes are whole numbers: a source is read in full, never in part.
- **Columns.** Every row comes back with its text under the mix's `column`, whatever the source calls it. Set `input_column` in `TrainerConfig` to the same name.
- **Resume.** A resumed run must use the same sources, versions and passes, in the same order.

A mix of one source with one pass reads the same rows, in the same order, as its `DatasetConfig` alone.

### Tune the data loader

Each rank starts `dataloader_num_workers` spawned workers, which tokenize and pack batches ahead of training. Use `dataloader_num_workers=0` with `dataloader_prefetch_factor=None` to load in the training process, which helps when debugging.

## Pack documents into one row[[pack-sequences]]

With `pack_sequences=True`, the default, the collator tokenizes and truncates the batch's documents as for a padded batch, then removes the padding and lays them end to end in one row. Each document stays separate:

- **Targets** shift within the document, so a document's last token never predicts the next one's first.
- **Positions** restart at zero in each document.
- **Attention** stays inside each document. The collator passes the boundaries as `Batch["cu_seq_lens"]`, built on the CPU, so the forward never waits on the GPU to find them.

Documents with fewer than two tokens have no targets and are left out.

Packing needs an attention backend that reads the boundaries without a dense mask: `flash_attention_3` or `flash_attention_4`. Building a `Trainer` that packs for a model running `sdpa` raises an error, because SDPA would attend over a dense mask of the whole row, which costs more than padding. `HFCompatibleModel` refuses packed batches, because `transformers` would attend across documents. For either, set `pack_sequences=False`.

## Compile training

With `torch_compile=True`, the trainer compiles the model and its backward, the loss, and gradient clipping together with the optimizer step. Validation uses the compiled model too. Compilation happens on first use, and new input shapes can compile again, so measure speed after the first window.

Learning rates are kept in tensors and updated in place, so a changing schedule doesn't recompile the optimizer step. On CUDA, optimizers that support it run with `capturable=True`. You can resume a checkpoint with compilation on or off.

`torch_compile_mode` selects the PyTorch mode:

| Mode                           | Use                                                                 |
| ------------------------------ | ------------------------------------------------------------------- |
| `"default"`                    | Fuse operations without CUDA graphs.                                |
| `"max-autotune-no-cudagraphs"` | Also benchmark kernel choices. The first step takes longer.         |
| `"reduce-overhead"`            | Replay CUDA graphs to cut kernel launch overhead. Uses more memory. |
| `"max-autotune"`               | Autotune and replay CUDA graphs.                                    |

With CUDA graphs, validation can record a graph for every batch shape it scores. Use a mode without them if that memory matters.

## Choose a DDP gradient bucket size

`ddp_bucket_cap_mb` sets how much gradient DDP gathers before it starts synchronizing, which decides how well synchronization overlaps the backward pass. The default, 256 MiB, came within 0.76 percentage points of MFU of the best cap in every measured case, and beat PyTorch's 25 MiB default in all of them.

For a size-specific setting, use the cap for your optimizer. Each gain is the increase in average MFU, in percentage points, over the same optimizer with PyTorch's 25 MiB default.

| OLMo 2 parameters | AdamW cap (MiB) | AdamW gain (pp) | Muon cap (MiB) | Muon gain (pp) |
| ----------------- | --------------: | --------------: | -------------: | -------------: |
| 100M              |              64 |           +0.35 |            256 |          +0.27 |
| 250M              |             256 |           +0.42 |            512 |          +0.55 |
| 400M              |             256 |           +1.15 |             64 |          +1.08 |
| 550M              |             512 |           +1.11 |            256 |          +0.63 |
| 700M              |             256 |           +2.81 |            256 |          +2.90 |
| 850M              |             256 |           +3.23 |            384 |          +2.35 |
| 1B                |             128 |           +3.17 |            128 |          +2.49 |

The sweep used FA4, BF16, and two nodes with four H200s each. Each GPU processed eight sequences of 4,096 tokens per update. For each model and optimizer, it tested the default, seven caps from 10 to 512 MiB and one cap in between, and averaged five minutes of training after warmup. Repeat runs of the finalists didn't finish, so treat close scores as provisional. When tuning on your hardware, keep the number of ranks and tokens per rank fixed. [Full measurements are in the Flock sweep project](https://flock.cerulean.works/cerulean-labs/ddp-bucket-size-sweep).

## Choose an attention backend

`Olmo2Config` and `Llama32Config` select attention with `attn_implementation`, which defaults to `"sdpa"` and lets PyTorch choose a kernel. For training, use FlashAttention:

```python
from dataclasses import replace

from flock.training.core.models import LLAMA32_1B_CONFIG

config = replace(LLAMA32_1B_CONFIG, attn_implementation="flash_attention_4")
```

- **Hardware.** FA3 runs only on Hopper GPUs (compute capability 9.0), such as H100 and H200. FA4 also runs on Blackwell data center GPUs (10.x), such as B200, B300 and GB200, so use FA4 there.
- **Installation.** `uv sync` installs both on Linux with the default `gpu` dependency group: `flash-attn-3` from PyTorch's CUDA 13 wheel index, and `flash-attn-4` from PyPI. FA4 compiles its kernels on first use. PyTorch 2.14 marks its FA4 integration as a prototype.
- **Inputs** must be FP16 or BF16, which the default autocast provides. Padding can sit at either end of a row. Masks with holes, dense masks and unequal query and key lengths are unsupported.
- **No fallback.** An unsupported GPU or input raises an error.

In a padded batch, the outputs at padding positions are zero, so logits there can differ from SDPA's. The loss already ignores them.

Activating FA3 or FA4 replaces PyTorch's Flash backend for the whole process, so only one of them can be active at a time. The setting is part of the model config, so checkpoints keep it. `HFCompatibleConfig.attn_implementation` names a `transformers` kernel instead.

### Register a custom backend

Register your attention function with a matching mask preparer before constructing or loading the model. For a function that accepts SDPA masks:

```python
from flock.training.core.attention import AttentionInterface, prepare_sdpa_mask

AttentionInterface.register("custom", attention_fn, mask_preparer=prepare_sdpa_mask)
```

Then set `attn_implementation="custom"`.

- **The function** takes Q, K and V shaped `[batch, heads, sequence, head_dim]` and the keyword arguments `attention_metadata` and `is_causal`. It returns Q's shape. With SDPA, an explicit mask must include the causal restriction.
- **A preparer** takes a boolean 2D `padding_mask` (or `None`) and a keyword-only `is_causal`, and returns the metadata the function reads.
- **To accept packed batches,** also pass `packed_preparer`. It takes the int32 `cu_seq_lens` and keyword-only `batch_size`, `seq_len` and `is_causal`. A packed batch on a backend without one raises an error.

The model calls one preparer once per forward and passes the result to every layer. `AttentionMetadata` lists the kinds of metadata:

| Kind                        | Preparer                  | Packed preparer                  | Read by                                  |
| --------------------------- | ------------------------- | -------------------------------- | ---------------------------------------- |
| Dense mask (`torch.Tensor`) | `prepare_sdpa_mask`       | `prepare_packed_sdpa_mask`       | `sdpa_attention`                         |
| `VarlenMetadata`            | `prepare_varlen_metadata` | `prepare_packed_varlen_metadata` | `flash_attention_3`, `flash_attention_4` |

`None` means no padding. To support a new kind, add its type to `AttentionMetadata`. Model code doesn't change.

## Train a Hugging Face architecture

`HFCompatibleModel` wraps a causal language model from `transformers`, such as Qwen 3, Llama or OLMo 2, so the trainer, `save_to_hub` and `load_from_hub` handle it like a Flock model. Only the architecture comes from `transformers`: construction runs no code from the repository and loads no weights unless you ask for them.

```python
from flock.training.core.models import HFCompatibleModel

fresh = HFCompatibleModel.from_hf("Qwen/Qwen3-0.6B")
smaller = HFCompatibleModel.from_hf("Qwen/Qwen3-0.6B", num_hidden_layers=8, init_seed=7)
tuned = HFCompatibleModel.from_hf("Qwen/Qwen3-0.6B", pretrained=True)
tokenizer = fresh.get_hf_tokenizer()
```

`from_hf` reads the repository's `config.json`, which can also be a local folder, and loads the tokenizer from the same place. Keyword arguments that name `HFCompatibleConfig` fields, such as `init_seed` or `attn_implementation`, set those fields. Any other keyword replaces that key of `config.json`, which is how you change the architecture.

- **Fresh weights** use Flock's seeded initialization: the same `init_seed` gives the same weights. Linear and embedding weights are drawn with the config's `initializer_range`, or `0.02` if it has none.
- **`pretrained=True`** loads the repository's safetensors weights, renamed as an [import](../hub/import-from-hf) renames them. Repositories with only `.bin` weights are refused.
- **Attention** defaults to `"sdpa"`. `"flash_attention_2"` works when it's installed.
- **Packing** isn't supported, so set `pack_sequences=False`.

To build one from a config you already have, pass an `HFCompatibleConfig`:

```python
from flock.training.core.models import HFCompatibleConfig, HFCompatibleModel

config = HFCompatibleConfig(hf_config=qwen_config_json, max_position_embeddings=2048)
model = HFCompatibleModel(config)
```

`hf_config` is the `config.json` as a dict, and must name a causal language model that the installed `transformers` ships. `max_position_embeddings` limits the input length the trainer accepts without changing the architecture. The model's state-dict names are the Hugging Face names with `model.` in front, such as `model.lm_head.weight`.
