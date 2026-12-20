"""A task's dataset: a Hugging Face repo pinned to a commit."""

import functools
import re
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class Dataset:
    """
    A Hugging Face dataset pinned to a revision. Rows come from the Hugging Face Hub, or from a copy staged from the Flock hub under `$FLOCK_EVAL_HUB` when that is set (stage file 034); either way the rows and the task hashes are the same.

    Args:
        repo (`str`):
            The dataset repo, for example `allenai/ai2_arc`.
        revision (`str`):
            A commit hash, so the rows can't change under a task.
        subset (`str` or `None`):
            The configuration name, for example `ARC-Easy`.
        split (`str`):
            The split a task is scored on. Several splits joined by `+` (`validation+train`) are read one after another, as `datasets` reads them.
        row_index (`bool`, *optional*, defaults to `False`):
            Whether each row gets its position in its split as `"index"`, for datasets with no id column. A `to_doc` then reads the doc's id as `str(row["index"])`, as OLMES does for MMLU (`oe_eval/tasks/oe_eval_tasks/mmlu.py`). Written-out `Fewshot.rows` don't go through `load`, so they need an `"index"` of their own.
        private (`bool`, *optional*, defaults to `False`):
            Whether the repo is private. A run's per-doc predictions of a task on a private dataset are never uploaded to a public tracker project. Task hashes leave it out: it changes no request.
    """

    repo: str
    revision: str
    subset: str | None
    split: str
    row_index: bool = False
    private: bool = False

    def load(self, split: str | None = None) -> list[dict[str, Any]]:
        """
        Returns the rows of `split`, defaulting to the scored split, and of each split it joins with `+`, in order.

        Raises:
            `ValueError`: if `row_index` is set and the rows already have an `"index"` column.
            `FileNotFoundError`, `OSError`, `ValueError`, `KeyError`: if `$FLOCK_EVAL_HUB` is set and the pin isn't staged there, can't be read there, isn't a commit or doesn't hold the split (see `hub.staged_rows`).
        """
        # Imported here so reading a results file, which names its datasets, needs neither.
        from flock.eval import hub, store

        root, folder = hub.root(), store.root()
        rows = []
        for part in (split or self.split).split("+"):
            read = functools.partial(self._read, root, part)
            # Only rows that can't change are kept: those of a commit, read from Hugging Face
            # by these versions of the code that decodes them. A staged copy can be replaced
            # under the same path, and is read again every time.
            pinned = re.fullmatch(r"[0-9a-f]{40}", self.revision)
            if folder is not None and root is None and pinned:
                readers = [version(name) for name in ("datasets", "pyarrow")]
                pin = [self.repo, self.revision, self.subset, part, *readers]
                part_rows = store.rows(folder, pin, read)
            else:
                part_rows = read()
            # Every row has the same columns, so the first one shows them all.
            if self.row_index and part_rows and "index" in part_rows[0]:
                where = f"{self.repo} {self.subset or ''} {part}".replace("  ", " ")
                raise ValueError(f"{where}: the rows already have an index column")
            for row in part_rows:
                if self.row_index:
                    row["index"] = len(rows)
                rows.append(row)
        return rows

    def _read(self, root: Path | None, part: str) -> list[dict[str, Any]]:
        """The rows of one split, from the staged copy under `root` if given, else from the Hugging Face Hub. A job on a node with no network sets `root`, so a missing copy fails instead of falling back to the network."""
        # Imported here, as in `load`.
        import datasets

        from flock.eval import hub

        if root:
            return list(hub.staged_rows(root, self.repo, self.revision, self.subset, part))

        return list(
            datasets.load_dataset(self.repo, self.subset, revision=self.revision, split=part)
        )
