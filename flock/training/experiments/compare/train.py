import hashlib
import json
import os
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import torch
from huggingface_hub import snapshot_download
from safetensors.torch import load_file
from transformers import LlamaConfig, LlamaForCausalLM

from flock.training import TrainerConfig
from flock.training.core.datasets.utils import Batch
from flock.training.core.distributed import distributed_run
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models import LLAMA32_1B_CONFIG, Llama32
from flock.training.core.optimizers import AdamWConfig, MuonConfig
from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.plan import Plan, save_digest
from flock.training.experiments.mix import MixManifest, MixStreamConfig, StreamTrainer, open_stream
from flock.training.experiments.precision import QuantizedLinear, quantize_linears


class CompareTrainer(StreamTrainer):
    """A [`StreamTrainer`] that also appends every logged window to `loss.jsonl` beside its output directory, for the loss watch, and keeps the saves its size keeps by hard-linking them to `early/` before a later save prunes them.

    Args:
        keep (`tuple[int, ...]`): Updates whose saves are linked to `early/checkpoint-<update>` beside the output directory.
        quantized (`list[QuantizedLinear]`, *optional*): The model's low-precision layers.
        bf16_from (`int`, *optional*): First update whose forward runs in BF16 in every one of `quantized`.
        **kwargs: As for `StreamTrainer`.
    """

    def __init__(
        self,
        *,
        keep: tuple[int, ...],
        quantized: list[QuantizedLinear] | None = None,
        bf16_from: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.keep = keep
        self.quantized = quantized or []
        self.bf16_from = bf16_from

    def _inner_training_loop(self, dataloader: Iterable[Batch], start_step: int) -> None:
        bf16_from = self.bf16_from
        if bf16_from is None:
            return super()._inner_training_loop(dataloader, start_step)

        def batches() -> Iterator[Batch]:
            # Switched as the update's batch is taken, so a run resumed past the switch trains in
            # BF16 from its first update. The compiled model recompiles once, at the switch.
            for update, batch in enumerate(dataloader, start=start_step + 1):
                if update >= bf16_from:
                    for module in self.quantized:
                        module.quantized_forward = False
                yield batch

        return super()._inner_training_loop(batches(), start_step)

    def start_from(self, save: Path, sha256: str) -> None:
        """Load a kept save's weights and optimizer state before the first update, keeping this run's own schedule, counters and rows.

        Raises:
            `ValueError`: If the save's digest is not `sha256`, its model differs, or its optimizer's groups or settings (the learning rate aside) differ from this run's.
        """
        if save_digest(save) != sha256:
            raise ValueError(f"{save} changed since it was planned")

        def optimizer_state(state: dict[str, Any]) -> dict[str, Any]:
            saved = state["optimizer_state_dict"]
            if len(saved["param_groups"]) != len(self.optimizer.param_groups):
                raise ValueError(f"{save}'s optimizer has other parameter groups than this run's")
            # The rate is this run's own, from its schedule; compiled runs may set `capturable`.
            ignored = ("params", "lr", "capturable")
            for old, new in zip(saved["param_groups"], self.optimizer.param_groups, strict=True):
                if len(old["params"]) != len(new["params"]) or {
                    k: v for k, v in old.items() if k not in ignored
                } != {k: v for k, v in new.items() if k not in ignored}:
                    raise ValueError(f"{save}'s optimizer settings differ from this run's")
            return saved

        assert self.checkpoint_manager is not None  # `train` always sets `output_dir`
        saved = self.checkpoint_manager.load_checkpoint(
            save, self.model, validate_state=optimizer_state
        )
        # The moments only: param groups, rates included, stay as this run's schedule set them.
        self.optimizer.load_state_dict(self.optimizer.state_dict() | {"state": saved["state"]})

    def _save_model(self, step: int, blocking: bool = False) -> None:
        super()._save_model(step, blocking)
        # Links only: no network and no model build while the other ranks wait at the next
        # update's collective. The export runs after training.
        if step in self.keep and self.runtime.is_master and self.checkpoint_manager is not None:
            checkpoints = self.checkpoint_manager.output_dir
            keep_save(checkpoints / f"checkpoint-{step}", checkpoints.parent / "early")

    def _log_metrics(self, metrics_dict: dict[str, int | float]) -> None:
        super()._log_metrics(metrics_dict)
        if self.runtime.is_master and self.checkpoint_manager is not None:
            with open(self.checkpoint_manager.output_dir.parent / "loss.jsonl", "a") as handle:
                handle.write(json.dumps(metrics_dict) + "\n")


def train(config: CompareConfig, arm: str, size: str, seed: int) -> None:
    """Train one run of the comparison from its arm's manifest, then export its final save for scoring.

    Saves at the size's `keep` updates are hard-linked to `runs/<run>/early/` as they are made and exported there after training. The model is Meta's Llama 3.2 1B shape with the size's fields replaced, initialized by `seed`; the reader's seed is the bench's `data_seed`, so every seed reads the same rows. A run with saves in its directory resumes from the latest. An arm's `lr_scale` multiplies both peak rates and its `warmup` replaces the bench's. In a second stage (`start`) a fresh run first loads its planned save's weights and optimizer state, and its learning rate decays linearly from the size's peak to zero over all its updates. The export lands at `runs/<run>/export-<update>`: a Hugging Face `LlamaForCausalLM` in FP32, Meta's tokenizer files and `experiment.json`, whose `contract` is the weights' SHA-256.
    """
    plan = Plan.load(config)
    planned, shape, bench = plan.arm(arm, size), config.sizes[size], config.bench
    if seed not in shape.seeds:
        raise ValueError(f"seed {seed} is not one of {size}'s seeds {shape.seeds}")
    workdir = Path(config.workdir)
    manifest = MixManifest.load(workdir / "arms" / size / arm / "manifest.json")
    mix = open_stream(
        MixStreamConfig(
            sources=manifest.recipe,
            block_rows=bench.block_rows,
            fragment_lanes=bench.fragment_lanes,
        ),
        manifest=manifest,
    )
    repo, revision = bench.tokenizer.split("@")
    model = Llama32(
        replace(
            LLAMA32_1B_CONFIG,
            **shape.model,
            max_position_embeddings=bench.context,
            init_seed=seed,
            hf_repo=snapshot_download(repo, revision=revision, allow_patterns=["*.json"]),
            attn_implementation="flash_attention_3",
        )
    )
    precision = config.all_arms[arm].precision
    quantized = quantize_linears(model, precision) if precision is not None else []
    bf16_from = None
    if precision is not None and precision.bf16_after is not None:
        bf16_from = int(precision.bf16_after * shape.updates) + 1
    tokenizer = model.get_hf_tokenizer()
    if tokenizer is None:
        raise ValueError(f"{bench.tokenizer} gave no tokenizer")
    optimizer, schedule = rates(config, arm, size)
    run = config.run_name(arm, size, seed)
    output = workdir / "runs" / run
    with distributed_run() as runtime:
        if runtime.world_size != planned.gpus:
            raise ValueError(f"{size} is planned on {planned.gpus} GPUs, not {runtime.world_size}")
        trainer = CompareTrainer(
            config=TrainerConfig(
                run_name=run,
                input_column="text",
                batch_size=planned.batch_rows,
                max_steps=shape.updates,
                pack_sequences=True,
                optimizer_config=optimizer,
                lr_scheduler_config=schedule,
                dataloader_num_workers=bench.workers,
                wandb_project=config.wandb_project,
                # Saves only: the Trainer refuses a fresh start in a directory holding anything.
                output_dir=str(output / "checkpoints"),
                save_steps=bench.save_steps,
                save_total_limit=2,
                torch_compile=True,
                seed=bench.data_seed,
            ),
            model=model,
            tokenizer=tokenizer,
            mix=mix,
            runtime=runtime,
            keep=shape.keep,
            quantized=quantized,
            bf16_from=bf16_from,
        )
        early = output / "early"
        if runtime.is_master:
            # A run stopped between a kept save and its link resumes from that save.
            for step in shape.keep:
                checkpoint = output / "checkpoints" / f"checkpoint-{step}"
                if checkpoint.exists():
                    keep_save(checkpoint, early)
        resume = any((output / "checkpoints").glob("checkpoint-*"))
        if config.start is not None and not resume:
            (start,) = [s for s in plan.saves if (s.size, s.seed) == (size, seed)]
            trainer.start_from(Path(start.path), start.sha256)
        trainer.train(resume_from_checkpoint=resume)
        if runtime.is_master:
            export(output / "checkpoints" / f"checkpoint-{shape.updates}", output, bench.tokenizer)
            for step in shape.keep:
                kept = early / f"checkpoint-{step}"
                if not kept.exists():
                    raise RuntimeError(f"{run} kept no save of update {step}")
                export(kept, early, bench.tokenizer)


def rates(config: CompareConfig, arm: str, size: str) -> tuple[MuonConfig, LRSchedulerConfig]:
    """The optimizers of the arm's runs at a size, at their peak rates, and the schedule those rates follow.

    The peaks are the size's `muon_lr` and `lr`, else the bench's, times the arm's `lr_scale`. A run warms up linearly over the arm's `warmup` (else the bench's), holds, then decays linearly to zero over the bench's `decay` (WSD); a second stage's run is the decay alone, from the peak.
    """
    shape, bench, chosen = config.sizes[size], config.bench, config.all_arms[arm]
    scale = 1.0 if chosen.lr_scale is None else chosen.lr_scale
    optimizer = MuonConfig(
        lr=scale * (shape.muon_lr or bench.muon_lr),
        momentum=bench.muon_momentum,
        weight_decay=bench.muon_weight_decay,
        companion_optimizer_config=AdamWConfig(
            lr=scale * (shape.lr or bench.lr), betas=bench.betas, weight_decay=bench.weight_decay
        ),
    )
    if config.start is not None:
        return optimizer, LRSchedulerConfig(
            schedule=[LRScheduleSegment(start=0.0, end=1.0, start_ratio=1, end_ratio=0)]
        )
    warmup = bench.warmup if chosen.warmup is None else chosen.warmup
    schedule = [
        LRScheduleSegment(start=0.0, end=warmup, start_ratio=0, end_ratio=1),
        LRScheduleSegment(start=warmup, end=1 - bench.decay, start_ratio=1, end_ratio=1),
        LRScheduleSegment(start=1 - bench.decay, end=1.0, start_ratio=1, end_ratio=0),
    ]
    return optimizer, LRSchedulerConfig(schedule=schedule)


def keep_save(checkpoint: Path, early: Path) -> Path:
    """Hard-link a save's files to `early/<its name>`, unless there, so retention cannot delete them."""
    kept = early / checkpoint.name
    if kept.exists():
        return kept
    staging = kept.with_name(kept.name + ".incomplete")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(checkpoint, staging, copy_function=os.link)
    staging.rename(kept)
    return kept


def export(checkpoint: Path, run_dir: Path, tokenizer: str) -> Path:
    """Write a Llama checkpoint as `run_dir/export-<update>` for scoring, unless it exists.

    flock's `Llama32` saves Hugging Face's parameter names, so the weights are copied after an exact key and shape check. The config is Meta's for the tokenizer's revision with the checkpoint's shape and trained context.
    """
    step = int(checkpoint.name.removeprefix("checkpoint-"))
    destination = run_dir / f"export-{step:06d}"
    if (destination / "experiment.json").exists():
        return destination
    trained = json.loads((checkpoint / "config.json").read_text())
    repo, revision = tokenizer.split("@")
    meta = Path(snapshot_download(repo, revision=revision, allow_patterns=["*.json"]))
    fields = json.loads((meta / "config.json").read_text())
    for key in (
        "hidden_size",
        "intermediate_size",
        "num_hidden_layers",
        "num_attention_heads",
        "num_key_value_heads",
        "max_position_embeddings",
        "rope_theta",
        "rms_norm_eps",
        "tie_word_embeddings",
    ):
        fields[key] = trained[key]
    # RoPE as trained, not as the tokenizer's repository has it: the scaling changes the logits.
    fields["rope_scaling"] = {
        "rope_type": "llama3",
        "factor": trained["rope_scaling_factor"],
        "low_freq_factor": trained["rope_low_freq_factor"],
        "high_freq_factor": trained["rope_high_freq_factor"],
        "original_max_position_embeddings": trained["rope_original_max_position_embeddings"],
    }
    fields.pop("rope_parameters", None)
    fields["head_dim"] = trained["hidden_size"] // trained["num_attention_heads"]
    fields["torch_dtype"] = "float32"
    hf_config = LlamaConfig(**{k: v for k, v in fields.items() if k != "architectures"})

    state = {}
    for shard in sorted(checkpoint.glob("*.safetensors")):
        state.update(load_file(shard))
    # A tied head is saved twice or not at all; Hugging Face loads it from the embedding.
    head = state.pop("lm_head.weight", None) if hf_config.tie_word_embeddings else None
    if head is not None and not torch.equal(head, state["model.embed_tokens.weight"]):
        raise ValueError(f"{checkpoint} is tied but its head differs from its embedding")
    model = LlamaForCausalLM(hf_config)
    expected = {
        key: value.shape
        for key, value in model.state_dict().items()
        if not (hf_config.tie_word_embeddings and key == "lm_head.weight")
    }
    if {key: value.shape for key, value in state.items()} != expected:
        raise ValueError(f"{checkpoint}'s weights are not a {hf_config.model_type} of its shape")
    if any(v.dtype != torch.float32 or not torch.isfinite(v).all() for v in state.values()):
        raise ValueError(f"{checkpoint} holds weights that are not finite FP32")
    model.load_state_dict(state, strict=False)
    model.tie_weights()

    staging = destination.with_name(destination.name + ".incomplete")
    shutil.rmtree(staging, ignore_errors=True)
    model.save_pretrained(staging, safe_serialization=True)
    for name in ("tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"):
        shutil.copy2(meta / name, staging / name)
    with open(staging / "model.safetensors", "rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    card = {
        "contract": digest,
        "provisional": True,
        "source": {
            "checkpoint": str(checkpoint.resolve()),
            "flock": json.loads((checkpoint / "flock.json").read_text()),
        },
        "converted_by": "flock.training.experiments.compare",
        "tokenizer": tokenizer,
    }
    (staging / "experiment.json").write_text(json.dumps(card, indent=2) + "\n")
    staging.rename(destination)
    return destination
