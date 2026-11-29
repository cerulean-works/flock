from __future__ import annotations

import dataclasses
import math
from typing import TYPE_CHECKING

import pytest
import torch

from flock.training.core.data_utils import DocumentLengths
from flock.training.core.lr_scheduler import lr_multiplier, normalize_training_schedule
from flock.training.core.optimizers import MuonConfig
from flock.training.experiments.canary import decay_mcqa as recipe
from flock.training.experiments.canary import train_llama32 as main_run

if TYPE_CHECKING:
    from pathlib import Path

    from transformers import TokenizersBackend


def test_batch_and_pass_length() -> None:
    assert recipe.TOKENS_PER_DEVICE == 32_768
    assert recipe.TOKENS_PER_STEP == 4 * 32_768 == 131_072
    assert recipe.BATCH_RATIO == 8
    # The dry run of the packing sampler over mcqa-decay-v1 (world size 4, seed 42).
    assert recipe.PASS_STEPS == 332
    assert recipe.INIT_CHECKPOINT.as_posix() == "/work/u4982363/canary/11w4/checkpoint-235713"


def test_learning_rates_are_the_main_runs_final_rates_scaled_for_the_batch() -> None:
    assert (
        recipe.MUON_LR == pytest.approx(6e-5 / math.sqrt(8)) == pytest.approx(2.1213e-5, rel=1e-4)
    )
    assert (
        recipe.ADAMW_LR == pytest.approx(3e-5 / math.sqrt(8)) == pytest.approx(1.0607e-5, rel=1e-4)
    )
    # Only the rates differ from the main run.
    optimizer = recipe.OPTIMIZER_CONFIG
    assert isinstance(optimizer, MuonConfig)
    assert optimizer.lr == recipe.MUON_LR
    assert optimizer.companion_optimizer_config.lr == recipe.ADAMW_LR
    main = main_run.OPTIMIZER_CONFIG
    assert (optimizer.momentum, optimizer.nesterov, optimizer.weight_decay) == (0.95, True, 0.1)
    assert optimizer.adjust_lr_fn == main.adjust_lr_fn == "original"
    companion = optimizer.companion_optimizer_config
    assert (companion.betas, companion.eps, companion.weight_decay) == ((0.9, 0.99), 1e-8, 0.1)
    assert companion.no_decay_embeddings


def test_schedule_decays_from_the_start_to_zero_with_1_sqrt() -> None:
    schedule = recipe.LR_SCHEDULE
    steps = recipe.PASS_STEPS
    resolved = normalize_training_schedule(schedule, steps)
    assert [(start, end, s.interpolation) for start, end, s in resolved] == [(0, 332, "1-sqrt")]
    assert lr_multiplier(0, schedule, steps) == 1.0
    assert lr_multiplier(83, schedule, steps) == pytest.approx(1 - math.sqrt(83 / 332))
    assert lr_multiplier(331, schedule, steps) == pytest.approx(1 - math.sqrt(331 / 332))
    assert lr_multiplier(332, schedule, steps) == 0.0


def test_trainer_config_matches_the_run(tmp_path: Path) -> None:
    config = recipe.trainer_config(output_dir=tmp_path, resume=False)
    assert config.max_steps == recipe.PASS_STEPS
    assert config.max_tokens_per_device == 32_768 and config.batch_size == 1
    # One save and one evaluation, both at the final step.
    assert config.save_steps == config.validation_steps == config.max_steps
    assert config.save_total_limit is None
    assert config.validation_tasks == ["fineweb_en", "fineweb_zh_hant"]
    assert (config.validation_limit, config.validation_batch_tokens) == (500, 16384)
    assert config.save_to_hub_repo == "canary:canary-11w4-mcqa"
    assert (config.wandb_project, config.wandb_entity, config.wandb_run_name) == (
        "canary",
        "cerulean-labs",
        "canary-11w4-mcqa",
    )
    assert config.torch_compile and config.max_norm == 1.0 and config.seed == 42
    assert config.overwrite_output_dir
    assert not recipe.trainer_config(output_dir=tmp_path, resume=True).overwrite_output_dir


