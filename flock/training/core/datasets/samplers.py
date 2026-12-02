import logging
from collections.abc import Iterator

import torch
from torch.utils.data import Sampler


class ResumableBatchDataSampler(Sampler[list[int]]):
    """Yield deterministic index batches while skipping a saved batch prefix.

    Each iteration reconstructs the same permutation with a private generator.
    `len(sampler)` reports the pass length, capped at `max_batches`, including skipped batches.

    Args:
        batch_size (`int`): Positive rows per batch.
        dataset_size (`int`): Nonnegative number of rows.
        shuffle (`bool`, *optional*, defaults to `True`): Shuffle row indices.
        seed (`int`, *optional*, defaults to `42`): Private permutation seed.
        batch_cursor (`int`, *optional*, defaults to `0`): Completed global batches to skip.
        rank (`int`, *optional*, defaults to `0`): Worker rank in `[0, world_size)`.
        world_size (`int`, *optional*, defaults to `1`): Total number of workers
        max_batches (`int`, *optional*): Stop after this many batches of the pass.
        drop_last (`bool`, *optional*, defaults to `False`): Drop the final partial batch.
    """

    def __init__(
        self,
        batch_size: int,
        dataset_size: int,
        shuffle: bool = True,
        seed: int = 42,
        batch_cursor: int = 0,
        rank: int = 0,
        world_size: int = 1,
        yield_empty_last_batch: bool | None = None,
        max_batches: int | None = None,
        drop_last: bool = False,
    ) -> None:
        """Store batching settings without consuming the global RNG stream.

        Args:
            batch_size (`int`): Positive rows per batch.
            dataset_size (`int`): Nonnegative number of rows.
            shuffle (`bool`, *optional*, defaults to `True`): Shuffle row indices.
            seed (`int`, *optional*, defaults to `42`): Private permutation seed.
            batch_cursor (`int`, *optional*, defaults to `0`): Completed global batches to skip.
            rank (`int`, *optional*, defaults to `0`): Worker rank in `[0, world_size)`.
            world_size (`int`, *optional*, defaults to `1`): Total number of workers
            yield_empty_last_batch (`bool`, *optional*, defaults to `True`):
                Yield an empty batch if other ranks still have data to yield.
            max_batches (`int`, *optional*): Cap the number of global updates.
            drop_last (`bool`, *optional*, defaults to `False`): Drop the final partial global batch.
        """
        super().__init__()
        self.dataset_size = dataset_size
        self.batch_size = batch_size
        self.shuffle = shuffle
        self.seed = seed
        self.batch_cursor = batch_cursor
        self.rank = rank
        self.world_size = world_size
        self.yield_empty_last_batch = (
            yield_empty_last_batch if yield_empty_last_batch is not None else True
        )

        self.logger = logging.getLogger(__name__)

        if rank < 0 or world_size < 1 or rank >= world_size:
            raise ValueError(
                f"Invalid rank {rank} for world size {world_size}. Rank must be in [0, world_size)."
            )

        if yield_empty_last_batch is not None and world_size == 1:
            self.logger.warning(
                "yield_empty_last_batch is set but world_size is 1. This setting has no effect in single-worker mode."
            )

        self.max_batches = max_batches
        self.drop_last = drop_last

    def __len__(self) -> int:
        """Return the capped per-rank batch count before applying the cursor."""
        full_batches, remainder = divmod(self.dataset_size, self.batch_size * self.world_size)
        batches = full_batches + int(
            not self.drop_last
            and remainder > 0
            and (self.yield_empty_last_batch or self.batch_size * self.rank < remainder)
        )
        return batches if self.max_batches is None else min(batches, self.max_batches)

    def __iter__(self) -> Iterator[list[int]]:
        """Yield row-index lists after the configured number of skipped batches."""
        generator = torch.Generator()
        generator.manual_seed(self.seed)

        indices = (
            torch.randperm(self.dataset_size, generator=generator)
            if self.shuffle
            else range(self.dataset_size)
        )

        for batch_idx in range(self.batch_cursor, len(self)):
            start = self.batch_size * (batch_idx * self.world_size + self.rank)
            end = start + self.batch_size
            batch = indices[start:end]
            yield batch.tolist() if isinstance(batch, torch.Tensor) else list(batch)
