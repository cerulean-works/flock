import hashlib
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import torch
from huggingface_hub import snapshot_download
from safetensors.torch import load_file
from transformers import LlamaConfig, LlamaForCausalLM, Olmo2ForCausalLM
from transformers import Olmo2Config as HFOlmo2Config

from flock.training import TrainerConfig
from flock.training.core.distributed import distributed_run
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models import LLAMA32_1B_CONFIG, Llama32, Olmo2, Olmo2Config
from flock.training.core.optimizers import AdamWConfig, MuonConfig
from flock.training.experiments.compare.config import CompareConfig, SizeConfig
from flock.training.experiments.compare.plan import Plan
from flock.training.experiments.mix import MixManifest, MixStreamConfig, StreamTrainer, open_stream


class CompareTrainer(StreamTrainer):
    """A [`StreamTrainer`] that also appends every logged window to `loss.jsonl` beside its output directory, for the loss watch, and keeps the saves its size keeps by hard-linking them to `early/` before a later save prunes them.

    Args:
        keep (`tuple[int, ...]`): Updates whose saves are linked to `early/checkpoint-<update>` beside the output directory.
        **kwargs: As for `StreamTrainer`.
    """

    def __init__(self, *, keep: tuple[int, ...], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.keep = keep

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

    Saves at the size's `keep` updates are hard-linked to `runs/<run>/early/` as they are made and exported there after training. The model is the size's architecture at its shape (`build_model`), initialized by `seed`; the reader's seed is the bench's `data_seed`, so every seed reads the same rows. A run with saves in its directory resumes from the latest. The export lands at `runs/<run>/export-<update>`: a Hugging Face `LlamaForCausalLM` or `Olmo2ForCausalLM` in FP32, Meta's tokenizer files and `experiment.json`, whose `contract` is the weights' SHA-256.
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
    meta = snapshot_download(repo, revision=revision, allow_patterns=["*.json"])
    model = build_model(shape, bench.context, seed, meta, attn_implementation="flash_attention_3")
    tokenizer = model.get_hf_tokenizer()
    if tokenizer is None:
        raise ValueError(f"{bench.tokenizer} gave no tokenizer")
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
                optimizer_config=MuonConfig(
                    lr=shape.muon_lr or bench.muon_lr,
                    momentum=bench.muon_momentum,
                    weight_decay=bench.muon_weight_decay,
                    companion_optimizer_config=AdamWConfig(
                        lr=shape.lr or bench.lr, betas=bench.betas, weight_decay=bench.weight_decay
                    ),
                ),
                # Warm up linearly, hold, then decay linearly to zero (WSD).
                lr_scheduler_config=LRSchedulerConfig(
                    schedule=[
                        LRScheduleSegment(start=0.0, end=bench.warmup, start_ratio=0, end_ratio=1),
                        LRScheduleSegment(
                            start=bench.warmup, end=1 - bench.decay, start_ratio=1, end_ratio=1
                        ),
                        LRScheduleSegment(
                            start=1 - bench.decay, end=1.0, start_ratio=1, end_ratio=0
                        ),
                    ]
                ),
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
        )
        early = output / "early"
        if runtime.is_master:
            # A run stopped between a kept save and its link resumes from that save.
            for step in shape.keep:
                checkpoint = output / "checkpoints" / f"checkpoint-{step}"
                if checkpoint.exists():
                    keep_save(checkpoint, early)
        trainer.train(resume_from_checkpoint=any((output / "checkpoints").glob("checkpoint-*")))
        if runtime.is_master:
            final = output / "checkpoints" / f"checkpoint-{shape.updates}"
            export(final, output, bench.tokenizer, shape.architecture)
            for step in shape.keep:
                kept = early / f"checkpoint-{step}"
                if not kept.exists():
                    raise RuntimeError(f"{run} kept no save of update {step}")
                export(kept, early, bench.tokenizer, shape.architecture)


def build_model(
    shape: SizeConfig, context: int, seed: int, meta: str, attn_implementation: str = "sdpa"
) -> Llama32 | Olmo2:
    """A fresh model of the size's architecture and shape, over Meta's Llama 3.2 vocabulary.

    Llama 3.2 is Meta's 1B config with the shape replaced. OLMo 2 is flock's `Olmo2` with OLMo 2's own defaults for RoPE and normalization at the same shape and vocabulary. `meta` is the tokenizer's snapshot directory.
    """
    if shape.architecture == "olmo2":
        return Olmo2(
            Olmo2Config(
                vocab_size=LLAMA32_1B_CONFIG.vocab_size,
                **shape.model,
                max_position_embeddings=context,
                init_seed=seed,
                hf_repo=meta,
                attn_implementation=attn_implementation,
            )
        )
    return Llama32(
        replace(
            LLAMA32_1B_CONFIG,
            **shape.model,
            max_position_embeddings=context,
            init_seed=seed,
            hf_repo=meta,
            attn_implementation=attn_implementation,
        )
    )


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


def export(checkpoint: Path, run_dir: Path, tokenizer: str, architecture: str = "llama3.2") -> Path:
    """Write a checkpoint as `run_dir/export-<update>` for scoring, unless it exists.

    flock's `Llama32` and `Olmo2` save Hugging Face's parameter names, so the weights are copied after an exact key and shape check. The config is the architecture's Hugging Face config with the checkpoint's shape and trained context (`llama_config`, `olmo2_config`).
    """
    step = int(checkpoint.name.removeprefix("checkpoint-"))
    destination = run_dir / f"export-{step:06d}"
    if (destination / "experiment.json").exists():
        return destination
    trained = json.loads((checkpoint / "config.json").read_text())
    repo, revision = tokenizer.split("@")
    meta = Path(snapshot_download(repo, revision=revision, allow_patterns=["*.json"]))
    fields = json.loads((meta / "config.json").read_text())
    if architecture == "olmo2":
        hf_config, model_class = olmo2_config(trained, fields), Olmo2ForCausalLM
    else:
        hf_config, model_class = llama_config(trained, fields), LlamaForCausalLM

    state = {}
    for shard in sorted(checkpoint.glob("*.safetensors")):
        state.update(load_file(shard))
    # A tied head is saved twice or not at all; Hugging Face loads it from the embedding.
    head = state.pop("lm_head.weight", None) if hf_config.tie_word_embeddings else None
    if head is not None and not torch.equal(head, state["model.embed_tokens.weight"]):
        raise ValueError(f"{checkpoint} is tied but its head differs from its embedding")
    model = model_class(hf_config)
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


def llama_config(trained: dict, fields: dict) -> LlamaConfig:
    """Meta's config for the tokenizer's revision (`fields`) with a `Llama32` save's shape, context and RoPE."""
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
    return LlamaConfig(**{k: v for k, v in fields.items() if k != "architectures"})


def olmo2_config(trained: dict, fields: dict) -> HFOlmo2Config:
    """Hugging Face's OLMo 2 config for an `Olmo2` save, with Meta's vocabulary and special tokens."""
    keys = ("hidden_size", "intermediate_size", "num_hidden_layers", "num_attention_heads")
    keys += ("num_key_value_heads", "max_position_embeddings", "rope_theta", "rms_norm_eps")
    return HFOlmo2Config(
        **{key: trained[key] for key in keys},
        vocab_size=trained["vocab_size"],
        bos_token_id=fields["bos_token_id"],
        eos_token_id=fields["eos_token_id"],
        pad_token_id=None,
        tie_word_embeddings=False,
        dtype="float32",
    )
