"""Download and load versions from the local cache.

Processes share a lock per digest. Ranged GETs append to partial files, which are
hashed as they grow and checked against the registry's SHA-256 before they are installed
in the cache.
"""

import fcntl
import fnmatch
import hashlib
import json
import os
import shutil
import threading
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flock.hub.models._common import (
    BUCKET,
    TRAINING_STATE,
    ModelError,
    ModelFile,
    ModelVersion,
    Progress,
    Ref,
    Registry,
    TransferPool,
    cache_root,
    concurrency,
    parse_ref,
    s3_client,
)
from flock.hub.s3.client import read

if TYPE_CHECKING:
    import torch

    from flock.training.core.models.base import BaseModel

RANGE_SIZE = 16 * 2**20
"""The size of each ranged GET. Larger ones leave the last few of a file to fewer connections."""

PARTIAL = ".partial"
LOCK = ".lock"
COMPLETE = ".complete"  # the paths whose sha256 has been checked, as a JSON list

type Patterns = str | Sequence[str] | None
# Aliases are evaluated lazily, so the signature can name classes this module doesn't import.
type Device = str | torch.device | None
type DType = torch.dtype | None
type LoadedModel = BaseModel


def version_folder(version: ModelVersion) -> Path:
    """Where a version's files are cached: `models/{org}/{digest}/`, since the digest names
    the bytes whatever the model's scope or path (D164)."""
    return cache_root() / "models" / version.org / version.digest


def old_version_folder(version: ModelVersion) -> Path:
    """Where clients before 022 cached a global version: `models/{org}/{name}/{digest}/`."""
    return cache_root() / "models" / version.org / version.name / version.digest


def _patterns(patterns: Patterns) -> list[str]:
    return [patterns] if isinstance(patterns, str) else list(patterns or ())


def select(
    files: Sequence[ModelFile], allow: Patterns, ignore: Patterns, include_training_state: bool
) -> list[ModelFile]:
    """The files to download: those matching an `allow` pattern (all, without any) and no
    `ignore` pattern, and `training_state/` only when asked for."""
    allowed, ignored = _patterns(allow), _patterns(ignore)

    def matches(path: str, patterns: list[str]) -> bool:
        return any(fnmatch.fnmatchcase(path, p) for p in patterns)

    return [
        f
        for f in files
        if (include_training_state or not f.path.startswith(TRAINING_STATE))
        and (not allowed or matches(f.path, allowed))
        and not matches(f.path, ignored)
    ]


@contextmanager
def _locked(folder: Path) -> Generator[None]:
    """Holds the version folder's lock, shared by every process on the machine."""
    with (folder / LOCK).open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def _verified_paths(folder: Path) -> set[str]:
    try:
        found = json.loads((folder / COMPLETE).read_text())
    except OSError, ValueError:
        return set()
    return {p for p in found if isinstance(p, str) and (folder / p).is_file()}


@dataclass
class _DownloadFile:
    file: ModelFile
    target: Path
    partial: Path
    next_offset: int
    digest: Any
    """The sha256 of the bytes already in `partial`."""
    ready_to_append: threading.Condition = field(default_factory=threading.Condition)


