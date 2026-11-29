"""Decay canary-11w4 for one pass over a multiple-choice QA mix.

A short continuation of `train_llama32.py`'s final checkpoint: its weights and optimizer state
carry over, while the step count, schedule, data order and W&B run start over. The learning
rates start at the main run's final rates scaled by 1/sqrt(8) for the 8x smaller batch, and
decay to zero with 1-sqrt over exactly one pass.

Every setting is fixed here; there is no command line. Launch one process per GPU with
`torchrun` on 4 GPUs (see `decay_mcqa.sbatch`). A relaunch continues from the newest
checkpoint in the output directory when there is one, and otherwise starts from
`INIT_CHECKPOINT`. The run writes `DONE` there once it finishes.

`DecayRun` holds what a variant changes (name, rates, epochs, length); `MCQA` is this run.
Sibling recipes, such as `decay_mcqa_lr10x_2ep.py`, define their own.
"""

import json
import logging
import math
from collections.abc import Sized
from dataclasses import dataclass, replace
from pathlib import Path

import torch
from transformers import TokenizersBackend

from flock.training import (
    DatasetConfig,
    LRSchedulerConfig,
    LRScheduleSegment,
    MuonConfig,
    Trainer,
    TrainerConfig,
    get_dataset,
)
from flock.training.core.checkpoint import CheckpointManager
from flock.training.core.data_utils import DocumentLengths, TokenBudgetBatchSampler
from flock.training.core.distributed import DistributedRuntime, distributed_run
from flock.training.core.models import Llama32
from flock.training.experiments.canary import train_llama32 as main_run

DONE_MARKER = "DONE"
# The main run's final checkpoint (hub `canary:canary-11w4@19`): weights and optimizer state.
INIT_CHECKPOINT = main_run.OUTPUT_DIR / "checkpoint-235713"
# Read-only local Lance mix: 232,481 multiple-choice QA documents in `text`, at most 1,527
# Llama 3 tokens each.
DATASET = DatasetConfig(uri="/work/harrychang08/pilot-mixes/mcqa-decay-v1", version=1)

SEQUENCE_LENGTH = main_run.SEQUENCE_LENGTH  # documents are truncated at 4,096 tokens
TOKENS_PER_DEVICE = 8 * SEQUENCE_LENGTH
WORLD_SIZE = 4
TOKENS_PER_STEP = TOKENS_PER_DEVICE * WORLD_SIZE
SEED = 42

# The main run ended at 1% of its peak rates. Scale them by 1/sqrt(8) for the 8x smaller batch.
BATCH_RATIO = main_run.TOKENS_PER_STEP // TOKENS_PER_STEP
BASE_MUON_LR = main_run.OPTIMIZER_CONFIG.lr * main_run.FINAL_LR_RATIO / math.sqrt(BATCH_RATIO)
BASE_ADAMW_LR = (
    main_run.OPTIMIZER_CONFIG.companion_optimizer_config.lr
    * main_run.FINAL_LR_RATIO
    / math.sqrt(BATCH_RATIO)
)
# No warmup: 1-sqrt from the starting rates to zero over the whole run.
LR_SCHEDULE = LRSchedulerConfig(
    schedule=[
        LRScheduleSegment(start=0, end=1.0, start_ratio=1.0, end_ratio=0.0, interpolation="1-sqrt")
    ]
)


@dataclass(frozen=True, kw_only=True)
class DecayRun:
    """What one MCQA decay variant sets; everything else is shared.

    Args:
        name (`str`): Run, W&B run and hub model name.
        output_dir (`Path`): Checkpoint root.
        steps (`int`): Updates: the batches the busiest rank needs for `epochs` passes, as
            `count_pass_batches` measures them.
        epochs (`int`, *optional*, defaults to `1`): Passes over the dataset, each reshuffled.
        lr_scale (`float`, *optional*, defaults to `1.0`): Factor on `BASE_MUON_LR` and
            `BASE_ADAMW_LR`.
    """

    name: str
    output_dir: Path
    steps: int
    epochs: int = 1
    lr_scale: float = 1.0

    @property
    def muon_lr(self) -> float:
        return self.lr_scale * BASE_MUON_LR

    @property
    def adamw_lr(self) -> float:
        return self.lr_scale * BASE_ADAMW_LR

    @property
    def optimizer_config(self) -> MuonConfig:
        """The main run's optimizer with this run's rates, so its state carries over."""
        return replace(
            main_run.OPTIMIZER_CONFIG,
            lr=self.muon_lr,
            companion_optimizer_config=replace(
                main_run.OPTIMIZER_CONFIG.companion_optimizer_config, lr=self.adamw_lr
            ),
        )


# One pass: the packed batches the busiest rank needs, so no document is dropped. Measured by
# `count_pass_batches` over the dataset with WORLD_SIZE, TOKENS_PER_DEVICE and SEED: ranks 0-3
# need 330, 332, 330 and 332 batches, so ranks 0 and 2 run empty for the last two steps.
MCQA = DecayRun(
    name="canary-11w4-mcqa", output_dir=Path("/work/u4982363/canary/11w4-mcqa"), steps=332
)

