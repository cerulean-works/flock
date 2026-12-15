import heapq
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import cast

import torch
import torch.distributed as dist

from flock.training.core.datasets.utils import Batch
from flock.training.core.distributed import DistributedRuntime


class BalancedBatches:
    """Trade whole documents between ranks so that every rank does about the same work per update.

    A synchronous update waits for its busiest rank, and equal rows give ranks unequal tokens. Each update keeps exactly the documents its ranks read, so its targets, its mean loss and the batch cursor are those of the plain loader: only the rank that computes a document changes. The Trainer already weights each rank by its valid targets.

    Documents go, longest first, to the rank with the least work so far (longest processing time first, Graham 1969). Every rank derives the same split from the gathered lengths, then sends each document to the rank that trains on it. Both exchanges run between hosts over Gloo, one update ahead on a thread: the split is needed on the host, and reading it from the GPU would stall the step.

    Args:
        batches (`Iterable[Batch]`): This rank's packed batches. Every rank must yield as many.
        runtime ([`training.core.distributed.DistributedRuntime`]): Runtime of several ranks, with its process group initialized.
        max_documents (`int`): Most documents one rank reads for an update.
        work (`Callable[[int], int]`): Cost of a document of a given length, such as its model FLOPs.
    """

    def __init__(
        self,
        batches: Iterable[Batch],
        runtime: DistributedRuntime,
        *,
        max_documents: int,
        work: Callable[[int], int],
    ) -> None:
        self.batches = batches
        self.runtime = runtime
        self.max_documents = max_documents
        self.work = work
        # Every rank is a member, so this is a group and never the non-member placeholder.
        self.group = cast(dist.ProcessGroup, dist.new_group(backend="gloo"))

    def __iter__(self) -> Iterator[Batch]:
        # Reading and balancing the next batch takes a few milliseconds of every rank's host, so a
        # thread does it while the GPU computes the current one. One thread keeps the exchanges in
        # the same order on every rank.
        pool = ThreadPoolExecutor(max_workers=1)
        balanced = map(self.balance, self.batches)
        try:
            pending = pool.submit(lambda: next(balanced, None))
            while (batch := pending.result()) is not None:
                pending = pool.submit(lambda: next(balanced, None))
                yield batch
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def balance(self, batch: Batch) -> Batch:
        """Return this rank's share of the documents that all ranks read for one update."""
        ranks, rank = self.runtime.world_size, self.runtime.rank
        # A batch with no targets is one placeholder position without document boundaries.
        own = batch["cu_seq_lens"].diff().tolist() if "cu_seq_lens" in batch else []
        padded = torch.tensor(own + [0] * (self.max_documents - len(own)))
        gathered = torch.empty(ranks * self.max_documents, dtype=torch.int64)
        dist.all_gather_single(gathered, padded, group=self.group)

        # Every document of the update as (length, reader), in rank order and then reading order.
        documents = [
            (length, index // self.max_documents)
            for index, length in enumerate(gathered.tolist())
            if length
        ]
        if len(documents) < ranks:
            return batch  # Too few to give every rank one; every rank decides alike.

        owners = [0] * len(documents)
        loads = [(0, owner) for owner in range(ranks)]
        for index in sorted(range(len(documents)), key=lambda i: -documents[i][0]):
            load, owner = loads[0]
            owners[index] = owner
            heapq.heapreplace(loads, (load + self.work(documents[index][0]), owner))

        # Each rank sends its documents grouped by owner, so what a rank receives is already in
        # the order of `documents`.
        tokens = torch.stack((batch["input_ids"][0], batch["labels"][0]), dim=1).int()
        own_owners = [
            owner for owner, (_, reader) in zip(owners, documents, strict=True) if reader == rank
        ]
        outgoing = [tokens[:0]]
        send_sizes, receive_sizes = [0] * ranks, [0] * ranks
        pieces = tokens.split(own) if own else ()
        for index in sorted(range(len(own)), key=own_owners.__getitem__):
            outgoing.append(pieces[index])
            send_sizes[own_owners[index]] += own[index]
        lengths = []
        for owner, (length, reader) in zip(owners, documents, strict=True):
            if owner == rank:
                lengths.append(length)
                receive_sizes[reader] += length
        received = torch.empty(sum(lengths), 2, dtype=torch.int32)
        dist.all_to_all_single(
            received, torch.cat(outgoing), receive_sizes, send_sizes, group=self.group
        )

        input_ids, labels = received.long().T.contiguous()[:, None].unbind()
        # The loader pinned the batch it read. A copy from unpinned memory would wait for the GPU.
        pin = self.runtime.device.type == "cuda"
        balanced = {
            "input_ids": input_ids,
            "attention_mask": torch.ones_like(input_ids, dtype=torch.bool),
            "labels": labels,
            "position_ids": torch.cat([torch.arange(length) for length in lengths])[None],
            "cu_seq_lens": torch.tensor([0, *lengths], dtype=torch.int32).cumsum(
                0, dtype=torch.int32
            ),
        }
        return cast(Batch, {k: v.pin_memory() if pin else v for k, v in balanced.items()})