class _DownloadTransfer:
    def __init__(self, version: ModelVersion, folder: Path, progress: Progress | None) -> None:
        self.version = version
        self.folder = folder
        self.progress = progress
        self.s3 = s3_client(version.org, read_only=True)
        self.pool = TransferPool(concurrency())

    def run(self, files: Sequence[ModelFile]) -> None:
        for file in files:
            self.pool.submit(self._download_file, file)
        self.pool.wait()

    def _download_file(self, file: ModelFile) -> None:
        target = self.folder / file.path
        # In a folder of their own, so a version may hold both `a` and `a.partial`.
        partial = self.folder / PARTIAL / file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        partial.parent.mkdir(parents=True, exist_ok=True)
        # Where an older client left it, unless that's a file of this version.
        old = target.with_name(target.name + PARTIAL)
        paths = {self.folder / known.path for known in self.version.files or ()}
        if old.is_file() and old not in paths and not partial.exists():
            os.replace(old, partial)
        offset = partial.stat().st_size if partial.exists() else 0
        if offset > file.size:
            partial.unlink()
            offset = 0
        partial.touch()
        with partial.open("rb") as kept:
            digest = hashlib.file_digest(kept, "sha256")
        download = _DownloadFile(file, target, partial, offset, digest)
        if offset == file.size:
            self._verify_and_install(download)
            return
        for start in range(offset, file.size, RANGE_SIZE):
            end = min(start + RANGE_SIZE, file.size)
            self.pool.submit(self._download_range, download, start, end)

    def _download_range(self, download: _DownloadFile, start: int, end: int) -> None:
        file = download.file
        data = read(self.s3, BUCKET, self.version.prefix + file.path, (start, end))
        if len(data) != end - start:
            raise ModelError(f"{file.path} came back with {len(data)} bytes, not {end - start}")
        # Fetch in parallel, then append in offset order so a partial file has no holes.
        # Earlier ranges were queued first, so they can finish while this worker waits.
        with download.ready_to_append:
            while download.next_offset != start:
                if self.pool.error is not None:
                    return
                download.ready_to_append.wait(1)
            with download.partial.open("ab") as out:
                out.write(data)
            download.digest.update(data)
            download.next_offset = end
            download.ready_to_append.notify_all()
        if self.progress is not None:
            self.progress(len(data))
        if end == file.size:
            self._verify_and_install(download)

    def _verify_and_install(self, download: _DownloadFile) -> None:
        # The digest is of the bytes received; the size tells if another writer added to the file.
        size = download.partial.stat().st_size
        if size != download.file.size or download.digest.hexdigest() != download.file.sha256:
            download.partial.unlink(missing_ok=True)
            raise ModelError(
                f"{download.file.path} of {self.version} didn't match its sha256, so it was deleted. "
                "Download it again."
            )
        os.replace(download.partial, download.target)


def fetch(
    version: ModelVersion, files: Sequence[ModelFile], progress: Progress | None = None
) -> Path:
    """Downloads `files` of `version` into the cache, unless they're there already, and
    returns the version's folder."""
    folder = version_folder(version)
    wanted = {f.path for f in files}
    if wanted <= _verified_paths(folder):
        return folder
    # A copy an older client downloaded is still used, when it has every file wanted.
    if version.project is None and wanted <= _verified_paths(old := old_version_folder(version)):
        return old
    folder.mkdir(parents=True, exist_ok=True)
    with _locked(folder):
        verified = _verified_paths(folder)
        missing = [file for file in files if file.path not in verified]
        if missing:
            _DownloadTransfer(version, folder, progress).run(missing)
        marker = folder / (COMPLETE + PARTIAL)
        marker.write_text(json.dumps(sorted(verified | wanted)))
        os.replace(marker, folder / COMPLETE)
    return folder


def resolve(ref: str | Ref, *, project: str | None = None, org: str | None = None) -> ModelVersion:
    """The version `ref` names, with its files."""
    parsed = parse_ref(ref, project=project, org=org)
    registry = Registry()
    return registry.resolve(parsed)


def download(
    ref: str,
    *,
    allow: str | Sequence[str] | None = None,
    ignore: str | Sequence[str] | None = None,
    include_training_state: bool = False,
    project: str | None = None,
    org: str | None = None,
) -> Path:
    """
    Downloads a version's files into the cache and returns its folder,
    `~/.cache/flock/models/{org}/{digest}/` (`FLOCK_CACHE` replaces `~/.cache/flock`). A
    complete copy that an older client cached at `~/.cache/flock/models/{org}/{name}/{digest}/`
    is returned instead of downloading again.

    Files already in the cache aren't downloaded again, and a download that stopped partway
    continues from where it stopped. Every file is checked against its sha256 before it's put
    in place. Processes downloading the same version at once (one per rank) share one
    download. A read-only key is enough.

    Args:
        ref (`str`):
            The version: `org/path@12`, `org/path@checkpoint-12000`, `org/path@primary`, or
            `org/path` for the primary. A project's model is `project:path@12`, or a path with
            `project`.
        allow (`str` or `Sequence[str]`, *optional*):
            Glob patterns of the files to download. Defaults to every file.
        ignore (`str` or `Sequence[str]`, *optional*):
            Glob patterns of files to skip.
        include_training_state (`bool`, *optional*, defaults to `False`):
            Also download `training_state/`, which is skipped otherwise.
        project (`str`, *optional*):
            The project the model belongs to, by name or as `org/project`. `ref` is then a path
            inside it.
        org (`str`, *optional*):
            The project's org. Defaults to your default org.

    Returns:
        `Path`: the version's folder in the cache.

    Raises:
        [`~hub.models.ModelError`]: when the version doesn't exist, or a file didn't match its sha256.
    """
    version = resolve(ref, project=project, org=org)
    assert version.files is not None
    return fetch(version, select(version.files, allow, ignore, include_training_state))


