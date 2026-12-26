import itertools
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


def split_batch(batch: Batch, parts: int) -> list[Batch]:
    """Cut a batch into `parts` batches of consecutive whole documents (packed) or rows, each cut at the boundary nearest an equal share of the positions, so the parts are about as large as one another.

    Every part keeps at least one document. A batch of fewer documents than `parts` is filled up with parts of one position and no target (a packed one, if the batch is), so every rank still runs `parts` passes.
    """
    bounds = batch.get("cu_seq_lens")
    if bounds is None:
        rows, width = batch["input_ids"].shape
        ends = [row * width for row in range(rows + 1)]
    else:
        ends = bounds.tolist()
    units = len(ends) - 1
    kept = min(units, parts)
    cuts = [0]
    for part in range(1, kept):
        share = part * ends[-1] / kept
        nearest = min(range(units + 1), key=lambda unit: abs(ends[unit] - share))
        cuts.append(min(max(nearest, cuts[-1] + 1), units - (kept - part)))
    cuts.append(units)
    out: list[Batch] = []
    for low, high in itertools.pairwise(cuts if kept else []):
        if bounds is None:
            out.append(
                {
                    "input_ids": batch["input_ids"][low:high],
                    "attention_mask": batch["attention_mask"][low:high],
                    "labels": batch["labels"][low:high],
                    "position_ids": batch["position_ids"][low:high],
                }
            )
        else:
            # A packed batch is one row of its documents end to end.
            start, end = ends[low], ends[high]
            out.append(
                {
                    "input_ids": batch["input_ids"][:, start:end],
                    "attention_mask": batch["attention_mask"][:, start:end],
                    "labels": batch["labels"][:, start:end],
                    "position_ids": batch["position_ids"][:, start:end],
                    "cu_seq_lens": bounds[low : high + 1] - start,
                }
            )
    first = batch["input_ids"][:1, :1]
    filler: Batch = {
        "input_ids": first,
        "attention_mask": torch.ones_like(first, dtype=torch.bool),
        "labels": torch.full_like(first, -100),
        "position_ids": torch.zeros_like(first),
    }
    if bounds is not None:
        # The same inputs as a packed part, so a compiled model takes the same path.
        filler["cu_seq_lens"] = torch.tensor([0, 1], dtype=torch.int32)
    return out + [filler] * (parts - kept)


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
