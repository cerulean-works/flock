"""A task's dataset: a Hugging Face repo pinned to a commit, or a table in the package pinned by its sha256."""

import functools
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The repo a table written by hand for one of our tasks is named by. Such a table ships in the
# package under `flock/eval/tasks/lists/`, with its file name as the split and its sha256 as the
# revision, so a task pins it as it pins a Hugging Face dataset's commit.
PACKAGE = "cerulean-works/flock"


@dataclass(frozen=True, slots=True)
class Dataset:
    """
    A Hugging Face dataset pinned to a revision. Rows come from the Hugging Face Hub, or from a copy staged from the Flock hub under `$FLOCK_EVAL_HUB` when that is set (stage file 034); either way the rows and the task hashes are the same.

    A dataset whose `repo` is `PACKAGE` is a tab-separated table in `flock/eval/tasks/lists/` instead, its file name the `split` and its sha256 the `revision`. Its rows are dicts of strings, an empty string where a row leaves a field out, and it is never staged.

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
            `ValueError`: if `row_index` is set and the rows already have an `"index"` column, or a package table sets `row_index` or isn't the file its `revision` names.
            `FileNotFoundError`, `OSError`, `ValueError`, `KeyError`: if `$FLOCK_EVAL_HUB` is set and the pin isn't staged there, can't be read there, isn't a commit or doesn't hold the split (see `hub.staged_rows`).
        """
        if self.repo == PACKAGE:
            # A table written by hand gives each row its own id.
            if self.row_index:
                raise ValueError(f"package table {self.split}: no row_index")
            return _package_table(split or self.split, self.revision)

        # A job on a node with no network reads a staged copy; the variable makes that a
        # requirement, so a missing copy fails instead of falling back to the network.
        # Imported here so reading a results file, which names its datasets, needs neither.
        import datasets

        from flock.eval import hub

        root = hub.root()
        rows = []
        for part in (split or self.split).split("+"):
            if root:
                part_rows = hub.staged_rows(root, self.repo, self.revision, self.subset, part)
            else:
                part_rows = datasets.load_dataset(
                    self.repo, self.subset, revision=self.revision, split=part
                )
            if self.row_index and "index" in part_rows.column_names:
                where = f"{self.repo} {self.subset or ''} {part}".replace("  ", " ")
                raise ValueError(f"{where}: the rows already have an index column")
            for row in part_rows:
                if self.row_index:
                    row["index"] = len(rows)
                rows.append(row)
        return rows


def _package_table(name: str, revision: str) -> list[dict[str, str]]:
    """
    The rows of the table `name` in `flock/eval/tasks/lists/`, one dict a line after the header, each field by its header name and an empty string where a line ends early.

    Raises:
        `ValueError`: if `name` isn't a file name, or the file's sha256 isn't `revision`, as a dataset whose commit changed would fail to load.
    """
    if Path(name).name != name:
        raise ValueError(f"{name}: a package table is named by its file name alone")
    header, *lines = _package_text(name, revision).rstrip("\n").split("\n")
    names = header.split("\t")
    rows = []
    for line in lines:
        values = line.split("\t")
        rows.append(dict(zip(names, values + [""] * (len(names) - len(values)), strict=True)))
    return rows


@functools.cache
def _package_text(name: str, revision: str) -> str:
    """A package table's text, read once a process: a task's docs each read their whole table."""
    data = (Path(__file__).parent / "tasks" / "lists" / name).read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != revision:
        raise ValueError(f"package table {name} has sha256 {found}, not the pinned {revision}")
    return data.decode()
