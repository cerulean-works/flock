"""Decay canary-11w4 for one pass over a multiple-choice QA mix.

A short continuation of `train_llama32.py`'s final checkpoint: its weights and optimizer state
carry over, while the step count, schedule, data order and W&B run start over. The learning
rates start at the main run's final rates scaled by 1/sqrt(8) for the 8x smaller batch, and
decay to zero with 1-sqrt over exactly one pass.

Every setting is fixed here; there is no command line. Launch one process per GPU with
`torchrun` on 4 GPUs (see `decay_mcqa.sbatch`). A relaunch continues from the newest
checkpoint in `OUTPUT_DIR` when there is one, and otherwise starts from `INIT_CHECKPOINT`. The
run writes `DONE` there once it finishes.
"""

import json
import logging
import math
from collections.abc import Sized
from dataclasses import replace
from pathlib import Path

import torch
from transformers import TokenizersBackend

from flock.training import (
    DatasetConfig,
    LRSchedulerConfig,
    LRScheduleSegment,
    Trainer,
    TrainerConfig,
    get_dataset,
)
from flock.training.core.checkpoint import CheckpointManager
from flock.training.core.data_utils import DocumentLengths, TokenBudgetBatchSampler
from flock.training.core.distributed import DistributedRuntime, distributed_run
from flock.training.core.models import Llama32
from flock.training.experiments.canary import train_llama32 as main_run

RUN_NAME = "canary-11w4-mcqa"
OUTPUT_DIR = Path("/work/u4982363/canary/11w4-mcqa")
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
# One pass: the packed batches the busiest rank needs, so no document is dropped. Measured by
# `count_pass_batches` over the dataset with WORLD_SIZE, TOKENS_PER_DEVICE and SEED: ranks 0-3
# need 330, 332, 330 and 332 batches, so ranks 0 and 2 run empty for the last two steps.
PASS_STEPS = 332

# The main run ended at 1% of its peak rates. Scale them by 1/sqrt(8) for the 8x smaller batch.
BATCH_RATIO = main_run.TOKENS_PER_STEP // TOKENS_PER_STEP
MUON_LR = main_run.OPTIMIZER_CONFIG.lr * main_run.FINAL_LR_RATIO / math.sqrt(BATCH_RATIO)
ADAMW_LR = (
    main_run.OPTIMIZER_CONFIG.companion_optimizer_config.lr
    * main_run.FINAL_LR_RATIO
    / math.sqrt(BATCH_RATIO)
)
# Everything else as in the main run, so the optimizer state carries over group for group.
OPTIMIZER_CONFIG = replace(
    main_run.OPTIMIZER_CONFIG,
    lr=MUON_LR,
    companion_optimizer_config=replace(
        main_run.OPTIMIZER_CONFIG.companion_optimizer_config, lr=ADAMW_LR
    ),
)
# No warmup: 1-sqrt from the starting rates to zero over the whole run.
LR_SCHEDULE = LRSchedulerConfig(
    schedule=[
        LRScheduleSegment(start=0, end=1.0, start_ratio=1.0, end_ratio=0.0, interpolation="1-sqrt")
    ]
)


def count_pass_batches(
    dataset: Sized,
    tokenizer: TokenizersBackend,
    *,
    world_size: int = WORLD_SIZE,
    max_tokens: int = TOKENS_PER_DEVICE,
    seed: int = SEED,
) -> list[int]:
    """Count each rank's nonempty packed batches over one pass, as the trainer packs them.

    The run needs the largest count; ranks with fewer documents run empty after theirs.
    """
    lengths = DocumentLengths(dataset, tokenizer, "text")
    counts = []
    for rank in range(world_size):
        sampler = TokenBudgetBatchSampler(
            dataset_size=len(dataset),
            lengths=lengths,
            max_tokens=max_tokens,
            # More than enough batches; the pass ends when the rank's documents do.
            max_batches=len(dataset),
            seed=seed,
            rank=rank,
            world_size=world_size,
            block_size=4096,
        )
        count = 0
        for batch in sampler:
            if not batch:
                break
            count += 1
        counts.append(count)
    return counts


def trainer_config(*, output_dir: Path = OUTPUT_DIR, resume: bool) -> TrainerConfig:
    """Build the run's trainer configuration.

    Args:
        output_dir (`Path`, *optional*, defaults to `OUTPUT_DIR`): Checkpoint root.
        resume (`bool`): Whether training continues from this run's own checkpoint. A fresh
            start may find the Slurm logs in the directory, so it allows a nonempty one.
    """
    return TrainerConfig(
        run_name=RUN_NAME,
        input_column="text",
        batch_size=1,  # one packed row per GPU
        max_steps=PASS_STEPS,
        max_tokens_per_device=TOKENS_PER_DEVICE,
        optimizer_config=OPTIMIZER_CONFIG,
        lr_scheduler_config=LR_SCHEDULE,
        dataloader_num_workers=8,
        dataloader_prefetch_factor=4,
        validation_tasks=main_run.VALIDATION_TASKS,
        # Evaluate and save once, at the end.
        validation_steps=PASS_STEPS,
        validation_limit=500,
        validation_batch_tokens=16384,
        wandb_project="canary",
        wandb_entity="cerulean-labs",
        wandb_run_name=RUN_NAME,
        wandb_mode="online",
        output_dir=str(output_dir),
        save_steps=PASS_STEPS,
        save_total_limit=None,
        # A new model `canary-11w4-mcqa` in project `canary` of the default org (cerulean-labs).
        save_to_hub_repo="canary:canary-11w4-mcqa",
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


def build_trainer(runtime: DistributedRuntime) -> tuple[Trainer, bool]:
    """Build the trainer, and whether it resumes from a checkpoint in `OUTPUT_DIR`."""
    if runtime.world_size != WORLD_SIZE:
        raise RuntimeError(f"This run needs {WORLD_SIZE} ranks, got {runtime.world_size}")
    resume = bool(CheckpointManager.list_checkpoints(OUTPUT_DIR))
    model = Llama32(main_run.MODEL_CONFIG)
    trainer = Trainer(
        config=trainer_config(resume=resume),
        model=model,
        tokenizer=build_tokenizer(model),
        dataset=get_dataset(DATASET),
        runtime=runtime,
    )
    return trainer, resume


def main() -> None:
    """Train to completion, from this run's checkpoint or the main run's, then mark it done."""
    done = OUTPUT_DIR / DONE_MARKER
    if done.exists():
        logging.getLogger(__name__).info("%s exists; the run is complete", done)
        return
    with distributed_run() as runtime:
        trainer, resume = build_trainer(runtime)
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