def copy(folder: Path, files: Sequence[ModelFile], to: Path) -> None:
    """Copies `files` from the cache's `folder` into `to`."""
    for file in files:
        target = to / file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / file.path, target)


def load_from_hub(
    ref: str,
    *,
    device: Device = None,
    dtype: DType = None,
    project: str | None = None,
    org: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> LoadedModel:
    """
    Downloads a version and builds the model with its weights.

    The model and config classes are read from `flock.json` and must be in the installed
    `flock.training` package. The model is built on the
    meta device, so no random initialization runs, and gets its weights with
    `load_state_dict(assign=True, strict=True)`. `training_state/` isn't downloaded.

    Args:
        ref (`str`):
            The version: `org/path@12`, `org/path@checkpoint-12000`, `org/path@primary`, or
            `org/path` for the primary. A project's model is `project:path@12`, or a path with
            `project`.
        device (`str` or `torch.device`, *optional*):
            Where the weights go. Defaults to CUDA when it's available, else the CPU.
        dtype (`torch.dtype`, *optional*):
            The floating-point weights' dtype. Defaults to the dtype they were saved in.
        project (`str`, *optional*):
            The project the model belongs to, by name or as `org/project`. `ref` is then a path
            inside it.
        org (`str`, *optional*):
            The project's org. Defaults to your default org.
        overrides (`dict[str, Any]`, *optional*):
            Config values that replace the saved ones before the model is built, such as
            `{"attn_implementation": "sdpa"}` to run a checkpoint trained with flash attention
            through PyTorch's kernels.

    Returns:
        `BaseModel`: the model, such as an `Olmo2`.

    Raises:
        [`~hub.models.ModelError`]: when the version doesn't exist, a file didn't match its sha256, or
            `flock.json` names a class outside `flock.training`.

    Example:

    ```python
    from flock.hub import models

    model = models.load_from_hub("acme/olmo2-1b", device="cuda")  # the primary version
    model = models.load_from_hub("acme/eval/olmo2-1b@checkpoint-12000")
    model = models.load_from_hub("sweeps/lr-3e-4@checkpoint-12000", project="pretrain")
    model = models.load_from_hub("pretrain:sweeps/lr-3e-4@checkpoint-12000")  # the same
    ```
    """
    from flock.hub.models.files import build

    version = resolve(ref, project=project, org=org)
    assert version.files is not None
    files = fetch(version, select(version.files, None, None, False))
    return build(files, device, dtype, overrides)


def load_training_state(
    ref: str, *, device: str | None = None, project: str | None = None, org: str | None = None
) -> dict[str, Any]:
    """
    Downloads a version's `training_state/` and returns it as [`~hub.models.save_to_hub`] was given it:
    names mapped to their state dicts, such as `{"optimizer": ...}`.

    Args:
        ref (`str`):
            The version, as for [`~hub.models.download`].
        device (`str`, *optional*, defaults to `"cpu"`):
            Where the tensors go.
        project (`str`, *optional*):
            The project the model belongs to, as for [`~hub.models.download`].
        org (`str`, *optional*):
            The project's org. Defaults to your default org.

    Example:

    ```python
    state = models.load_training_state("acme/olmo2-1b@checkpoint-12000")
    optimizer.load_state_dict(state["optimizer"])
    ```
    """
    from flock.hub.models.files import read_training_state

    version = resolve(ref, project=project, org=org)
    assert version.files is not None
    files = [
        f
        for f in version.files
        if f.path.startswith(TRAINING_STATE) and f.path.endswith(".safetensors")
    ]
    folder = fetch(version, files)
    return {
        f.path.removeprefix(TRAINING_STATE).removesuffix(".safetensors"): read_training_state(
            folder / f.path, device
        )
        for f in files
    }
