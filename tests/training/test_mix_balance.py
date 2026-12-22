"""Check that ranks trade documents without changing an update, on local Gloo workers."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

from flock.training.core.distributed import DistributedRuntime
from flock.training.experiments.mix.balance import BalancedBatches

if TYPE_CHECKING:
    from pathlib import Path

    from flock.training.core.datasets.utils import Batch

RANKS = 3


def packed(lengths: list[int], first_token: int) -> Batch:
    """Pack documents of consecutive token IDs, each ending in an ignored target."""
    total = sum(lengths)
    input_ids = torch.arange(first_token, first_token + total)[None]
    labels = input_ids + 1
    ends = torch.tensor(lengths).cumsum(0)
    labels[0, ends - 1] = -100
    return {
        "input_ids": input_ids,
        "attention_mask": torch.ones_like(input_ids, dtype=torch.bool),
        "labels": labels,
        "position_ids": torch.cat([torch.arange(length) for length in lengths])[None],
        "cu_seq_lens": torch.tensor([0, *ends.tolist()], dtype=torch.int32),
    }


def placeholder() -> Batch:
    """The collator's batch for rows without a single target."""
    return {
        "input_ids": torch.zeros((1, 1), dtype=torch.long),
        "attention_mask": torch.ones((1, 1), dtype=torch.bool),
        "labels": torch.full((1, 1), -100),
        "position_ids": torch.zeros((1, 1), dtype=torch.long),
    }


def documents(batch: Batch) -> list[tuple[list[int], list[int], list[int]]]:
    """Each document's tokens, targets and positions."""
    sizes = batch["cu_seq_lens"].diff().tolist()
    fields = (batch["input_ids"][0], batch["labels"][0], batch["position_ids"][0])
    return [
        (ids.tolist(), labels.tolist(), positions.tolist())
        for ids, labels, positions in zip(*(field.split(sizes) for field in fields), strict=True)
    ]


def _check_balance(rank: int, rendezvous: str) -> None:
    torch.set_num_threads(1)
    dist.init_process_group(
        "gloo",
        init_method=rendezvous,
        rank=rank,
        world_size=RANKS,
        timeout=timedelta(seconds=30),
    )
    try:
        updates = [
            [[90, 80, 70, 60], [1, 2, 3], [40, 5, 5]],  # one busy rank
            [[8, 8], [8, 8], [8, 8]],  # already even
            [[], [30, 20, 10], [7]],  # a rank that read no targets
            [[5], [], [6]],  # fewer documents than ranks
        ]
        read: list[list[Batch]] = [
            [
                packed(lengths, 1000 * reader + 1) if lengths else placeholder()
                for reader, lengths in enumerate(update)
            ]
            for update in updates
        ]
        runtime = DistributedRuntime(rank, rank, RANKS, torch.device("cpu"))
        batches = BalancedBatches(
            [update[rank] for update in read],
            runtime,
            max_documents=4,
            work=lambda length: length * (100 + length),
        )
        balanced = list(batches)
        assert len(balanced) == len(updates)

        for update, given, batch in zip(updates[:3], read[:3], balanced[:3], strict=True):
            assert batch["attention_mask"].all()
            assert batch["cu_seq_lens"].dtype == torch.int32
            held: list[list[tuple[list[int], list[int], list[int]]]] = [[]] * RANKS
            dist.all_gather_object(held, documents(batch))
            # Every document read is trained on once, unchanged.
            wanted = [doc for b in given if "cu_seq_lens" in b for doc in documents(b)]
            assert sorted(doc for share in held for doc in share) == sorted(wanted)
            # Longest first leaves the busiest rank at most one document above the idlest.
            work = [sum(len(ids) * (100 + len(ids)) for ids, _, _ in share) for share in held]
            longest = max(length for lengths in update for length in lengths)
            assert max(work) - min(work) <= longest * (100 + longest)
            assert all(held)
        assert balanced[0]["input_ids"].numel() < 150  # rank 0 read 300 of the 356 tokens

        assert balanced[3] is read[3][rank]
    finally:
        dist.destroy_process_group()


def test_ranks_trade_documents_and_the_update_keeps_them_all(tmp_path: Path) -> None:
    mp.spawn(_check_balance, args=((tmp_path / "rendezvous").as_uri(),), nprocs=RANKS, join=True)
