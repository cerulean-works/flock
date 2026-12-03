from typing import Any

import torch
from transformers import TokenizersBackend

from flock.training.core.datasets.utils import Batch


class LanceBatchCollator:
    """Tokenize text rows into padded or packed inputs and already shifted next-token targets.

    This module-level class is pickleable for spawned DataLoader workers.

    Args:
        tokenizer (`TokenizersBackend`): Tokenizer with padding and length configured.
        input_column (`str`): Text field in each dataset row.
        pack_sequences (`bool`, *optional*, defaults to `False`): Lay the batch's
            documents end to end in one row, with `cu_seq_lens` marking where each
            starts and stops. Without it, each row is one padded document.
    """

    def __init__(
        self,
        tokenizer: TokenizersBackend,
        input_column: str,
        *,
        pack_sequences: bool = False,
    ) -> None:
        """Store the tokenizer and source text column for worker-side collation."""
        self.tokenizer = tokenizer
        self.input_column = input_column
        self.pack_sequences = pack_sequences

    def collate_fn(self, batch: list[dict[str, Any]]) -> Batch:
        """Pad and truncate rows, align inputs with next-token labels, then pack if set.

        Args:
            batch (`list[dict[str, Any]]`): Rows containing the configured text field.

        Returns:
            `Batch`: Tensors of shape `[rows, padded_length - 1]`. Invalid targets
            use `-100`, including padding-to-text transitions with left padding.
            Packed, one row of `[1, real_inputs]` with the padding removed and
            `cu_seq_lens` marking each document. A batch with no inputs at all gives
            one padding position with no target.

        Raises:
            `KeyError`: If a row lacks the configured input column.
        """
        if not batch:
            return self._no_targets()

        # It is up to the model to set max length, padding side and padding token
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

        # Documents of fewer than two tokens have no inputs; if none has any, the
        # sequence would be empty.
        if not input_mask.any():
            return self._no_targets()

        padded: Batch = {
            "input_ids": input_ids[:, :-1],
            "attention_mask": input_mask,
            "labels": labels,
            "position_ids": (input_mask.long().cumsum(-1) - 1).clamp_min(0),
        }

        if not self.pack_sequences:
            return padded

        mask = padded["attention_mask"]

        lengths = mask.sum(-1)
        cu_seq_lens = torch.zeros(int((lengths > 0).sum()) + 1, dtype=torch.int32)
        cu_seq_lens[1:] = lengths[lengths > 0].cumsum(0)

        input_ids = padded["input_ids"][mask][None]

        return {
            "input_ids": input_ids,
            "attention_mask": torch.ones_like(input_ids, dtype=torch.bool),
            "labels": padded["labels"][mask][None],
            "position_ids": padded["position_ids"][mask][None],
            "cu_seq_lens": cu_seq_lens,
        }

    def _no_targets(self) -> Batch:
        """Run attention on a valid input, but contribute no targets or loss."""
        return {
            "input_ids": torch.full((1, 1), self.tokenizer.pad_token_id, dtype=torch.long),
            "attention_mask": torch.ones((1, 1), dtype=torch.bool),
            "labels": torch.full((1, 1), -100, dtype=torch.long),
            "position_ids": torch.zeros((1, 1), dtype=torch.long),
        }
