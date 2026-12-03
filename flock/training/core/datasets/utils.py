from dataclasses import dataclass, field
from typing import NotRequired

import torch
from lance.torch.data import SafeLanceDataset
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


def get_dataset(config: DatasetConfig) -> SafeLanceDataset:
    """Open a pinned Lance dataset with renewable credentials for S3 storage.

    Args:
        config ([`training.DatasetConfig`]): Dataset location and required version or tag.

    Returns:
        `SafeLanceDataset`: Indexable dataset suitable for spawned loader workers.

    For `s3://`, `s3a://` and `s3n://` URIs, configure read-only credentials for
    `cerulean-labs` using `flock.hub.s3.get_process` before opening the dataset.
    This changes the process environment inherited by workers. Local paths
    leave credential configuration untouched.
    """
    if config.uri.startswith(("s3://", "s3a://", "s3n://")):
        s3.get_process(org="cerulean-labs", read_only=True)
    # Spawned workers inherit the native credential-process configuration.
    return SafeLanceDataset(
        uri=config.uri,
        dataset_options={"version": config.version},
    )
