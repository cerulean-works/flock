import functools
import logging
import math
import random
from collections.abc import Callable, Iterable, Mapping
from contextlib import nullcontext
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
from pydantic import ConfigDict, Field, field_validator, model_validator
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.optim import Optimizer
from torch.utils.data import DataLoader
from transformers import TokenizersBackend
from wandb import Run

from flock.eval.model import DEFAULT_BATCH_TOKENS, FlockCausalLM, ScoringModel
from flock.eval.run import PreparedTask, prepare_task, score_prepared, score_suites
from flock.eval.tasks import SUITES, TASKS, GenerativeTask
from flock.eval.tasks.suite import by_name
from flock.training.core.checkpoint import CheckpointManager
from flock.training.core.compilation import compile_if_enabled
from flock.training.core.datasets.collators import LanceBatchCollator
from flock.training.core.datasets.samplers import BasicBatchSampler
from flock.training.core.datasets.utils import Batch, split_batch
from flock.training.core.distributed import DistributedRuntime, master_broadcast, master_only
from flock.training.core.lr_scheduler import LRSchedulerConfig, StepLRScheduler
from flock.training.core.models import BaseModel
from flock.training.core.optimizers import OptimizerConfig, OptimizerInterface, prepare_for_compile
from flock.training.core.trainer_state import TrainerCheckpoint, TrainerState
from flock.training.core.utils import get_compute_device_peak_flops


