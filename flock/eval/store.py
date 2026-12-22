"""A local store of what a run reads and tokenizes, so the next run of the same suite and tokenizer skips both."""

import hashlib
import itertools
import json
import logging
import os
import pickle
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

logger = logging.getLogger(__name__)

ROOT = "FLOCK_EVAL_STORE"

# Part of every key: a change to how entries are written makes every old entry miss.
VERSION = 1


def root() -> Path | None:
    """
    The store's folder, `$FLOCK_EVAL_STORE` made absolute, or `None` if it is unset or empty: the store is used only when asked for. The folder and its two kinds of entry folder are made owner-only if they don't exist.

    Raises:
        `PermissionError`: if one of those folders belongs to another user or others can write to it: rows are stored as pickles, and a pickle someone else wrote could run their code.
        `NotADirectoryError`: if one of them, or a folder above them, is a file or a broken link. The Trainer skips a validation that raises `FileExistsError`, which `mkdir` would.
    """
    value = os.environ.get(ROOT)
    if not value:
        return None
    folder = Path(value).absolute()
    for path in (folder, folder / "rows", folder / "token_ids"):
        # `mkdir` raises `FileExistsError` for a file or a broken link, at the path or above it.
        try:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        except FileExistsError as error:
            raise NotADirectoryError(f"{path} isn't a folder; set {ROOT} to another") from error
        status = path.stat()
        if status.st_uid != os.getuid() or status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise PermissionError(
                f"{path} must be yours and writable only by you; delete it or set {ROOT} to "
                "another folder"
            )
    return folder


class Rows(NamedTuple):
    """A dataset split's rows as read, and whether they may be stored: not if they could be another commit's or could be replaced."""

    rows: list[dict[str, Any]]
    storable: bool


def rows(folder: Path, pin: list[Any], read: Callable[[], Rows]) -> list[dict[str, Any]]:
    """
    The rows a pinned dataset split holds: stored ones if this pin was read before, otherwise `read()`'s, which are then stored if `read` says they may be.

    Args:
        folder (`Path`):
            The store, from [`root`].
        pin (`list`):
            What names the rows exactly: the repo, a commit hash, the subset, the split and the versions of the code that reads them. A pin whose rows can change, such as a branch name, must not be stored.
        read (`Callable`):
            Reads the rows.
    """
    key = hashlib.sha256(json.dumps([VERSION, "rows", pin]).encode()).hexdigest()
    path = folder / "rows" / f"{key}.pickle"

    if path.is_file():
        return _read(path, pickle.load)
    loaded = read()
    if loaded.storable:
        _write(path, lambda file: pickle.dump(loaded.rows, file, protocol=5))
    return loaded.rows


def token_ids(
    folder: Path,
    tokenizer: str,
    texts: list[str],
    tokenize: Callable[[list[str]], list[list[int]]],
) -> list[list[int]]:
    """
    Each text's token ids: stored ones if this tokenizer tokenized exactly these texts before, otherwise `tokenize(texts)`'s, which are then stored.

    Args:
        folder (`Path`):
            The store, from [`root`].
        tokenizer (`str`):
            Everything the ids depend on besides the texts: the tokenizer's whole definition, its class and the versions of the code that runs it.
        texts (`list[str]`):
            The texts, in order.
        tokenize (`Callable`):
            Tokenizes them.
    """
    key = hashlib.sha256(json.dumps([VERSION, "token_ids", tokenizer, texts]).encode()).hexdigest()
    path = folder / "token_ids" / f"{key}.npz"

    if path.is_file():

        def load(file: Any) -> tuple[list[int], list[int]]:
            # Arrays only: nothing in the file can run code.
            with np.load(file, allow_pickle=False) as stored:
                return stored["ids"].tolist(), stored["starts"].tolist()

        flat, starts = _read(path, load)
        return [flat[start:end] for start, end in itertools.pairwise(starts)]
    ids = tokenize(texts)
    starts = np.cumsum([0, *map(len, ids)])
    flat = np.fromiter((i for text_ids in ids for i in text_ids), np.int32, starts[-1])
    _write(path, lambda file: np.savez(file, ids=flat, starts=starts))
    return ids


def _read[T](path: Path, load: Callable[[Any], T]) -> T:
    """
    Reads an entry with `load`.

    Raises:
        `PermissionError`: if the entry is someone else's or others can write to it. A file left from before its folder was made owner-only, or rewritten while it was shared, may be: a pickle they wrote could run their code, and ids they wrote would be scored as the task's.
    """
    with path.open("rb") as file:
        status = os.fstat(file.fileno())
        if status.st_uid != os.getuid() or status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise PermissionError(f"{path} must be yours and writable only by you; delete it")
        return load(file)


def _write(path: Path, write: Callable[[Any], None]) -> None:
    """Writes an entry owner-only, first to a temporary file beside `path` and then renamed onto it, so a reader sees the whole entry or none: never one half written by a crash or by another run writing the same key. A full disk only warns: the run has what it would have stored."""
    temporary = None
    try:
        # `mkstemp` makes the file mode 600.
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(descriptor, "wb") as file:
            write(file)
            # On disk before the rename, so a node that dies can't leave a named, empty entry.
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException as error:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
        if not isinstance(error, OSError):
            raise
        logger.warning("Couldn't store %s, so the next run computes it again: %s", path, error)