def test_pass_count_matches_a_greedy_packing(tokenizer: TokenizersBackend) -> None:
    # 20 documents of varied lengths on 2 ranks, at most 8 inputs per batch.
    dataset = [{"text": " ".join("abcd"[: 1 + i % 4]) + " a" * (i % 3)} for i in range(20)]
    tokenizer.model_max_length = 8
    counts = recipe.count_pass_batches(dataset, tokenizer, world_size=2, max_tokens=8, seed=1)
    lengths = DocumentLengths(dataset, tokenizer, "text")
    order = torch.randperm(20, generator=torch.Generator().manual_seed(1))
    expected = []
    for rank in range(2):
        batches, used = 0, None
        for size in lengths(order[rank::2].tolist()):
            if used is None or used + size > 8:
                batches, used = batches + 1, 0
            used += size
        expected.append(batches)
    assert counts == expected
    assert min(counts) > 1


def test_lr10x_2ep_variant_changes_only_rates_epochs_length_and_names(tmp_path: Path) -> None:
    from flock.training.experiments.canary.decay_mcqa_lr10x_2ep import LR10X_2EP as run

    assert (run.epochs, run.lr_scale) == (2, 10.0)
    # The dry run of the packing sampler over two epochs (world size 4, seed 42).
    assert run.steps == 663
    assert (
        run.muon_lr == pytest.approx(10 * 6e-5 / math.sqrt(8)) == pytest.approx(2.1213e-4, rel=1e-4)
    )
    assert (
        run.adamw_lr
        == pytest.approx(10 * 3e-5 / math.sqrt(8))
        == pytest.approx(1.0607e-4, rel=1e-4)
    )
    config = recipe.trainer_config(run, resume=False)
    original = recipe.trainer_config(resume=False)
    assert config.epochs == 2 and original.epochs == 1
    assert config.max_steps == config.save_steps == config.validation_steps == 663
    assert config.run_name == config.wandb_run_name == "canary-11w4-mcqa-lr10x-2ep"
    assert config.save_to_hub_repo == "canary:canary-11w4-mcqa-lr10x-2ep"
    assert config.output_dir == "/work/u4982363/canary/11w4-mcqa-lr10x-2ep"
    optimizer = config.optimizer_config
    assert isinstance(optimizer, MuonConfig)
    assert (optimizer.lr, optimizer.companion_optimizer_config.lr) == (run.muon_lr, run.adamw_lr)
    changed = {"run_name", "wandb_run_name", "max_steps", "save_steps", "validation_steps"}
    changed |= {"epochs", "optimizer_config", "save_to_hub_repo", "output_dir"}
    same = config.model_dump().keys() - changed
    assert {key: getattr(config, key) for key in same} == {
        key: getattr(original, key) for key in same
    }
    assert isinstance(original.optimizer_config, MuonConfig)
    assert replace_rates(optimizer) == replace_rates(original.optimizer_config)
    assert config.lr_scheduler_config == recipe.LR_SCHEDULE


def replace_rates(config: MuonConfig) -> MuonConfig:
    return dataclasses.replace(
        config,
        lr=0.0,
        companion_optimizer_config=dataclasses.replace(config.companion_optimizer_config, lr=0.0),
    )


def test_two_epoch_count_matches_a_greedy_packing_of_both_shuffles(
    tokenizer: TokenizersBackend,
) -> None:
    dataset = [{"text": " ".join("abcd"[: 1 + i % 4]) + " a" * (i % 3)} for i in range(21)]
    tokenizer.model_max_length = 8
    counts = recipe.count_pass_batches(
        dataset, tokenizer, world_size=2, max_tokens=8, seed=1, epochs=2
    )
    lengths = DocumentLengths(dataset, tokenizer, "text")
    expected = []
    for rank in range(2):
        sizes = []
        for epoch in range(2):
            order = torch.randperm(21, generator=torch.Generator().manual_seed(1 + epoch))
            sizes += lengths(order[rank::2].tolist())
        batches, used = 0, None
        for size in sizes:
            if used is None or used + size > 8:
                batches, used = batches + 1, 0
            used += size
        expected.append(batches)
    assert counts == expected