class TrainerConfig(PydanticBaseModel):
    """Configure one shuffled pass, or its first `max_steps` updates, with tracking and saves.

    Fields are frozen after validation; nested lists are still mutable. Unknown
    fields are rejected. Positive intervals count optimizer updates, not tokens.

    Args:
        run_name (`str`):
            Name used for the default checkpoint directory and evaluation labels.
            This is not passed to `wandb.init` as the tracking run's name.
        input_column (`str`): Text column read from each Lance row.
        batch_size (`int`): Positive number of dataset rows per rank per optimizer update.
        micro_batches (`int`, *optional*, defaults to `1`): Passes each rank's batch is cut into, each a forward and backward over whole documents (packed) or rows, before one optimizer update. Each part is cut at the document boundary nearest an equal share of the batch's positions. The update, its rows and every count stay those of the whole batch, so this trades time for memory and nothing else. At most `batch_size`; above one, it needs a compile mode without CUDA graphs.
        ddp_bucket_cap_mb (`int`, *optional*, defaults to `256`): Positive gradient bucket capacity in MiB for DDP.
        max_steps (`int`, *optional*):
            Positive cap on optimizer updates. The run ends at the cap, or at the end of
            the pass if that comes first. Fractional schedule times are fractions of the
            capped run; a schedule whose update counts exceed it is rejected when the
            trainer is built.
        pack_sequences (`bool`, *optional*, defaults to `True`): Lay each batch's
            documents end to end in one row instead of padding them, with attention
            kept inside each document. Needs a varlen attention implementation such as
            `flash_attention_3`; models running `sdpa` must set it to `False`.
        optimizer_config (`OptimizerConfig`):
            Optimizer settings: `AdamWConfig`, or `MuonConfig` for Muon with a companion.
        lr_scheduler_config (`LRSchedulerConfig`): Learning-rate timeframes and interpolation.
        dataloader_prefetch_factor (`int`, *optional*, defaults to `4`):
            Positive batches prefetched per worker. Must be `None` with zero workers.
            With workers, `None` uses PyTorch's default.
        dataloader_num_workers (`int`, *optional*, defaults to `4`):
            Nonnegative number of spawned loader processes per rank.
        validation_tasks (`list[str]`, *optional*, defaults to `[]`):
            Registered evaluation task keys, except generative tasks, which a Flock model can't score. An empty list skips evaluation.
        validation_steps (`int`, *optional*):
            Positive evaluation interval. Also evaluates at the final update when set.
        validation_limit (`int`, *optional*): Positive document limit per task.
        validation_batch_tokens (`int`, *optional*, defaults to `32768`):
            Positive padded-token budget per scoring batch. One request can exceed it.
        wandb_project (`str`): Project passed to `wandb.init` on rank zero when training or
            evaluation starts. Resuming a checkpoint rewinds the run it was saved from to the
            save and continues it.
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
            Hub model, `org/path` or `project:path`. Each new checkpoint starts an asynchronous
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
        z_loss_weight (`float`, *optional*, defaults to `1e-5`):
            Finite, nonnegative weight on the z-loss, the mean squared log of the softmax
            normalizer over valid targets, which keeps output logits from drifting large.
            It is added to the loss being optimized; the logged loss stays cross-entropy.
            Zero disables it.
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
    micro_batches: int = Field(default=1, gt=0)
    ddp_bucket_cap_mb: int = Field(default=256, gt=0)
    max_steps: int | None = Field(default=None, gt=0)
    pack_sequences: bool = Field(default=True)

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
    z_loss_weight: float = Field(default=10**-5, ge=0, allow_inf_nan=False)

    logging_steps: int = Field(default=10, gt=0)
    seed: int = 42

    @field_validator("validation_tasks")
    @classmethod
    def validate_tasks(cls, tasks: list[str]) -> list[str]:
        """Reject task keys absent from the evaluation registry, generative tasks and held-out ones."""
        if any(task not in TASKS for task in tasks):
            raise ValueError(
                f"Invalid validation task(s) specified. Supported tasks are: {list(TASKS.keys())}"
            )
        # Validation scores the Flock model itself, which keeps no key-value cache to decode with.
        generative = [task for task in tasks if isinstance(TASKS[task], GenerativeTask)]
        if generative:
            raise ValueError(
                f"Generative tasks can't be validated during training: {generative}. "
                "Export a checkpoint and score it with `flock eval run` instead."
            )
        # OLMo 3's held-out benchmarks are reported on a finished model and never steer a run.
        held_out = {task.name for task in SUITES["heldout"].tasks}
        reported_only = [task for task in tasks if task in held_out]
        if reported_only:
            raise ValueError(
                f"Held-out tasks are reported only and can't be validated: {reported_only}"
            )
        return tasks

    @model_validator(mode="after")
    def validate_dataloader(self) -> Self:
        """Require disabled prefetching when loading in the training process."""
        if self.dataloader_num_workers == 0 and self.dataloader_prefetch_factor is not None:
            raise ValueError(
                "dataloader_prefetch_factor must be None when dataloader_num_workers is 0"
            )
        return self

    @model_validator(mode="after")
    def validate_micro_batches(self) -> Self:
        """Require a batch that can fill every micro-batch, and no CUDA graphs across them."""
        if self.micro_batches > self.batch_size:
            raise ValueError("micro_batches must not exceed batch_size")
        # A graph replay writes into the same memory each pass, which may hold the gradients the
        # earlier micro-batches built up.
        graphs = self.torch_compile and self.torch_compile_mode in (
            "reduce-overhead",
            "max-autotune",
        )
        if self.micro_batches > 1 and graphs:
            raise ValueError("micro_batches above one needs a compile mode without CUDA graphs")
        return self


class Trainer:
    """Train a causal model for one pass or `max_steps` updates on one device or across ranks.

    Construction moves the supplied model without casting its weights, builds
    the optimizer and scheduler, and creates the output directory. Each batch
    produces one optimizer update, including a final partial batch. In a
    distributed run, construct the trainer on every rank. Rank zero owns the W&B
    run, which starts with the first call to `train()` or `evaluate()`. Call
    `trainer.run.finish()` after training or evaluation if the run exists.

    Args:
        config ([`training.TrainerConfig`]): Validated training and persistence settings.
        model ([`training.core.models.BaseModel`]):
            Model accepting a `Batch` and returning `[batch, sequence, vocabulary]`
            logits. Supply FP32 weights for the default BF16 autocast workflow.
        tokenizer (`TokenizersBackend`):
            Tokenizer configured with a padding token, padding side and maximum
            length. The collator applies padding, truncation and target shifting.
        dataset (`SafeLanceDataset`): Finite, indexable text rows.
        runtime ([`training.core.distributed.DistributedRuntime`] or `None`, *optional*):
            Distributed runtime. If `None`, detect ranks and device from the environment.
            For multiple ranks, initialize the process group with `distributed_run()`
            before constructing the trainer.

    Raises:
        `ValueError`: If the learning-rate schedule does not fit the planned updates,
            or `pack_sequences` is set for a model running SDPA attention.

    There is no automatic dtype conversion. Use a main-module guard when starting spawned loader workers.
    """

    def __init__(
        self,
        *,
        config: TrainerConfig,
        model: BaseModel,
        tokenizer: TokenizersBackend,
        dataset: SafeLanceDataset,
        runtime: DistributedRuntime | None = None,
    ) -> None:
        """Initialize device placement, optimization and checkpoint storage."""
        # SDPA turns a packed row into a dense [length, length] mask and attends over all
        # of it, which costs more than padding the batch.
        if config.pack_sequences and getattr(model.config, "attn_implementation", None) == "sdpa":
            raise ValueError(
                "pack_sequences needs a varlen attention implementation such as "
                "flash_attention_3; with sdpa, set pack_sequences=False"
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
        # Started by `train()` or `evaluate()`, so a resume can continue the checkpoint's run.
        self.run: Run | None = None
        # The run to continue, restored from a checkpoint; rank zero's run once it starts.
        self.wandb_run_id: str | None = None
        # History rows the restored run had logged when the checkpoint was saved.
        self.wandb_run_step: int | None = None
        self.config = config

        self.model = model.to(self.device)
        self.training_model = (
            DDP(
                self.model,
                device_ids=[self.device.index] if self.device.type == "cuda" else None,
                bucket_cap_mb=config.ddp_bucket_cap_mb,
            )
            if self.runtime.enabled
            else self.model
        )

        self.tokenizer = tokenizer
        self.dataset = dataset
        self.ds_input_column = config.input_column
        self.batch_size = config.batch_size
        self.micro_batches = config.micro_batches
        self.pack_sequences = config.pack_sequences

        self.dataloader_prefetch_factor = config.dataloader_prefetch_factor
        self.dataloader_num_workers = config.dataloader_num_workers

        self.model_dtype = config.model_dtype
        self.max_norm = config.max_norm
        self.z_loss_weight = config.z_loss_weight
        self.logging_steps = config.logging_steps

        self.total_steps = math.ceil(
            len(self.dataset) / (self.batch_size * self.runtime.world_size)
        )
        if config.max_steps is not None:
            # The schedule and the checkpoint check plan over the capped run.
            self.total_steps = min(self.total_steps, config.max_steps)
        optimizer_factory = OptimizerInterface.get_interface(type(config.optimizer_config))
        embeddings = [m.weight for m in self.model.modules() if isinstance(m, torch.nn.Embedding)]
        self.optimizer: Optimizer = optimizer_factory(
            config.optimizer_config, self.model.parameters(), embeddings=embeddings
        )
        self.lr_scheduler = StepLRScheduler(
            self.optimizer, config.lr_scheduler_config, self.total_steps
        )
        self.state = TrainerState(
            world_size=self.runtime.world_size,
            peak_flops=get_compute_device_peak_flops(self.device, self.model_dtype),
        ).to(self.device)
        # Widths repeat and are bounded by the model's length limit.
        self.flops_per_token = functools.cache(self.model.num_flops_per_token)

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
        # The registry's suites whose tasks are all validated, each after its members, scored
        # at every validation as `flock eval` scores them.
        suites = []
        for suite in SUITES.values():
            if {task.name for task in suite.tasks} <= set(self.validation_tasks):
                suites.extend(suite.suites)
        self.validation_suites = list(by_name(suites).values())

        self.output_dir: Path = (
            Path(config.output_dir)
            if config.output_dir is not None
            else Path.cwd().joinpath(".training-checkpoints").joinpath(self.run_name)
        )
        self.save_steps = config.save_steps
        self.save_total_limit = config.save_total_limit
        self.save_to_hub_repo = config.save_to_hub_repo
        self.overwrite_output_dir = config.overwrite_output_dir

        self.checkpoint_manager = CheckpointManager(
            self.output_dir,
            save_to_hub_repo=self.save_to_hub_repo,
            save_total_limit=self.save_total_limit,
            overwrite_output_dir=self.overwrite_output_dir,
            logger=self.logger,
        )
        if self.runtime.is_master:
            self.output_dir.mkdir(parents=True, exist_ok=True)

        self.runtime.barrier()
        if self.runtime.is_master:
            self.logger.info("Trainer initialized on %s", self.device)

    @master_only
    def _init_wandb_tracker(self) -> None:
        """Start the W&B run on rank zero, or rewind the restored one; keep an open run.

        A restored run is rewound to the checkpoint, dropping what it logged after the save,
        so the resumed updates replace it. If it can't be rewound, a new run starts.
        """
        run_id, step = self.wandb_run_id, self.wandb_run_step

        if self.run is not None:
            if run_id is not None and run_id != self.run.id:
                self.logger.warning(
                    "Checkpoint was logged to W&B run %s; continuing open run %s",
                    run_id,
                    self.run.id,
                )

            self.wandb_run_id = self.run.id
            return

        start = functools.partial(
            wandb.init,
            project=self.config.wandb_project,
            mode=self.config.wandb_mode,
            config=self.config.model_dump(),
        )
        if run_id is not None:
            try:
                # Keep rows up to the last one logged before the save.
                self.run = (
                    start(resume_from=f"{run_id}?_step={step - 1}")
                    if step is not None and step > 0
                    else start(id=run_id, resume="allow")
                )
            except wandb.Error:
                self.logger.exception("Could not continue W&B run %s; starting a new run", run_id)
        if self.run is None:
            self.run = start()

        self.wandb_run_id = self.run.id
        # Checkpoint provenance and Hub uploads point at this run.
        self.checkpoint_manager.run = self.run
        self.run.define_metric("global_step")
        self.run.define_metric("train/*", step_metric="global_step")
        self.run.define_metric("perf/*", step_metric="global_step")
        self.run.define_metric("eval/*", step_metric="global_step")

    def _get_training_dataloader(self, skip_batches: int = 0) -> DataLoader:
        """Build a seeded, resumable loader with spawned workers and CUDA pinning."""
        collator = LanceBatchCollator(
            self.tokenizer, self.ds_input_column, pack_sequences=self.pack_sequences
        )
        sampler = BasicBatchSampler(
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
        The backward loss adds the weighted z-loss; the reported losses are
        cross-entropy alone.
        In DDP, gather metrics once and scale the local loss so averaged gradients
        match the global token mean. Without DDP, metrics remain scalar tensors.
        """
        # output is [B, T, V], labels is [B, T]
        num_tokens = (labels != -100).sum()

        logits = output.float().reshape(-1, output.shape[-1])
        targets = labels.reshape(-1)
        loss_sum = F.cross_entropy(logits, targets, ignore_index=-100, reduction="sum")

        # Keep normalization on-device; an all-ignored batch has zero loss/gradient.
        denominator = num_tokens.clamp_min(1)
        loss = loss_sum / denominator
        losses, tokens = loss.detach(), num_tokens

        if self.z_loss_weight > 0:
            # PaLM's z-loss: push each valid target's log normalizer toward zero.
            log_z = torch.logsumexp(logits, dim=-1)
            z_loss_sum = torch.where(targets != -100, log_z.square(), 0).sum()
            loss = loss + self.z_loss_weight * z_loss_sum / denominator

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

    def _forward_backward(
        self, batch: Batch, loss_scale: torch.Tensor | None = None
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Move one batch to the device, run its forward and backward passes and return its per-rank mean losses and target counts.

        Args:
            batch (`Batch`): The batch, on the host.
            loss_scale (`torch.Tensor`, *optional*): Factor applied to the loss before the backward pass; `None` leaves it as is.
        """
        inputs = {k: v.to(self.device, non_blocking=True) for k, v in batch.items()}
        with (
            self._autocast(),
            # Ensure the compiled backward matches eager behavior by running backward outside
            # autocast.
            functorch_config.patch(backward_pass_autocast="off"),
        ):
            output: torch.Tensor = self.training_model(inputs)
            loss, losses, num_tokens = self._calc_batch_loss(output, inputs["labels"])
        if loss_scale is not None:
            loss = loss * loss_scale
        # TODO: try compiled autograd to capture the whole backward once the forward has no graph
        # breaks (right now it still does), but the total effect is uncertainty.
        loss.backward()
        return losses, num_tokens

    def _compute_gradients(self, batch: Batch) -> tuple[torch.Tensor, torch.Tensor]:
        """Build the update's gradients over `micro_batches` parts of the batch and return its per-rank mean losses and target counts.

        Each part's loss is a mean over its targets on all ranks, so it is weighted by its share of the update's targets on all ranks, and the summed gradient is the whole batch's. In DDP, gradients are reduced once, after the last part.
        """
        if self.micro_batches == 1:
            return self._forward_backward(batch)
        parts = split_batch(batch, self.micro_batches)
        counts = torch.stack([(part["labels"] != -100).sum() for part in parts]).to(self.device)
        if self.runtime.enabled:
            dist.all_reduce(counts)
        shares = counts / counts.sum().clamp_min(1)
        ddp = isinstance(self.training_model, DDP)
        passes = []
        for index, (part, share) in enumerate(zip(parts, shares, strict=True)):
            # DDP reduces gradients between ranks on the last part's backward only.
            last = index == len(parts) - 1
            with nullcontext() if last or not ddp else self.training_model.no_sync():
                passes.append(self._forward_backward(part, loss_scale=share))
        losses = torch.stack([loss for loss, _ in passes])
        tokens = torch.stack([count for _, count in passes])
        total = tokens.sum(0)
        # Each rank's mean loss over the update: its parts' means weighted by their targets.
        return (losses * tokens).sum(0) / total.clamp_min(1), total

    def _inner_training_loop(self, dataloader: Iterable[Batch], start_step: int) -> None:
        """Update once per batch, then log, save and evaluate at configured intervals.

        Throughput timing includes evaluation and saving, but not setup.
        """
        update_start = fetch_start = perf_counter()
        for step, batch in enumerate(dataloader, start=start_step + 1):
            data_wait = perf_counter() - fetch_start
            rows, width = batch["input_ids"].shape
            padded_tokens = rows * width
            # Attention spans one document of a packed row, or one whole padded row.
            spans = (
                batch["cu_seq_lens"].diff().tolist() if "cu_seq_lens" in batch else [width] * rows
            )
            flops = sum(self.flops_per_token(span) * span for span in spans)
            # Mark the step begin for CUDA Graphs if torch.compile is enabled.
            if self.torch_compile:
                torch.compiler.cudagraph_mark_step_begin()
            self.optimizer.zero_grad()
            losses, num_tokens = self._compute_gradients(batch)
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

    def _learning_rates(self) -> dict[str, float]:
        """Return each parameter group's current learning rate, named by optimizer.

        A group may carry its own name, as when one optimizer combines several.
        """
        default = type(self.optimizer).__name__.lower()
        return {
            f"train/lr_{group.get('name', default)}": float(group["lr"])
            for group in self.optimizer.param_groups
        }

    def train(self, resume_from_checkpoint: bool | str | Path = False) -> None:
        """Train one pass or `max_steps` updates, optionally restoring a checkpoint first.

        Args:
            resume_from_checkpoint (`bool`, `str` or `Path`, *optional*, defaults to `False`):
                With `True`, select the checkpoint with the latest `saved_at` in
                `flock.json`. A path selects a checkpoint folder explicitly.
                With `False`, reset counters and start from the current model weights.
                A restored checkpoint continues the W&B run it was saved from, rewound
                to the save, so metrics logged after it are replaced rather than repeated.

        Raises:
            `ValueError`: If the dataset is empty or checkpoint settings are incompatible.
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
        self.logger.info("Setting up trainer...")
        # Set random state at beginning of training to ensure reproducibility
        self._set_seed()

        if not resume_from_checkpoint:
            if (
                self.runtime.is_master
                and any(self.output_dir.iterdir())
                and not self.overwrite_output_dir
            ):
                raise RuntimeError(
                    f"Save directory {self.output_dir} is not empty. "
                    "Resume from a checkpoint or specify an empty directory."
                )
            self.state.reset_global()
            start_step = 0
            self.wandb_run_id = self.wandb_run_step = None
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
        self._init_wandb_tracker()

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
        `eval/<task>/<metric>` keys, and each registered suite whose tasks are all
        validated is scored as `flock eval` scores it, under `eval/suites/<suite>`.
        The run config's `validation` key records the task and suite hashes, the
        document limit, dtype and batch tokens, and `since` and `since_row`, the
        first step and history row they hold for. No scores are returned.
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
            suites = score_suites(self.validation_suites, results.values())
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
        for suite in suites:
            if suite.score is not None:
                log_dict[f"eval/suites/{suite.suite}"] = suite.score

        # What the scores were taken on, in the shapes `flock eval log` uses, so a reader can
        # tell which docs and settings stand behind them: from this step (`since`) and this
        # history row (`since_row`, the `_step` the log below gets) on. A run resumed from an
        # earlier checkpoint logs a step again, so only the row tells its two scores apart.
        # Rewritten only when they change, so the boundary stays where they began.
        self._init_wandb_tracker()
        if self.run is not None:
            validation = {
                "task_hashes": {task: result.task_hash for task, result in results.items()},
                "suite_members": {suite.suite: suite.members for suite in suites},
                "suite_hashes": {suite.suite: suite.suite_hash for suite in suites},
                "limit": self.validation_limit,
                "dtype": str(self.model_dtype).removeprefix("torch."),
                "batch_tokens": self.validation_batch_tokens,
            }
            logged = self.run.config.get("validation")
            unchanged = (
                isinstance(logged, dict)
                and type(logged.get("since_row")) is int
                and {k: v for k, v in logged.items() if k not in ("since", "since_row")}
                == validation
            )
            if not unchanged:
                boundary = {"since": step, "since_row": self.run.step}
                self.run.config.update(
                    {"validation": {**validation, **boundary}}, allow_val_change=True
                )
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
            # NCCL allocates a gather's buffers outside the cache at its first call; free the
            # cache first, or a full GPU fails it on one rank and rank zero waits forever.
            torch.cuda.empty_cache()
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
            # Rank zero's run and its next history row, which a resume rewinds it to.
            "wandb_run_id": self.wandb_run_id,
            "wandb_run_step": self.run.step if self.run is not None else self.wandb_run_step,
            "rank_states": {
                self.runtime.rank: {
                    "cpu_rng_state": torch.get_rng_state(),
                    "cuda_rng_state": (
                        torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None
                    ),
                    "python_rng_state": random.getstate(),
                    "data_state": {"batch_cursor": int(self.state.step.item())},
                }
            },
            "config": {
                "dataset_size": len(self.dataset),
                "batch_size": self.batch_size,
                "seed": self.seed,
                "input_column": self.ds_input_column,
                "world_size": self.runtime.world_size,
            },
        }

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
                "config": {
                    "dataset_size": len(self.dataset),
                    "batch_size": self.batch_size,
                    "seed": self.seed,
                    "input_column": self.ds_input_column,
                    "world_size": self.runtime.world_size,
                },
                "total_steps": self.total_steps,
                "rank": self.runtime.rank,
            },
        )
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
        self.wandb_run_id = checkpoint.wandb_run_id
        self.wandb_run_step = checkpoint.wandb_run_step

        rank_state = checkpoint.rank_states[self.runtime.rank]
        torch.set_rng_state(rank_state.cpu_rng_state)
        random.setstate(rank_state.python_rng_state)
        if torch.cuda.is_available():
            if rank_state.cuda_rng_state is not None:
                torch.cuda.set_rng_state_all(rank_state.cuda_rng_state)
            else:
                self.logger.warning(
                    "CUDA is available but no CUDA RNG state was found in the loaded trainer state."
                )
