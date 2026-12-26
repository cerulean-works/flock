import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any, cast

import torch
import torch.distributed as dist
from lance.torch.data import SafeLanceDataset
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
        joined_ranks (`int`, *optional*, defaults to `1`): Read rows as a run on `joined_ranks` times the ranks would: each rank's batch joins the batches of that many of its ranks, `batch_size / joined_ranks` rows each (`MixStream.batches`), so a run on fewer GPUs draws a wider run's rows in the same updates. With `micro_batches` equal to it, each micro-batch is one of those ranks' batches, except that a row of fewer than two tokens has no document and shifts the cut by one.

    Raises:
        `ValueError`: If `balance_ranks` is set without `pack_sequences`, `joined_ranks` does not divide `batch_size`, or as `Trainer` does.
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
        joined_ranks: int = 1,
    ) -> None:
        if balance_ranks and not config.pack_sequences:
            raise ValueError("balance_ranks trades packed documents; set pack_sequences=True")
        if joined_ranks < 1 or config.batch_size % joined_ranks:
            raise ValueError(f"joined_ranks must divide batch_size, got {joined_ranks}")
        self.balance_ranks = balance_ranks
        self.joined_ranks = joined_ranks
        runtime = runtime if runtime is not None else DistributedRuntime.from_env()
        self.mix = mix
        steps = mix.steps(
            config.batch_size // joined_ranks,
            runtime.world_size * joined_ranks,
            config.dataloader_num_workers,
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
        # Recorded only when set, so saves of runs that never joined ranks still resume.
        if self.joined_ranks > 1:
            contract["stream_joined_ranks"] = self.joined_ranks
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

    def _get_training_dataloader(self, skip_batches: int = 0) -> DataLoader:
        """Build a loader whose workers each yield whole batches of their own stream."""
        collator = LanceBatchCollator(
            self.tokenizer, self.ds_input_column, pack_sequences=self.pack_sequences
        )
        batches = self.mix.batches(
            batch_size=self.batch_size // self.joined_ranks,
            seed=self.seed,
            rank=self.runtime.rank,
            world_size=self.runtime.world_size,
            workers=self.dataloader_num_workers,
            skip=skip_batches,
            max_batches=self.total_steps,
            joined_ranks=self.joined_ranks,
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
