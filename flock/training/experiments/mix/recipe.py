from dataclasses import dataclass

import lance
import numpy as np
from lance.torch.data import SafeLanceDataset
from torch.utils.data import Dataset

from flock.hub import s3
from flock.training.core.datasets.utils import DatasetConfig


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

    The mix lists each source's rows `passes` times, so the sampler's one permutation shuffles all sources together and one pass over the mix reads each row exactly `passes` times.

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

    Global indices cover the sources in order. A source spans `passes * len(dataset)` indices from its `start`, and index `start + k` reads its row `k % len(dataset)`. Like `SafeLanceDataset`, it opens Lance handles on first read, so spawned loader workers open their own.

    Args:
        config (`MixConfig`): Sources, passes and the returned column name.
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


def open_mix(config: MixConfig) -> MixDataset:
    """Open a mix's pinned datasets, with read-only `cerulean-labs` credentials for S3 storage.

    Pass the result to `Trainer` as its `dataset`: the Trainer's sampler shuffles all rows of all passes together and reads them by random `take`, which suits local copies. For object storage, stream the mix instead ([`MixStreamConfig`]).

    Args:
        config (`MixConfig`): Sources, passes and the returned column name.
    """
    if any(s.dataset.uri.startswith(("s3://", "s3a://", "s3n://")) for s in config.sources):
        # Spawned workers inherit the native credential-process configuration.
        s3.get_process(org="cerulean-labs", read_only=True)
    opened = []
    for source in config.sources:
        # The number, not a tag, so workers read the rows this process counted.
        version = lance.dataset(source.dataset.uri, version=source.dataset.version).version
        opened.append(
            SafeLanceDataset(uri=source.dataset.uri, dataset_options={"version": version})
        )
    return MixDataset(config, opened)
