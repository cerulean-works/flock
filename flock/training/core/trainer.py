import functools
import json
import logging
import math
import random
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from time import perf_counter
from typing import Any, Literal, Self

import torch
import torch._functorch.config as functorch_config
import torch.distributed as dist
import torch.nn.functional as F
import wandb
from lance.torch.data import SafeLanceDataset
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, ValidationInfo, field_validator, model_validator
from torch import nn
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.optim import Optimizer
from torch.utils.data import DataLoader
from transformers import TokenizersBackend
from wandb import Run

from flock.eval.model import DEFAULT_BATCH_TOKENS, FlockCausalLM, ScoringModel
from flock.eval.run import PreparedTask, prepare_task, score_prepared
from flock.eval.tasks import TASKS
from flock.training.core.checkpoint import CheckpointManager
from flock.training.core.chunks import TokenChunkDataset
from flock.training.core.compilation import compile_if_enabled
from flock.training.core.data_utils import (
    Batch,
    DocumentLengths,
    LanceBatchCollator,
    ResumableBatchDataSampler,
    TokenBudgetBatchSampler,
)
from flock.training.core.distributed import DistributedRuntime, master_broadcast, master_only
from flock.training.core.hardware import get_device_peak_flops
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRSchedulerState, StepLRScheduler
from flock.training.core.models import BaseModel
from flock.training.core.optimizers import OptimizerConfig, OptimizerInterface, prepare_for_compile

WANDB_RUN_ID_FILE = "wandb_run_id.json"
"""File in the output directory that keeps the tracking run's ID for resumption."""


class TrainerConfig(PydanticBaseModel):
    """Configure one shuffled pass, or its first `max_steps` updates, with tracking and saves.

    Fields are frozen after validation; nested lists are still mutable. Unknown
    fields are rejected. Positive intervals count optimizer updates, not tokens.

    Args:
        run_name (`str`):
            Name used for the default checkpoint directory and evaluation labels.
            This is not passed to `wandb.init`; see `wandb_run_name`.
        input_column (`str`): Text column read from each Lance row.
        batch_size (`int`): Positive number of dataset items per rank per optimizer update; chunks when using a token cache, or rows when it packs them. Must be `1` with `max_tokens_per_device`: one packed row.
        max_steps (`int`, *optional*):
            Positive cap on optimizer updates. The run ends at the cap, or at the end of
            the pass if that comes first. Fractional schedule times are fractions of the
            capped run; a schedule whose update counts exceed it is rejected when the
            trainer is built. Required with `max_tokens_per_device`, where it is the run length.
        max_tokens_per_device (`int`, *optional*):
            Pack text rows: each rank's update is one row of this many input positions,
            filled with whole documents in the shuffled order and padded at the end.
            Each document is truncated to the tokenizer's `model_max_length`, not split.
            A document that would exceed the budget starts the next update. Attention and
            positions restart at each document. Not for `TokenChunkDataset`, which packs
            its own rows.
        epochs (`int`, *optional*, defaults to `1`):
            Passes over the dataset with `max_tokens_per_device`. Epoch `e` is shuffled with
            `seed + e`, and each rank's next epoch continues where its last one ends.
            `max_steps` still sets the run length.
        optimizer_config (`OptimizerConfig`):
            Optimizer settings: `AdamWConfig`, or `MuonConfig` for Muon with a companion.
            The optimizer factory receives the model, so embeddings can be grouped apart.
        lr_scheduler_config (`LRSchedulerConfig`): Learning-rate timeframes and interpolation.
        dataloader_prefetch_factor (`int`, *optional*, defaults to `4`):
            Positive batches prefetched per worker. Must be `None` with zero workers.
            With workers, `None` uses PyTorch's default.
        dataloader_num_workers (`int`, *optional*, defaults to `4`):
            Nonnegative number of spawned loader processes per rank.
        validation_tasks (`list[str]`, *optional*, defaults to `[]`):
            Registered evaluation task keys. An empty list skips evaluation.
        validation_steps (`int`, *optional*):
            Positive evaluation interval. Also evaluates at the final update when set.
        validation_limit (`int`, *optional*): Positive document limit per task.
        validation_batch_tokens (`int`, *optional*, defaults to `32768`):
            Positive padded-token budget per scoring batch. One request can exceed it.
        wandb_project (`str`): Project passed to `wandb.init` during construction on rank zero.
        wandb_run_name (`str`, *optional*): Tracking run's display name. W&B picks one
            when omitted.
        wandb_entity (`str`, *optional*): Tracking entity (organization). Defaults to the
            SDK's configured entity.
        wandb_mode (`str`, *optional*, defaults to `"online"`):
            Tracking mode: `"online"`, `"offline"`, `"disabled"` or `"shared"`.
        output_dir (`str`, *optional*):
            Checkpoint root. Uses `.training-checkpoints/<run_name>` in the current
            directory when omitted. The trainer creates it during construction.
        save_steps (`int`, *optional*):
            Positive checkpoint interval. Cleanup saves an off-interval step after
            progress if the loop completes or the run uses a single process.
            Omit this setting to disable automatic saves.
        save_total_limit (`int`, *optional*):
            Positive local retention limit, ordered by `flock.json`'s `saved_at`.
            Applied after saves and again after pending uploads finish.
        save_to_hub_repo (`str`, *optional*):
            Hub destination `org/model`. Each new checkpoint starts an asynchronous
            upload tagged `checkpoint-<step>`.
        overwrite_output_dir (`bool`, *optional*, defaults to `False`):
            Allow fresh training in a nonempty directory and replacement of a step's
            checkpoint.
        model_dtype (`torch.dtype`, *optional*, defaults to `torch.bfloat16`):
            Autocast dtype. The trainer moves the model without changing its weight
            dtype; supply FP32 weights to retain FP32 master parameters.
        torch_compile (`bool`, *optional*, defaults to `False`):
            Compile the training model, the loss, gradient clipping with the optimizer
            step, and the evaluation model. Learning rates become tensors, so schedules
            do not recompile.
        torch_compile_mode (`str`, *optional*, defaults to `"default"`):
            PyTorch compilation mode: `"default"`, `"reduce-overhead"`,
            `"max-autotune"` or `"max-autotune-no-cudagraphs"`.
        max_norm (`float`, *optional*, defaults to `1.0`):
            Finite, nonnegative gradient clipping threshold. Zero clips gradients to zero.
        logging_steps (`int`, *optional*, defaults to `10`):
            Positive logging interval. Also logs at the final update.
        seed (`int`, *optional*, defaults to `42`):
            Python/PyTorch training seed and deterministic sampler seed. Model
            initialization is controlled separately by the model configuration.

    Raises:
        `pydantic.ValidationError`: If fields or the worker/prefetch combination are invalid.
    """

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True, extra="forbid")

    run_name: str

    input_column: str
    batch_size: int = Field(gt=0)
    max_steps: int | None = Field(default=None, gt=0)
    max_tokens_per_device: int | None = Field(default=None, gt=0)
    epochs: int = Field(default=1, gt=0)

    optimizer_config: OptimizerConfig
    lr_scheduler_config: LRSchedulerConfig

    dataloader_prefetch_factor: int | None = Field(default=4, gt=0)
    dataloader_num_workers: int = Field(default=4, ge=0)

    validation_tasks: list[str] = Field(default_factory=list)
    validation_steps: int | None = Field(default=None, gt=0)
    validation_limit: int | None = Field(default=None, gt=0)
    validation_batch_tokens: int = Field(default=DEFAULT_BATCH_TOKENS, gt=0)

    wandb_project: str
    wandb_mode: Literal["online", "offline", "disabled", "shared"] = "online"
    wandb_run_name: str | None = None
    wandb_entity: str | None = None

    output_dir: str | None = None
    save_steps: int | None = Field(default=None, gt=0)
    save_total_limit: int | None = Field(default=None, gt=0)
    save_to_hub_repo: str | None = None
    overwrite_output_dir: bool = False

    # Master weights are always stored in FP32, but the model can be trained in BF16.
    model_dtype: torch.dtype = torch.bfloat16
    torch_compile: bool = False
    torch_compile_mode: Literal[
        "default", "reduce-overhead", "max-autotune", "max-autotune-no-cudagraphs"
    ] = "default"
    max_norm: float = Field(default=1.0, ge=0, allow_inf_nan=False)
    logging_steps: int = Field(default=10, gt=0)
    seed: int = 42

    @field_validator("validation_tasks")
    @classmethod
    def validate_tasks(cls, tasks: list[str]) -> list[str]:
        """Reject task keys absent from the evaluation registry."""
        if any(task not in TASKS for task in tasks):
            raise ValueError(
                f"Invalid validation task(s) specified. Supported tasks are: {list(TASKS.keys())}"
            )
        return tasks

    @model_validator(mode="after")
    def validate_dataloader(self) -> Self:
        """Require disabled prefetching when loading in the training process."""
        if self.dataloader_num_workers == 0 and self.dataloader_prefetch_factor is not None:
            raise ValueError(
                "dataloader_prefetch_factor must be None when dataloader_num_workers is 0"
            )
        if self.max_tokens_per_device is not None:
            if self.max_steps is None:
                raise ValueError("max_tokens_per_device requires max_steps, the run length")
            if self.batch_size != 1:
                raise ValueError("max_tokens_per_device packs one row per update; set batch_size=1")
        elif self.epochs != 1:
            raise ValueError("epochs needs max_tokens_per_device")
        return self


