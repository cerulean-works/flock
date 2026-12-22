"""A task's dataset: a Hugging Face repo pinned to a commit, or a table in the package pinned by its sha256."""

import functools
import hashlib
import importlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from flock.eval import store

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

        # Imported here so reading a results file, which names its datasets, needs neither: the
        # Flock app's image holds only the files that reads results.
        from flock.eval import hub, store

        root, folder = hub.root(), store.root()
        rows = []
        for part in (split or self.split).split("+"):
            read = functools.partial(self._read, root, part)
            # Only rows that can't change are kept: those of a commit, decoded by the versions
            # of the code that reads them imported here (pandas parses CSV files). A staged copy
            # can be replaced under the same path, so it is read again every time.
            pinned = re.fullmatch(r"[0-9a-f]{40}", self.revision)
            if folder is not None and root is None and pinned:
                readers = [
                    importlib.import_module(name).__version__
                    for name in ("datasets", "pyarrow", "pandas")
                ]
                pin = [self.repo, self.revision, self.subset, part, *readers]
                part_rows = store.rows(folder, pin, read)
            else:
                part_rows = read().rows
            # Every row has the same columns, so the first one shows them all.
            if self.row_index and part_rows and "index" in part_rows[0]:
                where = f"{self.repo} {self.subset or ''} {part}".replace("  ", " ")
                raise ValueError(f"{where}: the rows already have an index column")
            for row in part_rows:
                if self.row_index:
                    row["index"] = len(rows)
                rows.append(row)
        return rows

    def _read(self, root: Path | None, part: str) -> store.Rows:
        """The rows of one split, from the staged copy under `root` if given, else from the Hugging Face Hub, and whether they may be stored: only if they are surely the pinned commit's and can't change. A job on a node with no network sets `root`, so a missing copy fails instead of falling back to the network."""
        # Imported here, as in `load`.
        import datasets

        from flock.eval import hub, store

        # A staged copy can be replaced under the same path, so it is read again every time.
        if root:
            staged = hub.staged_rows(root, self.repo, self.revision, self.subset, part)
            return store.Rows(list(staged), storable=False)

        rows = datasets.load_dataset(self.repo, self.subset, revision=self.revision, split=part)
        # Offline, or when the Hub can't be reached, `datasets` falls back to the newest cached
        # copy of the repo, whatever its commit, and with no subset whatever its configuration,
        # with only a warning. It caches under `<configuration>/<version>/<commit>/`, which
        # shows where the rows came from. With no subset, only the configuration `default` is
        # sure to be the one asked for.
        files = [Path(file["filename"]) for file in rows.cache_files]
        exact = bool(files) and all(
            path.parent.name == self.revision
            and path.parent.parent.parent.name == (self.subset or "default")
            for path in files
        )
        return store.Rows(list(rows), storable=exact)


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
