"""A local store of what a run reads and tokenizes, so the next run of the same suite and tokenizer skips both."""

import hashlib
import itertools
import json
import os
import pickle
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

ROOT = "FLOCK_EVAL_STORE"

# Part of every key: a change to how entries are written makes every old entry miss.
VERSION = 1


def root() -> Path | None:
    """
    The store's folder: `$FLOCK_EVAL_STORE` made absolute, `~/.cache/flock/eval-store` if it is unset or empty, or `None` if it is `off`. The folder is made owner-only if it doesn't exist.

    Raises:
        `PermissionError`: if the folder belongs to another user or others can write to it: rows are stored as pickles, and a pickle someone else wrote could run their code.
    """
    value = os.environ.get(ROOT)
    if value == "off":
        return None
    folder = Path(value).absolute() if value else Path.home() / ".cache" / "flock" / "eval-store"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    status = folder.stat()
    if status.st_uid != os.getuid() or status.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise PermissionError(
            f"{folder} must be yours and writable only by you; set {ROOT} to another folder, "
            f"or to off"
        )
    return folder


def rows(
    folder: Path, pin: list[Any], read: Callable[[], list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """
    The rows a pinned dataset split holds: stored ones if this pin was read before, otherwise `read()`'s, which are then stored.

    Args:
        folder (`Path`):
            The store, from [`root`].
        pin (`list`):
            What names the rows exactly: the repo, a commit hash, the subset, the split and where they are read from. A pin whose rows can change, such as a branch name, must not be stored.
        read (`Callable`):
            Reads the rows.
    """
    key = hashlib.sha256(json.dumps([VERSION, "rows", pin]).encode()).hexdigest()
    path = folder / "rows" / f"{key}.pickle"

    if path.is_file():
        with path.open("rb") as file:
            return pickle.load(file)
    loaded = read()
    _write(path, lambda file: pickle.dump(loaded, file, protocol=5))
    return loaded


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
        # Arrays only: nothing in the file can run code.
        with np.load(path, allow_pickle=False) as stored:
            flat, starts = stored["ids"].tolist(), stored["starts"].tolist()
        return [flat[start:end] for start, end in itertools.pairwise(starts)]
    ids = tokenize(texts)
    starts = np.cumsum([0, *map(len, ids)])
    flat = np.fromiter((i for text_ids in ids for i in text_ids), np.int32, starts[-1])
    _write(path, lambda file: np.savez(file, ids=flat, starts=starts))
    return ids


def _write(path: Path, write: Callable[[Any], None]) -> None:
    """Writes an entry owner-only, first to a temporary file beside `path` and then renamed onto it, so a reader sees the whole entry or none: never one half written by a crash or by another run writing the same key."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    # `mkstemp` makes the file mode 600.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as file:
            write(file)
            # On disk before the rename, so a node that dies can't leave a named, empty entry.
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
