# Training API

`flock.training` exposes the trainer and its configuration classes. Start with
[Train with Flock](trainer) to launch a run, and see its
[recommended settings](trainer#recommended-settings) for the values Cerulean trains with.

## Trainer

[[autodoc]] training.Trainer
    - train
    - evaluate
    - state_dict
    - validate_state_dict
    - load_state_dict

## Distributed runtime

Use `flock.training.core.distributed.distributed_run()` to initialize and tear down
the process group, and pass its `DistributedRuntime` to every `Trainer`. The
runtime reads `RANK`, `LOCAL_RANK` and `WORLD_SIZE` together and defaults to
`(0, 0, 1)` when all three are unset. CUDA uses the device at `LOCAL_RANK`.
Set `enable_cpu=True` on the context manager to select CPU. The context
initializes NCCL for multiple CUDA ranks or Gloo for multiple CPU ranks.

All ranks call `train()` and `evaluate()` in the same order. Only rank zero
starts the W&B run, scores evaluation tasks and writes checkpoints.
See [Launch a pretraining run](trainer#launch-distributed-training).

## Configuration

All `TrainerConfig` fields, including their defaults, are documented below. Where
Cerulean trains with a different value, the [recommended settings](trainer#recommended-settings)
give it and explain why.
Validation rejects unknown fields, nonpositive batch sizes and intervals,
negative worker counts, nonfinite or negative clipping thresholds, and unknown
evaluation task names. With zero workers, set `dataloader_prefetch_factor=None`.

| Field | Default | Meaning |
|---|---|---|
| `run_name` | Required | Default checkpoint folder name and evaluation label. Does not set the W&B run name. |
| `input_column` | Required | Text column in each dataset row. |
| `batch_size` | Required | Positive dataset rows per rank per optimizer update. A packed row holds this many documents; see [Size each update](trainer#size-each-update). |
| `ddp_bucket_cap_mb` | `256` | Positive gradient bucket capacity in MiB for distributed training. See [measured caps by model size and optimizer](trainer#choose-a-ddp-gradient-bucket-size). |
| `max_steps` | `None` | Positive cap on optimizer updates; schedules plan over the capped run. `None` trains the full pass. |
| `pack_sequences` | `True` | Lay each batch's documents end to end in one row instead of padding them. Needs `flash_attention_3` or `flash_attention_4`; a model running `sdpa` must set `False`. See [packing](trainer#pack-sequences). |
| `optimizer_config` | Required | `AdamWConfig` for AdamW or `MuonConfig` for Muon with a companion optimizer. |
| `lr_scheduler_config` | Required | `LRSchedulerConfig` containing learning-rate segments. |
| `wandb_project` | Required | Tracking project. Rank zero starts the run on the first `train()` or `evaluate()` call. A resumed checkpoint continues the run it was saved from, rewound to the save. |
| `wandb_mode` | `"online"` | `"online"`, `"offline"`, `"disabled"` or `"shared"`. |
| `dataloader_num_workers` | `4` | Nonnegative number of spawned workers per rank. |
| `dataloader_prefetch_factor` | `4` | Positive batches per worker, or `None` for PyTorch's default with workers. Must be `None` with zero workers. |
| `validation_tasks` | `[]` | Registered task keys. Empty skips evaluation. |
| `validation_steps` | `None` | Positive update interval; also evaluates at the final update. `None` disables automatic evaluation. |
| `validation_limit` | `None` | Positive document prefix per task; `None` scores all documents. |
| `validation_batch_tokens` | `32768` | Positive padded-token budget for scoring. One request can exceed it. |
| `output_dir` | `None` | Uses `.training-checkpoints/<run_name>` in the current directory when unset. |
| `save_steps` | `None` | Positive update interval. Cleanup saves an off-interval step after progress on a successful run, or after a loop error in a single-process run. `None` disables automatic saves. |
| `save_total_limit` | `None` | Positive local retention limit by save timestamp, applied after each successful save. Pending uploads can temporarily put the number of checkpoints over the limit. `None` keeps all checkpoints. |
| `save_to_hub_repo` | `None` | Optional Hub model, `org/path` or `project:path`, that each checkpoint uploads to in the background, tagged `checkpoint-<step>`. |
| `overwrite_output_dir` | `False` | Permit fresh training in a nonempty directory and replacement of a step's checkpoint. |
| `model_dtype` | `torch.bfloat16` | Autocast dtype; model weights are not cast by the trainer. |
| `torch_compile` | `False` | Compile the training model, the loss, gradient clipping with the optimizer step, and the evaluation model. See [Compile training](trainer#compile-training). |
| `torch_compile_mode` | `"default"` | PyTorch mode: `"default"`, `"reduce-overhead"`, `"max-autotune"` or `"max-autotune-no-cudagraphs"`. Used when `torch_compile=True`. |
| `max_norm` | `1.0` | Finite, nonnegative gradient clipping threshold; zero clips gradients to zero. |
| `z_loss_weight` | `1e-5` | Finite, nonnegative weight on the z-loss, the mean squared log of the softmax normalizer over valid targets, which keeps output logits from drifting large. It is added to the optimized loss; logged losses stay cross-entropy. Zero disables it. |
| `logging_steps` | `10` | Positive logging interval; also logs at the final update. |
| `seed` | `42` | Training RNG and sampler seed; model initialization has its own seed. |

### TrainerConfig

[[autodoc]] training.TrainerConfig
    - none

### Optimizers

Optimizer configs and factories live in `training.core.optimizers.adamw` and
`training.core.optimizers.muon`. In
`training.core.optimizers.registry`, `OptimizerInterface` maps config types to
optimizer factories. `register(config_type, factory)` registers or replaces a
factory. `get_interface(config_type)` returns it. Each factory accepts the config,
the model parameters and an `embeddings` keyword, and returns an instance of a
`torch.optim.Optimizer` subclass. The trainer passes the weights of every
`nn.Embedding` module as `embeddings`, which configs with `embedding_weight_decay`
group apart.
After moving the model to its device, the trainer calls
`OptimizerInterface.get_interface(type(config.optimizer_config))` and constructs
the optimizer with the returned factory. Registration affects future optimizer construction.
`OptimizerConfig` is the type alias `AdamWConfig | MuonConfig`.
The trainer runs backpropagation and gradient clipping before `optimizer.step()`.

`MuonConfig` routes trainable 2D parameters to Muon and the other trainable
parameters to the companion. The model needs parameters in both categories.
`companion_optimizer_config` takes an `AdamWConfig`, whose registered factory
returns AdamW by default. A replacement companion must support `step()` using
the gradients the trainer has already computed. See
[Choose an optimizer](trainer#choose-an-optimizer).

`embedding_weight_decay` gives the embedding weights a parameter group of their own,
named `adamw_embedding` or `muon_embedding`. With `MuonConfig`, the embeddings stay
in Muon. Setting it on a model without trainable embeddings raises `ValueError`.

| Configuration | Field | Default | Meaning |
|---|---|---|---|
| `AdamWConfig` | `lr` | Required | Base learning rate. |
| `AdamWConfig` | `betas` | Required | First- and second-moment decay coefficients. |
| `AdamWConfig` | `weight_decay` | `0.01` | Decoupled weight decay, PyTorch's default. |
| `AdamWConfig` | `embedding_weight_decay` | `None` | Weight decay for embeddings, in their own group. `None` keeps them with everything else. |
| `MuonConfig` | `lr` | Required | Muon's base learning rate. |
| `MuonConfig` | `momentum` | Required | Momentum coefficient. |
| `MuonConfig` | `weight_decay` | Required | Muon's weight decay. |
| `MuonConfig` | `companion_optimizer_config` | Required | `AdamWConfig` for the parameters that aren't 2D. |
| `MuonConfig` | `embedding_weight_decay` | `None` | Weight decay for embeddings, in their own Muon group. |
| `MuonConfig` | `nesterov` | `True` | Nesterov momentum. |

[[autodoc]] training.AdamWConfig

[[autodoc]] training.MuonConfig

### Learning rates

The scheduler uses completed optimizer updates as its index. It applies the
step-zero rate during construction, then advances after each optimizer update.
The optimizer config supplies each parameter group's base learning rate.

| Configuration | Field | Default | Meaning |
|---|---|---|---|
| `LRSchedulerConfig` | `schedule` | Required | Nonempty sequence of `LRScheduleSegment` values, stored as an immutable tuple. |
| `LRScheduleSegment` | `start` | Required | Nonnegative integer update count or float fraction in `[0, 1]`. |
| `LRScheduleSegment` | `end` | Required | Integer update count or float fraction in `[0, 1]`, after `start`. |
| `LRScheduleSegment` | `start_ratio` | Required | Initial ratio of the optimizer group's base rate, in `[0, 1]`. |
| `LRScheduleSegment` | `end_ratio` | Required | Final ratio of the optimizer group's base rate, in `[0, 1]`. |
| `LRScheduleSegment` | `interpolation` | `"linear"` | `"linear"`, `"cosine"` or `"1-sqrt"` (Hägele et al.: `end + (start - end) * (1 - sqrt(x))` at progress `x`), for increases or decreases. |

`1` means update one; `1.0` means the run endpoint. Fractional times resolve to
`floor(fraction * total_steps)`. Construction rejects nonpositive run lengths,
overlaps, gaps between segments, reversed timeframes, endpoints beyond the run,
and segments that become empty after rounding. Configuration fields are frozen and reject extras.

Adjacent segments must share a time boundary. Gaps in matching units are rejected
by `LRSchedulerConfig`; mixed units are checked after resolving the run length.
Before the first segment, the scheduler holds its starting ratio. After the last
segment, it holds that segment's ending ratio. At a shared boundary the later segment takes precedence.
Use equal starting and ending ratios for a constant segment. See
[Write a schedule](trainer#write-a-schedule) for warmup, a stable phase and a
cosine decay, and the [recommended settings](trainer#learning-rate-schedule) for
the warmup-stable-decay schedule with a 1-sqrt cooldown.

Checkpoint state contains the segment config, planned update count, base rates
and completed updates. Resume requires matching settings, including integer
versus fractional times. Checkpoints from the former `CosineConfig`/`WSDConfig`
API are incompatible with this format.

[[autodoc]] training.LRSchedulerConfig
    - none

[[autodoc]] training.LRScheduleSegment
    - none

[[autodoc]] training.core.lr_scheduler.normalize_training_schedule

[[autodoc]] training.core.lr_scheduler.StepLRScheduler

[[autodoc]] training.core.lr_scheduler.lr_multiplier

## Data

`DatasetConfig`, `MixConfig`, `MixSource`, `MixDataset` and `get_dataset` are public exports
from `flock.training`. The batch, collator and sampler live in `flock.training.core.datasets`.

[[autodoc]] training.DatasetConfig

[[autodoc]] training.MixSource

[[autodoc]] training.MixConfig

[[autodoc]] training.MixDataset

[[autodoc]] training.get_dataset

[[autodoc]] training.core.datasets.utils.Batch

[[autodoc]] training.core.datasets.collators.LanceBatchCollator

[[autodoc]] training.core.datasets.samplers.BasicBatchSampler

## Models

Import model implementations and presets from `flock.training.core.models`.
`Olmo2Config` and `Llama32Config` are also exported from `flock.training`. Every preset
initializes fresh weights. Their `hf_repo` values identify tokenizers.

| Preset | Vocabulary | Hidden width | MLP width | Layers | Query/KV heads | Context |
|---|---|---|---|---|---|---|
| `OLMO2_1B_CONFIG` | `100352` | `2048` | `8192` | `16` | `16 / 16` | `4096` |
| `OLMO2_7B_CONFIG` | `100352` | `4096` | `11008` | `32` | `32 / 32` | `4096` |
| `LLAMA32_1B_CONFIG` | `128256` | `2048` | `8192` | `16` | `32 / 8` | `131072` |

`LLAMA32_1B_CONFIG` matches Meta's Llama 3.2 1B text model, including its scaled RoPE
and tied input and output embeddings. Its tokenizer inherits the 131,072-position limit,
so set `tokenizer.model_max_length` to the training length, such as `4096`. Its parameter names match `transformers`, so you
can load that checkpoint's weights into `Llama32` with `load_state_dict`.

[[autodoc]] training.Olmo2Config

[[autodoc]] training.Llama32Config

[[autodoc]] training.core.models.BaseModel
    - get_hf_tokenizer
    - forward
    - num_flops_per_token

[[autodoc]] training.core.models.Olmo2
    - none

[[autodoc]] training.core.models.Llama32
    - none

The `Olmo2` and `Llama32` forward and tokenizer methods follow the `BaseModel` contract above.

[[autodoc]] training.core.models.HFCompatibleConfig

[[autodoc]] training.core.models.HFCompatibleModel
    - from_hf

`HFCompatibleModel` follows the same contract. See
[Train a Hugging Face architecture](trainer#train-a-hugging-face-architecture).

### Neural network layers

[[autodoc]] training.core.attention.GroupedAttentionWithRoPE
    - forward

[[autodoc]] training.core.nn.SwiGLU
    - forward

## Checkpoint state

`CheckpointManager.save_model(step, model, training_state=state)` persists weights
and configuration alongside separate safetensors files for each top-level
training-state entry. See the
[Hub model format](../hub/model-storage#what-a-version-holds) for file metadata.
These schemas and metric buffers are implementation-level APIs under
`flock.training.core`.

[[autodoc]] training.core.trainer_state.TrainerState

[[autodoc]] training.core.trainer_state.CheckpointTrainerState
    - none

[[autodoc]] training.core.trainer_state.CheckpointRankState
    - none

[[autodoc]] training.core.lr_scheduler.LRSchedulerState
    - none

[[autodoc]] training.core.trainer_state.TrainerCheckpoint
    - none

## Checkpoint persistence

Construct a manager with persistence settings and pass the step and module at
each save. It has no trainer dependency:

```python
from flock.training.core.checkpoint import CheckpointManager

manager = CheckpointManager(
    "checkpoints", save_to_hub_repo="cerulean-labs/olmo2-dolma3", save_total_limit=3
)
manager.save_model(step, model, training_state=state)
manager.finish_checkpoint_uploads()
```

Local serialization always finishes before `save_model` returns. With
`blocking=False`, the Hub uploads the completed checkpoint in the background.
Later model or training-state updates cannot change the saved files.
With `blocking=True`, the save waits for all pending uploads before pruning.
Both modes enforce `overwrite_output_dir` and apply local retention, keeping
folders while their uploads are pending. `finish_checkpoint_uploads()` waits for
the remaining uploads and applies retention again. Local persistence errors
propagate to the caller. Upload errors are logged.

`load_checkpoint(path, model)` restores weights and returns training state.
Pass `validate_state=trainer.validate_state_dict` to validate the run before
weights change, then call `trainer.load_state_dict(state)` with the result.
Optimizer group compatibility checks remain in the trainer. Modules without a
config can be saved and restored into an existing matching module; construction
through the Hub requires a supported Flock model and frozen config dataclass.

[[autodoc]] training.core.checkpoint.CheckpointManager
    - save_model
    - finish_checkpoint_uploads
    - load_checkpoint
    - checkpoints
    - latest_checkpoint
