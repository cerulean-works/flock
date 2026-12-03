"""CPU checks for packing: best-fit decreasing and packed collation."""

import random
from itertools import pairwise

import pytest
import torch
from transformers import TokenizersBackend

from flock.training.core.datasets.collators import LanceBatchCollator
from flock.training.core.datasets.packing import best_fit_decreasing


def reference_fills(sizes: list[int], capacity: int) -> list[int]:
    """Independent quadratic best-fit decreasing: each row's filled size, sorted."""
    fills: list[int] = []
    for item in sorted(range(len(sizes)), key=lambda index: (-sizes[index], index)):
        fits = [row for row, used in enumerate(fills) if capacity - used >= sizes[item]]
        if fits:
            fills[min(fits, key=lambda row: capacity - fills[row])] += sizes[item]
        else:
            fills.append(sizes[item])
    return sorted(fills)


@pytest.mark.parametrize("capacity", [1, 7, 16, 100])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_best_fit_decreasing_matches_a_reference_packing(capacity: int, seed: int) -> None:
    generator = random.Random(seed)
    sizes = [generator.randint(1, capacity) for _ in range(200)]
    offsets, items = best_fit_decreasing(sizes, capacity=capacity)
    rows = [items[start:stop] for start, stop in pairwise(offsets)]
    # Rows hold the original item indices, each exactly once.
    assert sorted(items) == list(range(len(sizes)))
    assert all(sum(sizes[i] for i in row) <= capacity for row in rows)
    # Rows with equal free space are interchangeable, so compare the fills.
    assert sorted(sum(sizes[i] for i in row) for row in rows) == reference_fills(sizes, capacity)
    assert best_fit_decreasing(sizes, capacity=capacity) == (offsets, items)


TEXTS = [{"text": "d b c"}, {"text": "a"}, {"text": "a b"}, {"text": "b c d a b"}]


def test_packed_collation_lays_documents_end_to_end(tokenizer: TokenizersBackend) -> None:
    tokenizer.model_max_length = 4
    batch = LanceBatchCollator(tokenizer, "text", pack_sequences=True).collate_fn(TEXTS)
    # One row; the last document is truncated to 4 tokens, and "a" has no target.
    # The last input of a document predicts that document's last token, never the next one.
    assert batch["input_ids"].tolist() == [[5, 3, 2, 3, 4, 5]]
    assert batch["labels"].tolist() == [[3, 4, 3, 4, 5, 2]]
    assert batch["position_ids"].tolist() == [[0, 1, 0, 0, 1, 2]]
    assert batch["attention_mask"].all()
    assert batch["cu_seq_lens"].dtype == torch.int32
    assert batch["cu_seq_lens"].tolist() == [0, 2, 3, 6]


@pytest.mark.parametrize("pack_sequences", [False, True])
def test_batches_without_inputs(tokenizer: TokenizersBackend, pack_sequences: bool) -> None:
    collator = LanceBatchCollator(tokenizer, "text", pack_sequences=pack_sequences)
    # An empty batch, or documents too short to have an input, give one padding position.
    for rows in ([], [{"text": ""}, {"text": "a"}]):
        batch = collator.collate_fn(rows)
        assert "cu_seq_lens" not in batch
        assert batch["input_ids"].shape == (1, 1)
        assert batch["labels"].tolist() == [[-100]]