class CheckpointTrainerState(PydanticBaseModel):
    """Validate metric buffers and nonnegative scalar int64 training counters.

    Attributes:
        loss_sum (`torch.Tensor`): Token-weighted loss sum in the unfinished window.
        loss_max (`torch.Tensor`): Largest batch mean loss in the window.
        grad_norm_sum (`torch.Tensor`): Sum of pre-clipping norms in the window.
        grad_norm_max (`torch.Tensor`): Largest pre-clipping norm in the window.
        step (`torch.Tensor`): Completed optimizer updates.
        total_tokens (`torch.Tensor`): Valid targets processed over the full run.
        window_tokens (`torch.Tensor`): Valid targets processed in the window.
        window_steps (`torch.Tensor`): Updates accumulated in the window.
        window_seconds (`torch.Tensor`): Wall time of the window's updates on this rank.
        window_data_wait (`torch.Tensor`): Seconds of the window spent waiting for batches.
        window_padded_tokens (`torch.Tensor`): Tokens on this rank in the window, padding included.
        window_flops (`torch.Tensor`): Model FLOPs of the window's batches on this rank.
    """

    model_config = ConfigDict(
        arbitrary_types_allowed=True, strict=True, extra="forbid", revalidate_instances="always"
    )

    loss_sum: torch.Tensor
    loss_max: torch.Tensor
    grad_norm_sum: torch.Tensor
    grad_norm_max: torch.Tensor
    step: torch.Tensor
    total_tokens: torch.Tensor
    window_tokens: torch.Tensor
    window_steps: torch.Tensor
    window_seconds: torch.Tensor
    window_data_wait: torch.Tensor
    window_padded_tokens: torch.Tensor
    window_flops: torch.Tensor

    @field_validator(
        "loss_sum",
        "loss_max",
        "grad_norm_sum",
        "grad_norm_max",
        "window_seconds",
        "window_data_wait",
        "window_flops",
    )
    @classmethod
    def validate_metric(cls, value: torch.Tensor) -> torch.Tensor:
        """Require scalar floating-point metric buffers before copying any state."""
        if value.ndim != 0 or not value.is_floating_point():
            raise ValueError("Training metrics must be scalar floating-point tensors")
        return value

    @field_validator(
        "step", "total_tokens", "window_tokens", "window_steps", "window_padded_tokens"
    )
    @classmethod
    def validate_counter(cls, value: torch.Tensor) -> torch.Tensor:
        """Require a nonnegative scalar int64 tensor for each progress counter."""
        if value.ndim != 0 or value.dtype != torch.int64 or value.item() < 0:
            raise ValueError("Training counters must be nonnegative scalar int64 tensors")
        return value


class CheckpointRankState(PydanticBaseModel):
    """Store one rank's RNG streams and deterministic sampler cursor.

    Attributes:
        cpu_rng_state (`torch.Tensor`): PyTorch CPU RNG state.
        cuda_rng_state (`list[torch.Tensor]` or `None`): This process's CUDA RNG states.
        python_rng_state (`tuple`): Python `random` state.
        data_state (`dict[str, int]`): Completed global batches in `batch_cursor`, and with
            packed text, this rank's consumed documents in `document_cursor`.
    """

    model_config = ConfigDict(
        arbitrary_types_allowed=True, strict=True, extra="forbid", revalidate_instances="always"
    )

    cpu_rng_state: torch.Tensor
    cuda_rng_state: list[torch.Tensor] | None
    python_rng_state: tuple[int, tuple[int, ...], float | None]
    data_state: dict[str, int]

    @field_validator("cpu_rng_state")
    @classmethod
    def validate_cpu_rng(cls, value: torch.Tensor) -> torch.Tensor:
        """Check RNG bytes on a private generator before changing live state."""
        try:
            torch.Generator().set_state(value)
        except (RuntimeError, TypeError) as error:
            raise ValueError("Invalid CPU RNG state") from error
        return value

    @field_validator("python_rng_state")
    @classmethod
    def validate_python_rng(
        cls, value: tuple[int, tuple[int, ...], float | None]
    ) -> tuple[int, tuple[int, ...], float | None]:
        """Check Python RNG state without consuming the process's RNG stream."""
        random.Random(0).setstate(value)
        return value

    @field_validator("cuda_rng_state")
    @classmethod
    def validate_cuda_rng(cls, value: list[torch.Tensor] | None) -> list[torch.Tensor] | None:
        """Require CUDA RNG snapshots to contain CPU byte vectors."""
        if value is not None and any(
            item.device.type != "cpu" or item.dtype != torch.uint8 or item.ndim != 1
            for item in value
        ):
            raise ValueError("Invalid CUDA RNG state")
        return value


