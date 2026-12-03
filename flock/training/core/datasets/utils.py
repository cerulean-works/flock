from dataclasses import dataclass, field
from typing import NotRequired, overload

import lance
import numpy as np
import torch
from lance.torch.data import SafeLanceDataset
from torch.utils.data import Dataset
from typing_extensions import TypedDict

from flock.hub import s3


class Batch(TypedDict, closed=True):
    """Describe aligned `[batch, sequence]` tensors, plus a packed batch's boundaries.

    Attributes:
        input_ids (`torch.Tensor`): Integer token IDs, excluding the final token.
        attention_mask (`torch.Tensor`): Boolean mask; `True` marks a real input token.
        labels (`torch.Tensor`): Next-token IDs already shifted relative to inputs.
            A target is `-100` if either its input or target position is padding.
        position_ids (`torch.Tensor`): Each input's position in its sequence. They
            count from each row's first real token, so left padding does not shift
            them, and restart at zero in each document of a packed batch.
        cu_seq_lens (`torch.Tensor`, *optional*): int32 document boundaries in the
            flattened `[batch * sequence]` axis, from 0 to `batch * sequence`, covering
            every position. Present only in packed batches, which the collator builds
            as one row with no padding.
    """

    input_ids: torch.Tensor
    attention_mask: torch.Tensor
    labels: torch.Tensor
    position_ids: torch.Tensor
    cu_seq_lens: NotRequired[torch.Tensor]


@dataclass(frozen=True, kw_only=True)
class DatasetConfig:
    """Select a Lance dataset and pin the version opened by training.

    Args:
        uri (`str`): Local path or Lance object-storage URI.
        version (`str` or `int`): Lance version number or tag.
    """

    uri: str
    version: str | int = field(doc="Flock hub's version number or tag")


@dataclass(frozen=True, kw_only=True)
class MixSource:
    """Read a pinned Lance dataset a whole number of times within a mix.

    Args:
        dataset ([`training.DatasetConfig`]): Dataset location and required version or tag.
        passes (`int`, *optional*, defaults to `1`): Positive number of times each row is read.
        column (`str`, *optional*, defaults to `"text"`): This dataset's text column.
    """

    dataset: DatasetConfig
    passes: int = 1
    column: str = "text"

    def __post_init__(self) -> None:
        if self.passes < 1:
            raise ValueError(f"passes must be at least 1, got {self.passes}")


@dataclass(frozen=True, kw_only=True)
class MixConfig:
    """Read several pinned Lance datasets as one dataset.

    The mix lists each source's rows `passes` times, so the sampler's one permutation
    shuffles all sources together and one pass over the mix reads each row exactly
    `passes` times.

    Args:
        sources (`tuple[MixSource, ...]`): Non-empty sources, in index order.
        column (`str`, *optional*, defaults to `"text"`): Key under which each row returns its text.
    """

    sources: tuple[MixSource, ...]
    column: str = "text"

    def __post_init__(self) -> None:
        if not self.sources:
            raise ValueError("a mix needs at least one source")


class MixDataset(Dataset[dict[str, str]]):
    """Index the rows of several Lance datasets, each repeated for its passes, as one dataset.

    Global indices cover the sources in order. A source spans `passes * len(dataset)`
    indices from its `start`, and index `start + k` reads its row `k % len(dataset)`.
    Like `SafeLanceDataset`, it opens Lance handles on first read, so spawned loader
    workers open their own.

    Args:
        config ([`training.MixConfig`]): Sources, passes and the returned column name.
        datasets (`list[SafeLanceDataset]`): One opened dataset per source, in the same order.
    """

    def __init__(self, config: MixConfig, datasets: list[SafeLanceDataset]) -> None:
        self.config = config
        self.datasets = datasets
        self.ends = np.cumsum(
            [
                source.passes * len(dataset)
                for source, dataset in zip(config.sources, datasets, strict=True)
            ]
        )
        self._handles: list[lance.LanceDataset] | None = None

    def __len__(self) -> int:
        return int(self.ends[-1])

    def __getitem__(self, index: int) -> dict[str, str]:
        return self.__getitems__([index])[0]

    def __getitems__(self, indices: list[int]) -> list[dict[str, str]]:
        """Read rows in the requested order, one `take` per source."""
        positions = np.asarray(indices, dtype=np.int64)
        if positions.size and (positions.min() < 0 or positions.max() >= len(self)):
            raise IndexError(f"mix indices must lie in [0, {len(self)})")
        if self._handles is None:
            self._handles = [
                lance.dataset(dataset.uri, **dataset.dataset_options) for dataset in self.datasets
            ]

        # `right` skips empty sources, whose end equals the previous source's.
        owners = np.searchsorted(self.ends, positions, side="right")
        texts = [""] * len(indices)
        for owner, (source, dataset, handle) in enumerate(
            zip(self.config.sources, self.datasets, self._handles, strict=True)
        ):
            slots = np.flatnonzero(owners == owner)
            if not slots.size:
                continue
            start = self.ends[owner] - source.passes * len(dataset)
            rows = (positions[slots] - start) % len(dataset)
            column = handle.take(rows.tolist(), columns=[source.column]).column(0)
            for slot, text in zip(slots.tolist(), column.to_pylist()):
                texts[slot] = text
        return [{self.config.column: text} for text in texts]


@overload
def get_dataset(config: DatasetConfig) -> SafeLanceDataset: ...
@overload
def get_dataset(config: MixConfig) -> MixDataset: ...
def get_dataset(config: DatasetConfig | MixConfig) -> SafeLanceDataset | MixDataset:
    """Open a pinned Lance dataset, or a mix of them, with renewable credentials for S3 storage.

    Args:
        config ([`training.DatasetConfig`] or [`training.MixConfig`]):
            Dataset location and required version or tag, or a mix of such datasets.

    Returns:
        `SafeLanceDataset` or [`training.MixDataset`]: Indexable dataset suitable for spawned
        loader workers.

    For `s3://`, `s3a://` and `s3n://` URIs, configure read-only credentials for
    `cerulean-labs` using `flock.hub.s3.get_process` before opening the dataset.
    This changes the process environment inherited by workers. Local paths
    leave credential configuration untouched.
    """
    configs = [s.dataset for s in config.sources] if isinstance(config, MixConfig) else [config]
    if any(c.uri.startswith(("s3://", "s3a://", "s3n://")) for c in configs):
        s3.get_process(org="cerulean-labs", read_only=True)
    # Spawned workers inherit the native credential-process configuration.
    opened = [SafeLanceDataset(uri=c.uri, dataset_options={"version": c.version}) for c in configs]
    return MixDataset(config, opened) if isinstance(config, MixConfig) else opened[0]
