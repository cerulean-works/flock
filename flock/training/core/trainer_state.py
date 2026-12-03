import random
from collections.abc import Mapping
from typing import Any, Self

import torch
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, ValidationInfo, field_validator, model_validator
from torch import nn

from flock.training.core.lr_scheduler import LRSchedulerState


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
        data_state (`dict[str, int]`): Completed global batches in `batch_cursor`.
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
        wandb_run_id (`str`, *optional*): W&B run the checkpoint was logged to, which a
            resume continues. Absent from checkpoints saved before runs were recorded.
        wandb_run_step (`int`, *optional*): History rows the run had logged at the save; a
            resume rewinds the run to them.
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
    wandb_run_id: str | None = None
    wandb_run_step: int | None = Field(default=None, ge=0)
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
            if rank_state.data_state != {"batch_cursor": step}:
                raise ValueError("Checkpoint sampler cursor and trainer progress do not match")

        if info.context is not None:
            if self.config != info.context["config"]:
                raise ValueError(
                    "Checkpoint dataset size, batch size, seed, input column or world size changed"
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