class TrainerCheckpoint(PydanticBaseModel):
    """Validate resumable training state stored alongside model weights.

    Attributes:
        trainer_state_dict (`CheckpointTrainerState`): Metric buffers and counters.
        optimizer_state_dict (`dict[str, Any]`): Optimizer groups and parameter state.
        lr_scheduler_state_dict (`LRSchedulerState`): Schedule and progress.
        rank_states (`dict[int, CheckpointRankState]`): Per-rank RNG and data state.
        config (`dict[str, int | str | None]`): Settings defining the sampler contract.

    Model validation checks that trainer and scheduler progress agree. With a
    validation context containing `config` and `total_steps`, it also checks
    compatibility with the receiving run before state restoration.
    """

    model_config = ConfigDict(
        arbitrary_types_allowed=True, strict=True, extra="forbid", revalidate_instances="always"
    )

    trainer_state_dict: CheckpointTrainerState
    optimizer_state_dict: dict[str, Any]
    lr_scheduler_state_dict: LRSchedulerState
    rank_states: dict[int, CheckpointRankState]
    config: dict[str, int | str | None]

    @model_validator(mode="after")
    def validate_run(self, info: ValidationInfo) -> Self:
        """Check progress consistency and optional receiving-run compatibility."""
        step = int(self.trainer_state_dict.step.item())
        schedule = self.lr_scheduler_state_dict
        if step > schedule.total_steps or schedule.completed_steps != step:
            raise ValueError("Checkpoint trainer and scheduler progress do not match")

        world_size = self.config.get("world_size")
        if type(world_size) is not int or world_size < 1:
            raise ValueError("Checkpoint world size must be a positive integer")
        if not self.rank_states or any(rank < 0 or rank >= world_size for rank in self.rank_states):
            raise ValueError("Checkpoint contains invalid rank states")
        for rank_state in self.rank_states.values():
            data_state = rank_state.data_state
            if data_state.get("batch_cursor") != step or set(data_state) - {
                "batch_cursor",
                "document_cursor",
            }:
                raise ValueError("Checkpoint sampler cursor and trainer progress do not match")

        if info.context is not None:
            if self.config != info.context["config"]:
                raise ValueError(
                    "Checkpoint dataset size, chunk cache, batch size, seed, input column or world size changed"
                )
            if schedule.total_steps != info.context["total_steps"]:
                raise ValueError(
                    f"Checkpoint plans {schedule.total_steps} updates, but this run plans "
                    f"{info.context['total_steps']}. Set max_steps so the run plans "
                    f"{schedule.total_steps} updates."
                )
            if info.context["rank"] not in self.rank_states:
                raise ValueError("Checkpoint has no state for this rank")
        return self


class TrainerState(nn.Module):
    """Accumulate device-resident counters and metrics as checkpointable buffers.

    A window runs from one log to the next. Loss means are weighted by valid target
    tokens. Gradient norm means are weighted by updates. Window resets preserve
    global step and token counts. The trainer supplies synchronized losses and token
    counts, and this rank's timings. State updates perform no communication.

    Args:
        world_size (`int`, *optional*, defaults to `1`): Ranks whose valid targets the
            token counts sum.
        peak_flops (`float`, *optional*): Peak FLOPs per second of one device, or `None`
            to log no MFU.
    """

    loss_sum: torch.Tensor
    loss_max: torch.Tensor
    grad_norm_sum: torch.Tensor
    grad_norm_max: torch.Tensor

    step: torch.Tensor
    total_tokens: torch.Tensor
    window_tokens: torch.Tensor
    window_steps: torch.Tensor

    window_seconds: torch.Tensor
    window_data_wait: torch.Tensor
    window_padded_tokens: torch.Tensor
    window_flops: torch.Tensor

    def __init__(self, *, world_size: int = 1, peak_flops: float | None = None) -> None:
        """Initialize scalar FP32 metric buffers and int64 counters to zero."""
        super().__init__()
        self.register_buffer("loss_sum", torch.zeros((), dtype=torch.float))
        self.register_buffer("loss_max", torch.zeros((), dtype=torch.float))
        self.register_buffer("grad_norm_sum", torch.zeros((), dtype=torch.float))
        self.register_buffer("grad_norm_max", torch.zeros((), dtype=torch.float))

        self.register_buffer("step", torch.zeros((), dtype=torch.int64))
        self.register_buffer("total_tokens", torch.zeros((), dtype=torch.int64))
        self.register_buffer("window_tokens", torch.zeros((), dtype=torch.int64))
        self.register_buffer("window_steps", torch.zeros((), dtype=torch.int64))

        self.register_buffer("window_seconds", torch.zeros((), dtype=torch.float))
        self.register_buffer("window_data_wait", torch.zeros((), dtype=torch.float))
        self.register_buffer("window_padded_tokens", torch.zeros((), dtype=torch.int64))
        self.register_buffer("window_flops", torch.zeros((), dtype=torch.float))

        self.world_size = world_size
        self.peak_flops = peak_flops

    def validate_state_dict(self, state_dict: Mapping[str, Any]) -> None:
        """Reject malformed counters and metric buffers without changing live state."""
        CheckpointTrainerState.model_validate(dict(state_dict))

    def load_state_dict(
        self, state_dict: Mapping[str, Any], strict: bool = True, assign: bool = False
    ) -> None:
        """Validate all buffers before restoring them with PyTorch's loading semantics."""
        self.validate_state_dict(state_dict)
        super().load_state_dict(state_dict, strict=strict, assign=assign)

    @torch.no_grad()
    def update(
        self,
        add_step: int,
        loss: torch.Tensor,
        grad_norm: torch.Tensor,
        tokens: torch.Tensor,
        *,
        seconds: float = 0.0,
        data_wait: float = 0.0,
        padded_tokens: int = 0,
        flops: float = 0.0,
    ) -> None:
        """Record one batch's detached metrics and increment progress.

        Args:
            add_step (`int`): Increment added to the global optimizer-step count.
            loss (`torch.Tensor`): Detached mean loss per rank, or a scalar locally.
            grad_norm (`torch.Tensor`): Scalar gradient norm before clipping.
            tokens (`torch.Tensor`): Valid target counts matching the loss shape.
            seconds (`float`, *optional*, defaults to `0.0`): Wall time of the update.
            data_wait (`float`, *optional*, defaults to `0.0`): Part of it spent waiting
                for the batch.
            padded_tokens (`int`, *optional*, defaults to `0`): Tokens in the batch, padding included.
            flops (`float`, *optional*, defaults to `0.0`): Model FLOPs of the batch.
        """
        loss, grad_norm = loss.detach(), grad_norm.detach()
        self.loss_sum.add_((loss * tokens).sum())
        self.loss_max.copy_(torch.maximum(loss.max(), self.loss_max))

        self.grad_norm_sum.add_(grad_norm)
        self.grad_norm_max.copy_(torch.maximum(grad_norm, self.grad_norm_max))

        self.step.add_(add_step)
        world_tokens = tokens.sum()
        self.total_tokens.add_(world_tokens)
        self.window_tokens.add_(world_tokens)
        self.window_steps.add_(1)

        self.window_seconds.add_(seconds)
        self.window_data_wait.add_(data_wait)
        self.window_padded_tokens.add_(padded_tokens)
        self.window_flops.add_(flops)

    def get_logging_metrics(self) -> dict[str, int | float]:
        """Return the window's metrics as host values.

        These are progress, loss and gradient-norm summaries, token counts, and
        throughput when the window was timed. Call after at least one update.
        Reading the values synchronizes the device.
        """
        step, mean_loss, max_loss, mean_grad, max_grad, seconds, data_wait, flops = torch.stack(
            (
                self.step,
                self.loss_sum / self.window_tokens.clamp_min(1),
                self.loss_max,
                self.grad_norm_sum / self.window_steps,
                self.grad_norm_max,
                self.window_seconds,
                self.window_data_wait,
                self.window_flops,
            )
        ).tolist()
        # Stacking with the FP32 means would make counts above 2**24 inexact; keep them int64.
        window_tokens, total_tokens, window_steps, padded_tokens = torch.stack(
            (self.window_tokens, self.total_tokens, self.window_steps, self.window_padded_tokens)
        ).tolist()

        metrics: dict[str, int | float] = {
            "global_step": step,
            "train/loss_mean": mean_loss,
            "train/loss_window_max": max_loss,
            "train/grad_norm_mean": mean_grad,
            "train/grad_norm_window_max": max_grad,
            "train/tokens": window_tokens,
            "train/total_tokens": total_tokens,
        }
        # Updates recorded without timings have no rates to report.
        if seconds <= 0:
            return metrics
        flops_per_second = flops / seconds
        metrics |= {
            "perf/step_seconds": seconds / window_steps,
            "perf/data_wait_percent": 100 * data_wait / seconds,
            "perf/tokens_per_second": window_tokens / self.world_size / seconds,
            "perf/padded_tokens_per_second": padded_tokens / seconds,
            "perf/tflops": flops_per_second / 1e12,
        }
        if self.peak_flops is not None:
            metrics["perf/mfu_percent"] = 100 * flops_per_second / self.peak_flops
        return metrics

    @torch.no_grad()
    def reset_window(self) -> None:
        """Clear window metrics and counts while preserving global progress."""
        for name in (
            "loss_sum",
            "loss_max",
            "grad_norm_sum",
            "grad_norm_max",
            "window_tokens",
            "window_steps",
            "window_seconds",
            "window_data_wait",
            "window_padded_tokens",
            "window_flops",
        ):
            getattr(self, name).zero_()

    @torch.no_grad()
    def reset_global(self) -> None:
        """Clear all metrics, the global step and the total target-token count."""
        self.reset_window()
        self.step.zero_()
        self.total_tokens.zero_()


