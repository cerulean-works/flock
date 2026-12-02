from typing import Any

import torch
from transformers import TokenizersBackend

from flock.training.core.datasets.utils import Batch


class LanceBatchCollator:
    """Tokenize text rows into padded inputs and already shifted next-token targets.

    This module-level class is pickleable for spawned DataLoader workers.

    Args:
        tokenizer (`TokenizersBackend`): Tokenizer with padding and length configured.
        input_column (`str`): Text field in each dataset row.
        token_chunks (`bool`, *optional*, defaults to `False`): Rows are chunks from a
            `TokenChunkDataset` instead of text.
    """

    def __init__(
        self, tokenizer: TokenizersBackend, input_column: str, *, token_chunks: bool = False
    ) -> None:
        """Store the tokenizer and source text column for worker-side collation."""
        self.tokenizer = tokenizer
        self.input_column = input_column
        self.token_chunks = token_chunks

    def collate_fn(self, batch: list[dict[str, Any]]) -> Batch:
        """Pad and truncate rows, then align inputs with next-token labels.

        Args:
            batch (`list[dict[str, Any]]`): Rows containing the configured text field,
                `TokenChunkDataset` chunks, or packed rows holding `_flock_chunks`.

        Returns:
            `Batch`: Tensors of shape `[rows, padded_length - 1]`. Invalid targets
            use `-100`, including padding-to-text transitions with left padding.
            Packed rows, which hold `_flock_chunks`, also give `cu_seq_lens` and are
            padded to the row with the most inputs.

        Raises:
            `KeyError`: If a row lacks the configured input column.
        """
        if not batch:
            # Run attention on a valid input, but contribute no targets or loss.
            return {
                "input_ids": torch.full((1, 1), self.tokenizer.pad_token_id, dtype=torch.long),
                "attention_mask": torch.ones((1, 1), dtype=torch.bool),
                "labels": torch.full((1, 1), -100, dtype=torch.long),
                "position_ids": torch.zeros((1, 1), dtype=torch.long),
            }
        # Packed rows hold their chunks under `_flock_chunks`.
        if "_flock_chunks" in batch[0]:
            return self._collate_packed(batch)

        # It is up to the model to set max length, padding side and padding token
        if self.token_chunks:
            tokenized = self.tokenizer.pad(
                {"input_ids": [row["_flock_chunk_ids"] for row in batch]},
                return_tensors="pt",
                padding=True,
                return_attention_mask=True,
            )
        else:
            tokenized = self.tokenizer(
                [row[self.input_column] for row in batch],
                return_tensors="pt",
                padding=True,
                truncation=True,
            )
        input_ids = tokenized["input_ids"]
        mask = tokenized["attention_mask"].bool()

        labels = input_ids[:, 1:].clone()
        # Both the input and the target is real
        valid = mask[:, :-1] & mask[:, 1:]
        # PyTorch CE loss ignores labels of target -100
        labels.masked_fill_(~valid, -100)
        input_mask = mask[:, :-1]

        return {
            "input_ids": input_ids[:, :-1],
            "attention_mask": input_mask,
            "labels": labels,
            "position_ids": (input_mask.long().cumsum(-1) - 1).clamp_min(0),
        }

    def _collate_packed(self, batch: list[dict[str, Any]]) -> Batch:
        """Lay out each packed row's chunks as documents, padded to the longest row.

        Each chunk of `L` token IDs becomes one document of `L - 1` inputs with its own
        shifted targets, so no target crosses a document boundary. Positions restart at
        zero in each document. A row's unused tail is padding: one more document, with
        no targets and a `False` mask. `cu_seq_lens` covers every position of the
        flattened batch.
        """
        chunks = [
            [
                torch.as_tensor(chunk["_flock_chunk_ids"], dtype=torch.long)
                for chunk in item["_flock_chunks"]
            ]
            for item in batch
        ]
        rows = len(chunks)
        width = max(sum(len(ids) - 1 for ids in row) for row in chunks)

        input_ids = torch.full((rows, width), self.tokenizer.pad_token_id, dtype=torch.long)
        labels = torch.full((rows, width), -100, dtype=torch.long)
        attention_mask = torch.zeros((rows, width), dtype=torch.bool)
        position_ids = torch.zeros((rows, width), dtype=torch.long)
        lengths: list[int] = []

        for row, row_chunks in enumerate(chunks):
            start = 0
            for ids in row_chunks:
                stop = start + len(ids) - 1
                input_ids[row, start:stop] = ids[:-1]
                labels[row, start:stop] = ids[1:]
                attention_mask[row, start:stop] = True
                position_ids[row, start:stop] = torch.arange(stop - start)
                lengths.append(stop - start)
                start = stop
            if start < width:
                position_ids[row, start:] = torch.arange(width - start)
                lengths.append(width - start)

        cu_seq_lens = torch.zeros(len(lengths) + 1, dtype=torch.int32)
        cu_seq_lens[1:] = torch.tensor(lengths).cumsum(0)
        return {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "labels": labels,
            "position_ids": position_ids,
            "cu_seq_lens": cu_seq_lens,
        }