# This run's settings under their earlier names.
RUN_NAME = MCQA.name
OUTPUT_DIR = MCQA.output_dir
PASS_STEPS = MCQA.steps
MUON_LR = MCQA.muon_lr
ADAMW_LR = MCQA.adamw_lr
OPTIMIZER_CONFIG = MCQA.optimizer_config


def count_pass_batches(
    dataset: Sized,
    tokenizer: TokenizersBackend,
    *,
    world_size: int = WORLD_SIZE,
    max_tokens: int = TOKENS_PER_DEVICE,
    seed: int = SEED,
    epochs: int = 1,
) -> list[int]:
    """Count each rank's nonempty packed batches over `epochs` passes, as the trainer packs them.

    The run needs the largest count; ranks with fewer documents run empty after theirs.
    """
    lengths = DocumentLengths(dataset, tokenizer, "text")
    counts = []
    for rank in range(world_size):
        sampler = TokenBudgetBatchSampler(
            dataset_size=len(dataset),
            lengths=lengths,
            max_tokens=max_tokens,
            # More than enough batches; the run ends when the rank's documents do.
            max_batches=epochs * len(dataset),
            seed=seed,
            rank=rank,
            world_size=world_size,
            block_size=4096,
            epochs=epochs,
        )
        count = 0
        for batch in sampler:
            if not batch:
                break
            count += 1
        counts.append(count)
    return counts


def trainer_config(
    run: DecayRun = MCQA, *, output_dir: Path | None = None, resume: bool
) -> TrainerConfig:
    """Build a decay run's trainer configuration.

    Args:
        run (`DecayRun`, *optional*, defaults to `MCQA`): The variant.
        output_dir (`Path`, *optional*): Checkpoint root, the run's own if not set.
        resume (`bool`): Whether training continues from this run's own checkpoint. A fresh
            start may find the Slurm logs in the directory, so it allows a nonempty one.
    """
    return TrainerConfig(
        run_name=run.name,
        input_column="text",
        batch_size=1,  # one packed row per GPU
        max_steps=run.steps,
        max_tokens_per_device=TOKENS_PER_DEVICE,
        epochs=run.epochs,
        optimizer_config=run.optimizer_config,
        lr_scheduler_config=LR_SCHEDULE,
        dataloader_num_workers=8,
        dataloader_prefetch_factor=4,
        validation_tasks=main_run.VALIDATION_TASKS,
        # Evaluate and save once, at the end.
        validation_steps=run.steps,
        validation_limit=500,
        validation_batch_tokens=16384,
        wandb_project="canary",
        wandb_entity="cerulean-labs",
        wandb_run_name=run.name,
        wandb_mode="online",
        output_dir=str(output_dir if output_dir is not None else run.output_dir),
        save_steps=run.steps,
        save_total_limit=None,
        # A model named after the run in project `canary` of the default org (cerulean-labs).
        save_to_hub_repo=f"canary:{run.name}",
        overwrite_output_dir=not resume,
        model_dtype=torch.bfloat16,  # autocast; master weights stay FP32
        torch_compile=True,
        max_norm=1.0,
        logging_steps=10,
        seed=SEED,
    )


def build_tokenizer(model: Llama32) -> TokenizersBackend:
    """The main run's Llama 3 tokenizer, truncating documents at `SEQUENCE_LENGTH`."""
    tokenizer = model.get_hf_tokenizer()
    assert tokenizer is not None
    tokenizer.model_max_length = SEQUENCE_LENGTH
    return tokenizer


def build_trainer(runtime: DistributedRuntime, run: DecayRun = MCQA) -> tuple[Trainer, bool]:
    """Build the trainer, and whether it resumes from a checkpoint in the run's directory."""
    if runtime.world_size != WORLD_SIZE:
        raise RuntimeError(f"This run needs {WORLD_SIZE} ranks, got {runtime.world_size}")
    resume = bool(CheckpointManager.list_checkpoints(run.output_dir))
    model = Llama32(main_run.MODEL_CONFIG)
    trainer = Trainer(
        config=trainer_config(run, resume=resume),
        model=model,
        tokenizer=build_tokenizer(model),
        dataset=get_dataset(DATASET),
        runtime=runtime,
    )
    return trainer, resume


def main(run: DecayRun = MCQA) -> None:
    """Train to completion, from the run's checkpoint or the main run's, then mark it done."""
    done = run.output_dir / DONE_MARKER
    if done.exists():
        logging.getLogger(__name__).info("%s exists; the run is complete", done)
        return
    with distributed_run() as runtime:
        trainer, resume = build_trainer(runtime, run)
        try:
            if resume:
                trainer.train(resume_from_checkpoint=True)
            else:
                trainer.train(init_from_checkpoint=INIT_CHECKPOINT)
            if runtime.is_master and int(trainer.state.step.item()) == trainer.total_steps:
                done.write_text(json.dumps({"step": trainer.total_steps}) + "\n")
        finally:
            if trainer.run is not None:
                trainer.run.finish()


if __name__ == "__main__":
    main()