class Trainer:
    """Train a causal model for one pass or `max_steps` updates on one device or across ranks.

    Construction moves the supplied model without casting its weights, builds
    the optimizer and scheduler, and creates the output directory. Each batch
    produces one optimizer update, including a final partial batch. In a
    distributed run, construct the trainer on every rank. Rank zero owns the W&B
    run. Call `trainer.run.finish()` after training or evaluation if the run exists.

    Args:
        config ([`training.TrainerConfig`]): Validated training and persistence settings.
        model ([`training.core.models.BaseModel`]):
            Model accepting a `Batch` and returning `[batch, sequence, vocabulary]`
            logits. Supply FP32 weights for the default BF16 autocast workflow.
        tokenizer (`TokenizersBackend`):
            Tokenizer configured with a padding token, padding side and maximum
            length. The collator applies padding, truncation and target shifting.
        dataset (`SafeLanceDataset` or `TokenChunkDataset`): Finite, indexable text rows, cached token chunks or packed rows of chunks.
        runtime ([`training.core.distributed.DistributedRuntime`] or `None`, *optional*):
            Distributed runtime. If `None`, detect ranks and device from the environment.
            For multiple ranks, initialize the process group with `distributed_run()`
            before constructing the trainer.

    Raises:
        `ValueError`: If the learning-rate schedule does not fit the planned updates.

    There is no gradient accumulation or automatic dtype
    conversion. Use a main-module guard when starting spawned loader workers.
    """

    def __init__(
        self,
        *,
        config: TrainerConfig,
        model: BaseModel,
        tokenizer: TokenizersBackend,
        dataset: SafeLanceDataset | TokenChunkDataset,
        runtime: DistributedRuntime | None = None,
    ) -> None:
        """Initialize tracking, device placement, optimization and checkpoint storage."""
        if isinstance(dataset, TokenChunkDataset):
            if dataset.chunk_length > tokenizer.model_max_length:
                raise ValueError("chunk_length exceeds tokenizer model_max_length")
            if dataset.manifest["input_column"] != config.input_column:
                raise ValueError("Chunk cache input column does not match Trainer config")
            digest = TokenChunkDataset.tokenizer_fingerprint(tokenizer)
            if dataset.manifest["tokenizer"] != digest:
                raise ValueError("Chunk cache tokenizer does not match Trainer tokenizer")
        self.max_tokens_per_device = config.max_tokens_per_device
        self.epochs = config.epochs
        if self.max_tokens_per_device is not None:
            if isinstance(dataset, TokenChunkDataset):
                raise ValueError(
                    "max_tokens_per_device packs text rows; TokenChunkDataset packs its own"
                )
            # Each truncated document must fit one row, and the row must fit the model.
            if tokenizer.model_max_length - 1 > self.max_tokens_per_device:
                raise ValueError(
                    f"Tokenizer model_max_length {tokenizer.model_max_length} does not fit "
                    f"max_tokens_per_device {self.max_tokens_per_device}; set model_max_length "
                    "to the document length"
                )
            if self.max_tokens_per_device > model.max_position_embeddings:
                raise ValueError(
                    "max_tokens_per_device exceeds the model's max_position_embeddings"
                )
        self.run_name = config.run_name
        self.seed = config.seed

        self.runtime = runtime if runtime is not None else DistributedRuntime.from_env()
        self.device = self.runtime.device
        if self.device.type == "cuda":
            torch.cuda.set_device(self.device)

        if self.runtime.enabled and not dist.is_initialized():
            raise RuntimeError(
                "Distributed runtime is not initialized. Use `distributed_run` context manager."
            )

        logging.basicConfig(
            level=logging.INFO,
            format=f"%(asctime)s %(levelname)s %(name)s rank:{self.runtime.rank} %(message)s",
            datefmt="%m-%d %H:%M:%S",
        )
        self.logger = logging.getLogger(__name__)
        self.output_dir: Path = (
            Path(config.output_dir)
            if config.output_dir is not None
            else Path.cwd().joinpath(".training-checkpoints").joinpath(config.run_name)
        )
        self.config = config
        self.run: Run | None = None
        # Rank zero: whether `run` continues the run of this directory's checkpoints.
        self._wandb_continued = False
        self._init_wandb_tracker(config)

        self.model = model.to(self.device)
        self.training_model = (
            DDP(self.model, device_ids=[self.device.index] if self.device.type == "cuda" else None)
            if self.runtime.enabled
            else self.model
        )

        self.tokenizer = tokenizer
        self.dataset = dataset
        self.ds_input_column = config.input_column
        self.batch_size = config.batch_size

        self.dataloader_prefetch_factor = config.dataloader_prefetch_factor
        self.dataloader_num_workers = config.dataloader_num_workers

        self.model_dtype = config.model_dtype
        self.max_norm = config.max_norm
        self.logging_steps = config.logging_steps

        self.total_steps = math.ceil(
            len(self.dataset) / (self.batch_size * self.runtime.world_size)
        )
        if self.max_tokens_per_device is not None:
            # Packed updates hold a varying number of rows, so max_steps sets the run length.
            assert config.max_steps is not None
            self.total_steps = config.max_steps
        elif config.max_steps is not None:
            # The schedule and the checkpoint check plan over the capped run.
            self.total_steps = min(self.total_steps, config.max_steps)
        optimizer_factory = OptimizerInterface.get_interface(type(config.optimizer_config))
        # The factory receives the model, so it can group parameters by role.
        self.optimizer: Optimizer = optimizer_factory(config.optimizer_config, self.model)
        self.lr_scheduler = StepLRScheduler(
            self.optimizer, config.lr_scheduler_config, self.total_steps
        )
        self.state = TrainerState(
            world_size=self.runtime.world_size,
            peak_flops=get_device_peak_flops(self.device, self.model_dtype),
        ).to(self.device)
        # Widths repeat and are bounded by the model's length limit.
        self.flops_per_token = functools.cache(self.model.num_flops_per_token)
        # Packed text: this rank's documents consumed by completed updates, and the sampler
        # that reports them.
        self._document_cursor = 0
        self._packing_sampler: TokenBudgetBatchSampler | None = None

        # torch compile method
        self.torch_compile: bool = config.torch_compile
        self.torch_compile_mode = config.torch_compile_mode
        # `compile_if_enabled` keeps the compiled `_calc_batch_loss` and `_clip_and_step` here.
        self._compiled_methods: dict[Callable[..., Any], Callable[..., Any]] = {}
        if self.torch_compile:
            # Compile in place, so training, DDP and evaluation all call the compiled model.
            self.model.compile(mode=self.torch_compile_mode)
            prepare_for_compile(self.optimizer, self.device)

        self.validation_tasks = config.validation_tasks
        self.validation_steps = config.validation_steps
        self.validation_limit = config.validation_limit
        self.validation_batch_tokens = config.validation_batch_tokens
        self._prepared_validation_tasks: dict[str, PreparedTask] = {}

        self.save_steps = config.save_steps
        self.save_total_limit = config.save_total_limit
        self.save_to_hub_repo = config.save_to_hub_repo
        self.overwrite_output_dir = config.overwrite_output_dir

        self.checkpoint_manager = CheckpointManager(
            self.output_dir,
            save_to_hub_repo=self.save_to_hub_repo,
            save_total_limit=self.save_total_limit,
            overwrite_output_dir=self.overwrite_output_dir,
            run=self.run,
            logger=self.logger,
        )
        if self.runtime.is_master:
            self.output_dir.mkdir(parents=True, exist_ok=True)

        self.runtime.barrier()
        if self.runtime.is_master:
            self.logger.info("Trainer initialized on %s", self.device)

    @master_broadcast
    def _init_wandb_tracker(self, config: TrainerConfig, *, continue_saved: bool = True) -> None:
        """Start the tracking run, continuing this directory's run when it has checkpoints.

        The run's ID is kept in `wandb_run_id.json` in the output directory, and each
        checkpoint's `flock.json` records the run as well. When the directory holds a
        checkpoint and one of them names a run in this project, that run continues with
        `resume="allow"`, so its curves go on from the checkpoint's `global_step`.
        If it cannot continue, a new run starts with the same name.
        """
        settings: dict[str, Any] = {
            "project": config.wandb_project,
            "entity": config.wandb_entity,
            "name": config.wandb_run_name,
            "mode": config.wandb_mode,
            "config": config.model_dump(),
        }
        saved = self._saved_wandb_run_id(config) if continue_saved else None
        run = None
        self._wandb_continued = False
        if saved is not None:
            try:
                run = wandb.init(id=saved, resume="allow", **settings)
                self._wandb_continued = True
                self.logger.info("Continuing W&B run %s", saved)
            except Exception:
                self.logger.warning(
                    "Could not continue W&B run %s; starting a new run", saved, exc_info=True
                )
        if run is None:
            run = wandb.init(**settings)
        self.run = run
        if config.wandb_mode != "disabled":
            self.output_dir.mkdir(parents=True, exist_ok=True)
            record = {"id": run.id, "project": run.project, "entity": run.entity}
            (self.output_dir / WANDB_RUN_ID_FILE).write_text(json.dumps(record) + "\n")
        run.define_metric("global_step")
        run.define_metric("train/*", step_metric="global_step")
        run.define_metric("perf/*", step_metric="global_step")
        run.define_metric("eval/*", step_metric="global_step")

    def _saved_wandb_run_id(self, config: TrainerConfig) -> str | None:
        """Return the ID of the run this directory's checkpoints belong to, if any.

        Read `wandb_run_id.json`, then the newest checkpoint's `flock.json`. A run in
        another project or entity does not count. Without a checkpoint, training starts
        over, and so does tracking.
        """
        checkpoints = CheckpointManager.list_checkpoints(self.output_dir)
        if not checkpoints:
            return None
        candidates: list[tuple[str | None, str | None, Any]] = []
        try:
            record = json.loads((self.output_dir / WANDB_RUN_ID_FILE).read_text())
            candidates.append((record.get("entity"), record.get("project"), record.get("id")))
        except OSError, ValueError, AttributeError:
            pass
        try:
            metadata = json.loads((checkpoints[-1] / "flock.json").read_text())
            entity, project, run_id = str(metadata.get("run") or "").split("/")
            candidates.append((entity, project, run_id))
        except OSError, ValueError, AttributeError:
            pass
        for entity, project, run_id in candidates:
            if (
                isinstance(run_id, str)
                and run_id
                and project == config.wandb_project
                and (config.wandb_entity is None or entity == config.wandb_entity)
            ):
                return run_id
        return None

    @master_broadcast
    def _restart_continued_wandb_tracker(self) -> None:
        """Start a new tracking run if the current one continues a saved run.

        Fresh training that overwrites a run's checkpoints starts its curves over too.
        Call on every rank.
        """
        if not self._wandb_continued:
            return
        if self.run is not None:
            self.run.finish()
        self._init_wandb_tracker(self.config, continue_saved=False)
        self.checkpoint_manager.run = self.run

    def _get_training_dataloader(self, skip_batches: int = 0) -> DataLoader:
        """Build a seeded, resumable loader with spawned workers and CUDA pinning.

        Packed text resumes from this rank's saved document cursor.
        """
        collator = LanceBatchCollator(
            self.tokenizer,
            self.ds_input_column,
            token_chunks=isinstance(self.dataset, TokenChunkDataset),
            packed_tokens=self.max_tokens_per_device,
        )
        sampler: ResumableBatchDataSampler | TokenBudgetBatchSampler
        if self.max_tokens_per_device is not None:
            sampler = TokenBudgetBatchSampler(
                dataset_size=len(self.dataset),
                lengths=DocumentLengths(self.dataset, self.tokenizer, self.ds_input_column),
                max_tokens=self.max_tokens_per_device,
                max_batches=self.total_steps,
                seed=self.seed,
                rank=self.runtime.rank,
                world_size=self.runtime.world_size,
                batch_cursor=skip_batches,
                document_cursor=self._document_cursor,
                epochs=self.epochs,
            )
            self._packing_sampler = sampler
        else:
            sampler = ResumableBatchDataSampler(
                batch_size=self.batch_size,
                dataset_size=len(self.dataset),
                shuffle=True,
                seed=self.seed,
                batch_cursor=skip_batches,
                rank=self.runtime.rank,
                world_size=self.runtime.world_size,
                yield_empty_last_batch=True if self.runtime.enabled else None,
                max_batches=self.total_steps,
            )

        return DataLoader(
            self.dataset,
            # this sampler does batching + shuffling, so we don't need to set batch_size or shuffle here
            batch_sampler=sampler,
            num_workers=self.dataloader_num_workers,
            collate_fn=collator.collate_fn,
            # lance multi-threads internally, so its best we not use fork
            multiprocessing_context="spawn" if self.dataloader_num_workers > 0 else None,
            # accelerate batch host to device transfers
            pin_memory=self.device.type == "cuda",
            prefetch_factor=self.dataloader_prefetch_factor,
            persistent_workers=self.dataloader_num_workers > 0,
            # Starting a resumed iterator must not consume the model's RNG stream.
            generator=torch.Generator().manual_seed(self.seed),
        )

    @compile_if_enabled
    def _calc_batch_loss(
        self, output: torch.Tensor, labels: torch.Tensor
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Return backward loss, detached per-rank mean losses and target counts.

        Logits have shape `[batch, sequence, vocabulary]`; labels have shape
        `[batch, sequence]` and are already shifted. Ignore `-100` targets and
        clamp the denominator to one so an all-ignored batch has zero loss.
        In DDP, gather metrics once and scale the local loss so averaged gradients
        match the global token mean. Without DDP, metrics remain scalar tensors.
        """
        # output is [B, T, V], labels is [B, T]
        num_tokens = (labels != -100).sum()

        loss_sum = F.cross_entropy(
            output.float().reshape(-1, output.shape[-1]),
            labels.reshape(-1),
            ignore_index=-100,
            reduction="sum",
        )

        # Keep normalization on-device; an all-ignored batch has zero loss/gradient.
        loss = loss_sum / num_tokens.clamp_min(1)
        losses, tokens = loss.detach(), num_tokens
        if self.runtime.enabled:
            # FP64 preserves batch counts through 2**53; accumulate counts as int64.
            metrics = torch.stack((losses.double(), tokens.double()))
            metrics_list = [torch.empty_like(metrics) for _ in range(self.runtime.world_size)]
            dist.all_gather(metrics_list, metrics)

            gathered = torch.stack(metrics_list)
            losses, tokens = gathered[:, 0], gathered[:, 1].long()

            # DDP averages gradients over ranks; weight each rank by its valid targets.
            scale = self.runtime.world_size * num_tokens / tokens.sum().clamp_min(1)
            loss = loss * scale.to(loss.dtype)

        return loss, losses, tokens

    def _autocast(self) -> torch.autocast:
        """Autocast to `model_dtype` on the training device; FP32 runs without autocast."""
        return torch.autocast(
            self.device.type,
            dtype=self.model_dtype,
            enabled=self.model_dtype != torch.float32,
        )

    def _set_seed(self) -> None:
        """Seed Python and PyTorch before starting or restoring training."""
        random.seed(self.seed + self.runtime.rank)
        torch.manual_seed(self.seed + self.runtime.rank)

    # `torch.compile` needs a function, so clipping and the optimizer step share this method.
    # Compiling `self.optimizer.step` in place would replace another object's method, which ty
    # rejects; moving this into the optimizer module would take much more work.
    @compile_if_enabled
    def _clip_and_step(self) -> torch.Tensor:
        """Clip gradients, update the parameters and return the gradient norm before clipping."""
        grad_norm = torch.nn.utils.clip_grad_norm_(self.model.parameters(), max_norm=self.max_norm)
        self.optimizer.step()
        return grad_norm

    def _inner_training_loop(self, dataloader: Iterable[Batch], start_step: int) -> None:
        """Update once per batch, then log, save and evaluate at configured intervals.

        Throughput timing includes evaluation and saving, but not setup.
        """
        update_start = fetch_start = perf_counter()
        for step, batch in enumerate(dataloader, start=start_step + 1):
            data_wait = perf_counter() - fetch_start
            padded_tokens = batch["input_ids"].numel()
            flops = self._batch_flops(batch)
            # Mark the step begin for CUDA Graphs if torch.compile is enabled.
            if self.torch_compile:
                torch.compiler.cudagraph_mark_step_begin()
            self.optimizer.zero_grad()

            batch = {k: v.to(self.device, non_blocking=True) for k, v in batch.items()}

            with (
                self._autocast(),
                # Ensure the compiled backward matches eager behavior by running backward outside autocast.
                functorch_config.patch(backward_pass_autocast="off"),
            ):
                output: torch.Tensor = self.training_model(batch)
                loss, losses, num_tokens = self._calc_batch_loss(output, batch["labels"])

            # TODO: try compiled autograd to capture the whole backward once the forward has no graph breaks (right now it still does), but the total effect is uncertainty.
            loss.backward()
            grad_norm = self._clip_and_step()

            log = step % self.logging_steps == 0 or step == self.total_steps
            if log and self.device.type == "cuda":
                # Logging synchronizes anyway; doing it before reading the clock makes the
                # window's time cover all of its updates.
                torch.cuda.synchronize(self.device)
            update_end = perf_counter()
            self.state.update(
                add_step=1,
                loss=losses,
                grad_norm=grad_norm,
                tokens=num_tokens,
                seconds=update_end - update_start,
                data_wait=data_wait,
                padded_tokens=padded_tokens,
                flops=flops,
            )
            update_start = update_end
            if self._packing_sampler is not None:
                # The cursor follows completed updates, so a save records where to resume.
                self._document_cursor = self._packing_sampler.document_cursor_after(step)

            if log:
                if self.runtime.is_master:
                    metrics_dict = self.state.get_logging_metrics() | self._learning_rates()
                    self._log_metrics(metrics_dict)
                self.state.reset_window()

            # Step after logging, so the logged rate is the one this update used.
            self.lr_scheduler.step()

            # Cleanup handles the final model save, so we only save at intervals here.
            if self.save_steps is not None and (step % self.save_steps == 0):
                self._save_model(step)

            if self.validation_steps and (
                step % self.validation_steps == 0 or step == self.total_steps
            ):
                self.evaluate()

            fetch_start = perf_counter()

    def _batch_flops(self, batch: Batch) -> float:
        """Estimate a batch's model FLOPs, with attention over each packed document."""
        cu_seq_lens = batch.get("cu_seq_lens")
        if cu_seq_lens is None:
            return self.flops_per_token(batch["input_ids"].shape[1]) * batch["input_ids"].numel()
        # Documents attend only within themselves, padding segments included.
        lengths = cu_seq_lens.diff().tolist()
        return sum(self.flops_per_token(length) * length for length in lengths if length > 0)

    def _learning_rates(self) -> dict[str, float]:
        """Return each parameter group's current learning rate, named by optimizer.

        A group may carry its own name, as when one optimizer combines several.
        """
        default = type(self.optimizer).__name__.lower()
        return {
            f"train/lr_{group.get('name', default)}": float(group["lr"])
            for group in self.optimizer.param_groups
        }

    def train(
        self,
        resume_from_checkpoint: bool | str | Path = False,
        *,
        init_from_checkpoint: str | Path | None = None,
    ) -> None:
        """Train one pass or `max_steps` updates, optionally restoring a checkpoint first.

        Args:
            resume_from_checkpoint (`bool`, `str` or `Path`, *optional*, defaults to `False`):
                With `True`, select the checkpoint with the latest `saved_at` in
                `flock.json`. A path selects a checkpoint folder explicitly.
                With `False`, reset counters and start from the current model weights.
            init_from_checkpoint (`str` or `Path`, *optional*):
                Start a new run from another run's checkpoint folder: see
                `init_from_checkpoint`. Only for a fresh start, not with
                `resume_from_checkpoint`.

        Raises:
            `ValueError`: If the dataset is empty, checkpoint settings are incompatible, or
                both `resume_from_checkpoint` and `init_from_checkpoint` are given.
            `RuntimeError`: If fresh training finds a nonempty output directory and
                `overwrite_output_dir` is false, or checkpoint weights do not match.
            `FileNotFoundError`: If automatic resume finds no checkpoint.

        In distributed runs, call this method on every rank. Each rank reads
        the checkpoint directly and restores its own RNG state and batch cursor.

        If saving is enabled, cleanup saves after progress at an off-interval
        step. In a distributed run, this final save requires a successful loop.
        Rank zero then waits for outstanding uploads. If `self.run` exists,
        finish it in your own `finally` block.
        """
        if self.total_steps == 0:
            raise ValueError("Training requires at least one batch from the dataloader")
        if resume_from_checkpoint and init_from_checkpoint is not None:
            raise ValueError(
                "init_from_checkpoint starts a new run; it cannot be combined with "
                "resume_from_checkpoint"
            )
        self.logger.info("Setting up trainer...")
        # Set random state at beginning of training to ensure reproducibility
        self._set_seed()

        if not resume_from_checkpoint:
            if (
                self.runtime.is_master
                and any(path.name != WANDB_RUN_ID_FILE for path in self.output_dir.iterdir())
                and not self.overwrite_output_dir
            ):
                raise RuntimeError(
                    f"Save directory {self.output_dir} is not empty. "
                    "Resume from a checkpoint or specify an empty directory."
                )
            self._restart_continued_wandb_tracker()
            self.state.reset_global()
            self._document_cursor = 0
            start_step = 0
            if init_from_checkpoint is not None:
                self.init_from_checkpoint(init_from_checkpoint)
            self.logger.info("Initializing training dataloader")
            dataloader = self._get_training_dataloader()
            self.logger.info(f"Dataloader with {len(dataloader)} steps loaded")
        else:
            self.logger.info("Resuming training from checkpoint")
            if resume_from_checkpoint is True:
                checkpoint = self.checkpoint_manager.latest_checkpoint()
            else:
                checkpoint = Path(resume_from_checkpoint)
            self.load_state_dict(
                self.checkpoint_manager.load_checkpoint(
                    checkpoint, self.model, validate_state=self.validate_state_dict
                )
            )
            start_step = int(self.state.step.item())
            dataloader = self._get_training_dataloader(skip_batches=start_step)
            self.logger.info(
                f"Resuming from step {start_step}, with {self.total_steps - start_step} steps remaining"
            )

        training_completed: bool = False
        try:
            self.model.train()
            self.logger.info("Starting training")
            self._inner_training_loop(dataloader, start_step)
            training_completed = True
        finally:
            if (
                self.save_steps
                and (not self.runtime.enabled or training_completed)
                and self.state.step % self.save_steps != 0
                # Ensure a crash-resumed checkpoint is not saved if no steps were completed
                and self.state.step > start_step
            ):
                self._save_model(int(self.state.step.item()))
            if self.runtime.is_master:
                self.checkpoint_manager.finish_checkpoint_uploads()

    @master_broadcast
    @torch.no_grad()
    def evaluate(self) -> None:
        """Score configured tasks and log metrics at the current global step.

        Prepare and cache tokenized requests on first use. Use the training
        autocast dtype, disabling autocast for FP32 evaluation. Restore every
        module's previous training mode even on failure. Return without logging
        if no tasks are configured. Log and skip `KeyError` or `FileExistsError`
        raised during preparation/scoring; propagate other errors.

        In distributed runs, call this method on every rank. Rank zero scores
        tasks and broadcasts completion or an exception. Metrics use
        `eval/<task>/<metric>` keys. No scores are returned.
        """
        if not self.validation_tasks:
            return

        step = int(self.state.step.item())
        scorer = ScoringModel(
            FlockCausalLM(self.model),
            self.tokenizer,
            name=f"{self.run_name}@step-{step}",
            batch_tokens=self.validation_batch_tokens,
        )

        # In eval mode, the model is not updated and dropout is disabled. We restore the original modes after evaluation.
        modes = [(module, module.training) for module in self.model.modules()]
        try:
            self.model.eval()
            # Prepare on the first evaluation, so disabled validation never loads data.
            # Keep token IDs on the host and reuse them at every subsequent step.
            for task in self.validation_tasks:
                if task not in self._prepared_validation_tasks:
                    self._prepared_validation_tasks[task] = prepare_task(
                        scorer, TASKS[task], limit=self.validation_limit
                    )
            # Match training precision without casting or copying the FP32 master weights.
            with self._autocast():
                results = {
                    task: score_prepared(scorer, self._prepared_validation_tasks[task])
                    for task in self.validation_tasks
                }
        except (FileExistsError, KeyError) as e:
            self.logger.error(f"Error during evaluation, skipping: {e}")
            return
        finally:
            for module, training in modes:
                module.training = training

        log_dict = {"global_step": step}
        for task_key, score_dict in results.items():
            for metric_key, score in score_dict.metrics.items():
                log_dict[f"eval/{task_key}/{metric_key}"] = score

        self._log_metrics(log_dict)

    @master_only
    def _log_metrics(self, metrics_dict: dict[str, int | float]) -> None:
        """Log a message to the trainer's logger and W&B run if available."""
        self.logger.info(metrics_dict)
        if self.run is not None:
            self.run.log(metrics_dict)

    def _save_model(self, step: int, blocking: bool = False) -> None:
        """Gather rank-local resume state, then save the checkpoint on rank zero.

        Every rank must call at the same step. Only RNG and sampler state cross
        the process group; replicated weights and optimizer state are saved once.

        Args:
            step (`int`): Global step used for the checkpoint folder name.
        """
        state = None
        try:
            state = self.state_dict()
        except Exception:
            self.logger.exception("Error capturing checkpoint state")
        rank_state = state["rank_states"][self.runtime.rank] if state is not None else None
        rank_states = [rank_state]
        if self.runtime.enabled:
            rank_states = [None] * self.runtime.world_size if self.runtime.is_master else None
            dist.gather_object(rank_state, rank_states, dst=0)
        if self.runtime.is_master:
            if state is None or rank_states is None or any(value is None for value in rank_states):
                self.logger.error("Skipping checkpoint: a rank could not capture its resume state")
            else:
                state["rank_states"] = dict(enumerate(rank_states))
                self.checkpoint_manager.save_model(
                    step, self.model, training_state=state, blocking=blocking
                )
        self.runtime.barrier()

    def state_dict(self) -> dict[str, Any]:
        """Return shared training state and this rank's RNG and sampler state.

        Model weights are saved separately. State tensors can share storage
        with live objects; serialize immediately rather than keeping this as an
        immutable in-memory snapshot. This method performs no communication.
        Scheduled saves gather the rank-local records before rank zero writes.
        """
        return {
            "trainer_state_dict": self.state.state_dict(),
            "optimizer_state_dict": self.optimizer.state_dict(),
            "lr_scheduler_state_dict": self.lr_scheduler.state_dict(),
            "rank_states": {
                self.runtime.rank: {
                    "cpu_rng_state": torch.get_rng_state(),
                    "cuda_rng_state": (
                        torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None
                    ),
                    "python_rng_state": random.getstate(),
                    "data_state": self._data_state(),
                }
            },
            "config": self._run_contract(),
        }

    def _data_state(self) -> dict[str, int]:
        """Return this rank's sampler cursors after the completed updates."""
        state = {"batch_cursor": int(self.state.step.item())}
        if self.max_tokens_per_device is not None:
            state["document_cursor"] = self._document_cursor
        return state

    def _run_contract(self) -> dict[str, int | str | None]:
        """Return the settings a checkpoint's data order depends on.

        Packed text adds its budget, document length and tokenizer, which decide where
        each update's documents end. Other runs keep their earlier keys.
        """
        contract: dict[str, int | str | None] = {
            "chunk_fingerprint": (
                self.dataset.fingerprint if isinstance(self.dataset, TokenChunkDataset) else None
            ),
            "dataset_size": len(self.dataset),
            "batch_size": self.batch_size,
            "seed": self.seed,
            "input_column": self.ds_input_column,
            "world_size": self.runtime.world_size,
        }
        if self.max_tokens_per_device is not None:
            contract["max_tokens_per_device"] = self.max_tokens_per_device
            contract["document_length"] = self.tokenizer.model_max_length
            contract["tokenizer"] = TokenChunkDataset.tokenizer_fingerprint(self.tokenizer)
            # Single-pass checkpoints predate this key.
            if self.epochs != 1:
                contract["epochs"] = self.epochs
        return contract

    def validate_state_dict(
        self, state: Mapping[str, Any] | TrainerCheckpoint
    ) -> TrainerCheckpoint:
        """Validate the run contract and delegate component checks without changing state.

        Args:
            state (`Mapping[str, Any]` or `TrainerCheckpoint`): Saved training state.

        Returns:
            `TrainerCheckpoint`: Validated state ready for restoration.

        Raises:
            `ValueError`: If data, progress, optimizer or scheduler settings differ.
        """
        if not state:
            raise ValueError("Checkpoint has no training state")
        checkpoint = TrainerCheckpoint.model_validate(
            state,
            context={
                "config": self._run_contract(),
                "total_steps": self.total_steps,
                "rank": self.runtime.rank,
            },
        )
        data_state = checkpoint.rank_states[self.runtime.rank].data_state
        if (self.max_tokens_per_device is not None) != ("document_cursor" in data_state):
            raise ValueError("Checkpoint document cursor does not match this run's packing")
        cuda_rng = checkpoint.rank_states[self.runtime.rank].cuda_rng_state
        if (
            torch.cuda.is_available()
            and cuda_rng is not None
            and len(cuda_rng) != torch.cuda.device_count()
        ):
            raise ValueError("Checkpoint CUDA RNG device count changed for this rank")
        self.lr_scheduler.validate_state_dict(checkpoint.lr_scheduler_state_dict.model_dump())

        self.state.validate_state_dict(checkpoint.trainer_state_dict.model_dump())
        saved_groups = checkpoint.optimizer_state_dict["param_groups"]
        current_groups = self.optimizer.param_groups
        if len(saved_groups) != len(current_groups):
            raise ValueError("Checkpoint optimizer parameter groups do not match this run")
        for index, (saved, current) in enumerate(zip(saved_groups, current_groups, strict=True)):
            if len(saved["params"]) != len(current["params"]):
                raise ValueError(
                    f"Checkpoint optimizer parameter group {index} size does not match this run"
                )
            # The current LR depends on progress; original LRs are checked by the scheduler.
            # Compiled CUDA runs turn `capturable` on, so it may differ between runs.
            ignored = ("params", "lr", "capturable")
            saved_settings = {key: value for key, value in saved.items() if key not in ignored}
            current_settings = {key: value for key, value in current.items() if key not in ignored}
            if saved_settings != current_settings:
                raise ValueError(
                    f"Checkpoint optimizer parameter group {index} settings do not match this run"
                )
        return checkpoint

    def load_state_dict(self, state: Mapping[str, Any] | TrainerCheckpoint) -> None:
        """Validate and restore training state without loading model weights.

        Args:
            state (`dict[str, Any]` or `TrainerCheckpoint`): State from
                `state_dict` or a deserialized checkpoint.

        Raises:
            `ValueError`: If progress, data, optimizer or scheduler settings differ.

        Selects this rank's sampler and RNG record from a shared checkpoint.
        Loading performs no communication. Logs a warning when CUDA
        is available but the checkpoint has no CUDA RNG state.
        """
        checkpoint = self.validate_state_dict(state)

        self.state.load_state_dict(checkpoint.trainer_state_dict.model_dump())
        self.optimizer.load_state_dict(checkpoint.optimizer_state_dict)
        self.lr_scheduler.load_state_dict(checkpoint.lr_scheduler_state_dict.model_dump())

        rank_state = checkpoint.rank_states[self.runtime.rank]
        self._document_cursor = rank_state.data_state.get("document_cursor", 0)
        torch.set_rng_state(rank_state.cpu_rng_state)
        random.setstate(rank_state.python_rng_state)
        if torch.cuda.is_available():
            if rank_state.cuda_rng_state is not None:
                torch.cuda.set_rng_state_all(rank_state.cuda_rng_state)
            else:
                self.logger.warning(
                    "CUDA is available but no CUDA RNG state was found in the loaded trainer state."
                )

    def init_from_checkpoint(self, checkpoint: str | Path) -> None:
        """Load another run's model weights and optimizer state into this fresh run.

        Everything else stays as this run configures it: the step and token counters, the
        learning-rate schedule, the data order and the tracking run start over. Each
        optimizer group keeps this run's settings (learning rate, weight decay, betas,
        momentum and so on); only the per-parameter state, such as AdamW's moments and
        step count or Muon's momentum buffer, comes from the checkpoint.
        `train(init_from_checkpoint=...)` calls this after resetting progress.

        Args:
            checkpoint (`str` or `Path`): Checkpoint folder with an optimizer state.

        Raises:
            `ValueError`: If the checkpoint has no optimizer state, its parameter groups do
                not match this run's, or its model does not match. Nothing changes then.

        Call on every rank; each rank reads the checkpoint itself.
        """
        optimizer_state = self.checkpoint_manager.load_checkpoint(
            checkpoint, self.model, validate_state=self._validate_init_state
        )
        settings = [
            {key: value for key, value in group.items() if key != "params"}
            for group in self.optimizer.param_groups
        ]
        self.optimizer.load_state_dict(optimizer_state)
        # Loading replaces each group's settings with the checkpoint's, its last learning
        # rate included. Put this run's back; the scheduler's base rates are this run's too.
        for group, own in zip(self.optimizer.param_groups, settings, strict=True):
            params = group["params"]
            group.clear()
            group.update(own, params=params)
        self.lr_scheduler.load_state_dict(self.lr_scheduler.state_dict() | {"completed_steps": 0})
        self.logger.info(
            "Initialized weights and optimizer state from %s; learning rates %s",
            checkpoint,
            self.lr_scheduler.get_last_lr(),
        )

    def _validate_init_state(self, state: Mapping[str, Any]) -> dict[str, Any]:
        """Return a checkpoint's optimizer state if it fits this run's optimizer.

        Groups must match in number, name and size, and each state tensor that is not a
        scalar must have its parameter's shape. Other training state is ignored.
        """
        optimizer_state = state.get("optimizer_state_dict")
        if not optimizer_state:
            raise ValueError(
                "Checkpoint has no optimizer state; init_from_checkpoint needs the weights "
                "and the optimizer state"
            )
        saved_groups = optimizer_state["param_groups"]
        current_groups = self.optimizer.param_groups
        if len(saved_groups) != len(current_groups):
            raise ValueError(
                f"Checkpoint optimizer has {len(saved_groups)} parameter groups, this run "
                f"has {len(current_groups)}"
            )
        saved_state = optimizer_state["state"]
        for index, (saved, current) in enumerate(zip(saved_groups, current_groups, strict=True)):
            if saved.get("name") != current.get("name") or len(saved["params"]) != len(
                current["params"]
            ):
                raise ValueError(
                    f"Checkpoint optimizer parameter group {index} ({saved.get('name')}, "
                    f"{len(saved['params'])} parameters) does not match this run's "
                    f"({current.get('name')}, {len(current['params'])} parameters)"
                )
            for key, param in zip(saved["params"], current["params"], strict=True):
                for name, value in saved_state.get(key, {}).items():
                    if (
                        isinstance(value, torch.Tensor)
                        and value.ndim > 0
                        and value.shape != param.shape
                    ):
                        raise ValueError(
                            f"Checkpoint optimizer state {name} of parameter {key} has shape "
                            f"{tuple(value.shape)}, but the parameter has {tuple(param.shape)}"
                        )
        return dict(optimizer_state)
