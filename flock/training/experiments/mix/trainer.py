import hashlib
import itertools
import json
from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from typing import Any, cast

import torch
import torch.distributed as dist
from lance.torch.data import SafeLanceDataset
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.utils.data import DataLoader
from transformers import TokenizersBackend

from flock.training.core.datasets.collators import LanceBatchCollator
from flock.training.core.datasets.utils import Batch
from flock.training.core.distributed import DistributedRuntime
from flock.training.core.models.base import BaseModel
from flock.training.core.trainer import Trainer, TrainerConfig
from flock.training.core.trainer_state import TrainerCheckpoint
from flock.training.experiments.mix.balance import BalancedBatches
from flock.training.experiments.mix.streaming import MixStream


class StreamTrainer(Trainer):
    """Train on a [`MixStream`], each loader worker reading its own stream of the mix.

    Behaves as `Trainer` in every other way. The core Trainer plans its schedule from `len(dataset)`, so it is given a stand-in of exactly the rows the streams yield, and this class builds the loader. A checkpoint also records `dataloader_num_workers`, the mix's `block_rows` and `fragment_lanes` and a fingerprint of its sources (in order, at their resolved versions, with columns and passes), and a resume that changes any of them is refused, since each decides which rows a step reads.

    Args:
        config ([`training.TrainerConfig`]): Training settings, as for `Trainer`.
        model ([`training.core.models.BaseModel`]): Model to train.
        tokenizer (`TokenizersBackend`): Tokenizer with padding and a length limit.
        mix (`MixStream`): The opened streamed mix, from [`open_stream`].
        runtime ([`training.core.distributed.DistributedRuntime`], *optional*): Distributed
            runtime; detected from the environment if `None`.
        balance_ranks (`bool`, *optional*, defaults to `False`): Trade documents between ranks before
            each update so that all ranks do about the same work. An update keeps its
            documents, so this may change between a save and its resume. Needs `pack_sequences`.
        micro_batches (`int`, *optional*, defaults to `1`): Train as a run on `micro_batches` times the ranks: each rank reads the batches of that many of its ranks (`MixStream.batches`) and runs forward and backward over them in that many parts, cut between documents, before one update. The gradient is that of the wider run, since every target weighs the same in the loss and attention stays within a document. Needs `pack_sequences`.

    Raises:
        `ValueError`: If `balance_ranks` or `micro_batches` above one is set without `pack_sequences`, both are set, `micro_batches` above one meets a compile mode with CUDA graphs, or as `Trainer` does.
    """

    def __init__(
        self,
        *,
        config: TrainerConfig,
        model: BaseModel,
        tokenizer: TokenizersBackend,
        mix: MixStream,
        runtime: DistributedRuntime | None = None,
        balance_ranks: bool = False,
        micro_batches: int = 1,
    ) -> None:
        if balance_ranks and not config.pack_sequences:
            raise ValueError("balance_ranks trades packed documents; set pack_sequences=True")
        if micro_batches > 1 and not config.pack_sequences:
            raise ValueError("micro_batches cuts packed batches; set pack_sequences=True")
        if micro_batches > 1 and balance_ranks:
            raise ValueError("micro_batches and balance_ranks cannot be combined")
        # CUDA graphs replay every part into the same memory, which may hold the gradients the
        # earlier parts built up.
        if micro_batches > 1 and config.torch_compile_mode in ("reduce-overhead", "max-autotune"):
            raise ValueError("micro_batches needs a compile mode without CUDA graphs")
        self.balance_ranks = balance_ranks
        self.micro_batches = micro_batches
        runtime = runtime if runtime is not None else DistributedRuntime.from_env()
        self.mix = mix
        steps = mix.steps(
            config.batch_size, runtime.world_size * micro_batches, config.dataloader_num_workers
        )
        # The Trainer reads only the dataset's length (as `steps` updates of every rank) and
        # hands the dataset to the loader, which this class builds itself.
        planned = range(steps * config.batch_size * runtime.world_size)
        super().__init__(
            config=config,
            model=model,
            tokenizer=tokenizer,
            dataset=cast(SafeLanceDataset, planned),
            runtime=runtime,
        )
        if self.runtime.enabled:
            # Each rank resolved its tags itself: a tag moved meanwhile would split ranks
            # over different versions, or leave one waiting in a collective at the end.
            recipes: list[object] = [None] * self.runtime.world_size
            dist.all_gather_object(recipes, self.stream_contract["stream_recipe"])
            if len(set(recipes)) != 1:
                raise ValueError("Ranks opened different versions of the streamed recipe")

    @property
    def stream_contract(self) -> dict[str, int | str | None]:
        """Loader settings a checkpoint of a streamed mix records beside the Trainer's own."""
        # The sources in order, at their resolved versions, decide which rows a cursor names.
        recipe = [
            [source.uri, source.version, source.column, source.passes]
            for source in self.mix.sources
        ]
        contract: dict[str, int | str | None] = {
            "dataloader_num_workers": self.dataloader_num_workers,
            "stream_block_rows": self.mix.config.block_rows,
            "stream_fragment_lanes": self.mix.config.fragment_lanes,
            "stream_recipe": hashlib.sha256(json.dumps(recipe).encode()).hexdigest(),
            "stream_manifest": self.mix.manifest,
        }
        # Recorded only when set, so saves made before micro-batches existed still resume.
        if self.micro_batches > 1:
            contract["stream_micro_batches"] = self.micro_batches
        return contract

    def _init_wandb_tracker(self) -> None:
        """Start or rewind the tracker as `Trainer` does, and record the mix's manifest digest in its config."""
        super()._init_wandb_tracker()
        # Rank zero only: other ranks have no run.
        if self.run is not None:
            self.run.config.update({"mix_manifest": self.mix.manifest}, allow_val_change=True)

    def _inner_training_loop(self, dataloader: Iterable[Batch], start_step: int) -> None:
        """Train as `Trainer` does, on batches balanced between ranks if `balance_ranks` is set."""
        if self.balance_ranks and self.runtime.enabled:
            dataloader = BalancedBatches(
                dataloader,
                self.runtime,
                max_documents=self.batch_size,
                work=lambda length: self.flops_per_token(length) * length,
            )
        super()._inner_training_loop(dataloader, start_step)

    def _forward_backward(
        self, batch: Batch, loss_scale: torch.Tensor | None = None
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Run forward and backward as `Trainer` does, over `micro_batches` parts of the batch, and return the update's per-rank mean losses and target counts.

        Each part's loss is weighed by its share of the update's targets over all ranks, so the summed gradient is the whole update's.
        """
        if self.micro_batches == 1:
            return super()._forward_backward(batch, loss_scale)
        parts = split_packed(batch, self.micro_batches)
        counts = torch.stack([(part["labels"] != -100).sum() for part in parts]).to(self.device)
        if self.runtime.enabled:
            dist.all_reduce(counts)
        shares = counts / counts.sum().clamp_min(1)
        if loss_scale is not None:
            shares = shares * loss_scale
        loss_sum = token_sum = None
        ddp = isinstance(self.training_model, DDP)
        for index, part in enumerate(parts):
            # Gradients are reduced between ranks once, after the last part.
            last = index == len(parts) - 1
            with nullcontext() if last or not ddp else self.training_model.no_sync():
                losses, tokens = super()._forward_backward(part, shares[index])
            weighted = losses * tokens
            loss_sum = weighted if loss_sum is None else loss_sum + weighted
            # A copy: with CUDA graphs the next part's pass reuses this output's memory.
            token_sum = tokens.clone() if token_sum is None else token_sum + tokens
        assert loss_sum is not None and token_sum is not None  # at least one part
        return loss_sum / token_sum.clamp_min(1), token_sum

    def _get_training_dataloader(self, skip_batches: int = 0) -> DataLoader:
        """Build a loader whose workers each yield whole batches of their own stream."""
        collator = LanceBatchCollator(
            self.tokenizer, self.ds_input_column, pack_sequences=self.pack_sequences
        )
        batches = self.mix.batches(
            batch_size=self.batch_size,
            seed=self.seed,
            rank=self.runtime.rank,
            world_size=self.runtime.world_size,
            workers=self.dataloader_num_workers,
            skip=skip_batches,
            max_batches=self.total_steps,
            micro_batches=self.micro_batches,
        )
        # As the Trainer's loader, except that `batch_size=None` passes each ready batch
        # through the collator unbatched.
        return DataLoader(
            batches,
            batch_size=None,
            num_workers=self.dataloader_num_workers,
            collate_fn=collator.collate_fn,
            multiprocessing_context="spawn" if self.dataloader_num_workers > 0 else None,
            pin_memory=self.device.type == "cuda",
            prefetch_factor=self.dataloader_prefetch_factor,
            persistent_workers=self.dataloader_num_workers > 0,
            generator=torch.Generator().manual_seed(self.seed),
        )

    def state_dict(self) -> dict[str, Any]:
        """Return the Trainer's state, with the stream's loader settings in its `config`."""
        state = super().state_dict()
        state["config"] = state["config"] | self.stream_contract
        return state

    def validate_state_dict(
        self, state: Mapping[str, Any] | TrainerCheckpoint
    ) -> TrainerCheckpoint:
        """Refuse a checkpoint whose stream settings differ, then validate the rest as `Trainer`.

        Raises:
            `ValueError`: If the recipe, its manifest, loader workers, block rows or lanes changed, or as `Trainer` does.
        """
        if isinstance(state, TrainerCheckpoint):
            saved = state.config
        else:
            saved = state.get("config", {}) if state else {}
        if {key: saved.get(key) for key in self.stream_contract} != self.stream_contract:
            raise ValueError(
                "Checkpoint's streamed recipe, manifest, loader workers, block rows or lanes changed"
            )

        config = {key: value for key, value in saved.items() if key not in self.stream_contract}
        if isinstance(state, TrainerCheckpoint):
            checkpoint = super().validate_state_dict(state.model_copy(update={"config": config}))
        else:
            checkpoint = super().validate_state_dict(
                {**state, "config": config} if state else state
            )
        # `load_state_dict` validates the returned checkpoint again, so it keeps the stream keys.
        return checkpoint.model_copy(update={"config": dict(saved)})


def split_packed(batch: Batch, parts: int) -> list[Batch]:
    """Cut a packed batch into `parts` batches of whole documents, each cut at the document boundary nearest an equal share of the tokens. A batch of fewer documents, the collator's one with no targets included, is filled up with parts of one position and no target, so every rank runs as many passes and collectives as the others.

    Raises:
        `ValueError`: If the batch has targets but is not packed.
    """
    if "cu_seq_lens" not in batch and (batch["labels"] != -100).any():
        raise ValueError("only a packed batch, with cu_seq_lens, can be cut between documents")
    bounds = batch["cu_seq_lens"].tolist() if "cu_seq_lens" in batch else [0]
    documents, width = len(bounds) - 1, bounds[-1]
    kept = min(documents, parts)
    cuts = [0]
    for part in range(1, kept):
        target = part * width / kept
        nearest = min(range(documents + 1), key=lambda i: abs(bounds[i] - target))
        # Every part keeps at least one document.
        cuts.append(min(max(nearest, cuts[-1] + 1), documents - (kept - part)))
    cuts.append(documents)
    out: list[Batch] = []
    for low, high in itertools.pairwise(cuts if kept else []):
        start, end = bounds[low], bounds[high]
        out.append(
            {
                "input_ids": batch["input_ids"][:, start:end],
                "attention_mask": batch["attention_mask"][:, start:end],
                "labels": batch["labels"][:, start:end],
                "position_ids": batch["position_ids"][:, start:end],
                "cu_seq_lens": batch["cu_seq_lens"][low : high + 1] - start,
            }
        )
    empty: Batch = {
        "input_ids": batch["input_ids"][:, :1],
        "attention_mask": torch.ones_like(batch["input_ids"][:, :1], dtype=torch.bool),
        "labels": torch.full_like(batch["input_ids"][:, :1], -100),
        "position_ids": torch.zeros_like(batch["input_ids"][:, :1]),
        "cu_seq_lens": torch.tensor([0, 1], dtype=torch.int32),
    }
    return out + [empty] * (parts - kept)
