"""Uploads and downloads that stop anywhere still end with the bytes that were given, checked on an
S3 and a registry kept in memory, which can fail before or after any request."""

import hashlib
import io
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

import pytest
import torch
from hypothesis import example, given, settings
from hypothesis import strategies as st

from flock.hub.models import cache, upload
from flock.hub.models._common import ModelError, ModelFile, ModelVersion, Ref
from flock.hub.models.files import read_training_state, write_training_state

PART = 4
REF = Ref("acme", "m")
FOLDER = "u/1/"


class Crash(BaseException):
    """The process stopping, which nothing in the client handles."""


class NotFound(Exception):
    response = {"Error": {"Code": "404"}}  # noqa: RUF012 - as botocore's errors carry it


class Store:
    """The bucket and the registry. `crashes` are the requests to stop at, by number, each before
    or after it takes effect."""

    def __init__(self, crashes: dict[int, bool] | None = None) -> None:
        self.crashes = crashes or {}
        self.count = 0
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.parts: dict[str, dict[int, bytes]] = {}
        self.declared: list[dict[str, Any]] = []
        self.version: dict[str, Any] | None = None
        self.on_request: Callable[[str], None] = lambda operation: None

    def _request(self, operation: str, effect: Callable[[], Any]) -> Any:
        self.count += 1
        self.on_request(operation)
        after = self.crashes.get(self.count)
        if after is False:
            raise Crash
        answer = effect()
        if after:
            raise Crash
        return answer

    # The S3 client.

    def head_object(self, Bucket: str, Key: str) -> Any:
        def head() -> Any:
            if Key not in self.objects:
                raise NotFound
            data, metadata = self.objects[Key]
            return {"ContentLength": len(data), "Metadata": metadata}

        return self._request("head", head)

    def put_object(self, Key: str, Body: bytes, Metadata: dict[str, str], **_: Any) -> None:
        self._request("put", lambda: self.objects.update({Key: (Body, Metadata)}))

    def create_multipart_upload(self, Key: str, Metadata: dict[str, str], **_: Any) -> Any:
        def create() -> Any:
            upload_id = f"{len(self.parts)} {Metadata['sha256']}"
            self.parts[upload_id] = {}
            return {"UploadId": upload_id}

        return self._request("create", create)

    def upload_part(self, UploadId: str, PartNumber: int, Body: bytes, **_: Any) -> Any:
        def send() -> Any:
            self.parts[UploadId][PartNumber] = Body
            return {"ETag": f'"{hashlib.md5(Body).hexdigest()}"'}

        return self._request("part", send)

    def get_paginator(self, _operation: str) -> Any:
        return self

    def paginate(self, UploadId: str, **_: Any) -> Any:
        def pages() -> Any:
            if UploadId not in self.parts:
                raise NotFound
            for number, data in self.parts[UploadId].items():
                etag = f'"{hashlib.md5(data).hexdigest()}"'
                yield {"Parts": [{"PartNumber": number, "ETag": etag}]}

        return self._request("list", pages)

    def complete_multipart_upload(self, Key: str, UploadId: str, **_: Any) -> None:
        def complete() -> None:
            parts = self.parts.pop(UploadId)
            data = b"".join(parts[number] for number in sorted(parts))
            self.objects[Key] = data, {"sha256": UploadId.split()[1]}

        self._request("complete", complete)

    def get_object(self, Key: str, Range: str, **_: Any) -> Any:
        start, end = map(int, Range.removeprefix("bytes=").split("-"))
        data = self.objects[Key][0][start : end + 1]
        return {"Body": self._request("get", lambda: io.BytesIO(data))}

    # The registry, which checks a commit as Flock does: against what the objects say.

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def model_call(
        self, method: str, _ref: Ref, operation: str, body: Any = None, ok: Any = 200
    ) -> Any:
        def answer() -> Any:
            if operation.endswith("/commit"):
                if self.version is None:
                    hashes = {f["path"]: f["sha256"] for f in body["files"]}
                    files = [{**f, "sha256": hashes[f["path"]]} for f in self.declared]
                    for file in files:
                        data, metadata = self.objects[FOLDER + file["path"]]
                        assert len(data) == file["size"] and metadata["sha256"] == file["sha256"]
                    found = {"model": "acme/m", "number": 1, "digest": "d", "prefix": FOLDER}
                    self.version = {**found, "files": files}
                return self.version
            if method == "DELETE":
                self.declared = []
                return None
            if method == "GET":
                return {"state": "committed" if self.version else "open"}
            self.declared = body["files"]
            return {"ulid": "1", "part_size": PART, "prefix": FOLDER}

        return self._request("registry", answer)


def patched(patch: pytest.MonkeyPatch, store: Store, home: Path) -> None:
    patch.setenv("FLOCK_CACHE", str(home))
    patch.setenv("FLOCK_MODELS_CONCURRENCY", "1")
    patch.setattr(upload, "Registry", lambda: store)
    patch.setattr(upload, "s3_client", lambda *_, **__: store)
    patch.setattr(cache, "s3_client", lambda *_, **__: store)
    patch.setattr(cache, "RANGE_SIZE", PART)


def until_done(run: Callable[[], Any]) -> Any:
    """`run`, started again after each crash, as a person or a job runner would."""
    while True:
        try:
            return run()
        except Crash:
            continue


sources = st.dictionaries(
    st.sampled_from(["a", "a.partial", "b/a", "b/a.partial", "c"]),
    st.binary(max_size=3 * PART + 1),
    min_size=1,
)
crashes = st.dictionaries(st.integers(1, 25), st.booleans(), max_size=6)


@settings(max_examples=300)
@given(sources, crashes, crashes)
@example({"a": b"12345678", "a.partial": b"abc"}, {}, {1: True})  # one wrote over the other's part
def test_a_transfer_stopped_anywhere_ends_with_the_same_bytes(
    tmp_path_factory: pytest.TempPathFactory,
    files: dict[str, bytes],
    sending: dict[int, bool],
    receiving: dict[int, bool],
) -> None:
    root = tmp_path_factory.mktemp("transfer")
    for path, data in files.items():
        (root / "source" / path).parent.mkdir(parents=True, exist_ok=True)
        (root / "source" / path).write_bytes(data)
    store = Store(sending)
    options = {"metadata": {}, "tags": [], "primary": False}
    with pytest.MonkeyPatch.context() as patch:
        patched(patch, store, root / "cache")
        version = until_done(lambda: upload.push(root / "source", REF, options))
        assert {key.removeprefix(FOLDER): data for key, (data, _) in store.objects.items()} == files
        assert upload.journals() == []

        store.crashes, store.count = receiving, 0
        folder = until_done(lambda: cache.fetch(version, version.files))
        assert {path: (folder / path).read_bytes() for path in files} == files


def test_a_download_another_writer_added_to_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "a").write_bytes(b"12345678")
    store = Store({})
    patched(monkeypatch, store, tmp_path / "cache")
    options = {"metadata": {}, "tags": [], "primary": False}
    version = upload.push(tmp_path / "source", REF, options)
    partial = cache.version_folder(version) / cache.PARTIAL / "a"
    get = store.get_object

    def shared(**request: Any) -> Any:
        with partial.open("ab") as file:
            file.write(b"x")
        return get(**request)

    monkeypatch.setattr(store, "get_object", shared)
    with pytest.raises(cache.ModelError, match="sha256"):
        cache.fetch(version, version.files or ())
    assert not partial.exists() and not (cache.version_folder(version) / "a").exists()


@given(st.binary(min_size=1, max_size=3 * PART), st.integers(1, 8))
def test_a_file_changed_during_an_upload_makes_no_version(
    tmp_path_factory: pytest.TempPathFactory, data: bytes, when: int
) -> None:
    """The registry can't tell: it compares the hash the client declared with itself."""
    source = tmp_path_factory.mktemp("source")
    (source / "a").write_bytes(data)
    store = Store()

    def change(operation: str) -> None:
        if store.count == when and operation != "registry":
            (source / "a").write_bytes(bytes(255 - byte for byte in data))
            os.utime(source / "a", (1, 1))

    store.on_request = change
    options = {"metadata": {}, "tags": [], "primary": False}
    with pytest.MonkeyPatch.context() as patch:
        patched(patch, store, tmp_path_factory.mktemp("cache"))
        try:
            version = upload.push(source, REF, options)
        except ModelError:
            assert store.version is None and store.declared == [] and upload.journals() == []
            return
    assert isinstance(version, ModelVersion) and version.files is not None
    assert version.files == (ModelFile("a", len(data), hashlib.sha256(data).hexdigest()),)
    assert store.objects[FOLDER + "a"][0] == data


@given(st.binary(min_size=1, max_size=2 * PART), st.booleans())
def test_a_staged_checkpoint_is_never_lost_to_a_failed_check(
    tmp_path_factory: pytest.TempPathFactory, data: bytes, rewritten: bool
) -> None:
    """It may be the only copy: a new time alone still commits, and new bytes are kept."""
    root = tmp_path_factory.mktemp("cache")
    staging = root / "uploads" / ".staging-1"
    staging.mkdir(parents=True)
    (staging / "a").write_bytes(data)
    now = bytes(255 - byte for byte in data) if rewritten else data
    store = Store()

    def touch(operation: str) -> None:
        if operation != "registry":
            (upload.journals()[0].source / "a").write_bytes(now)
            os.utime(upload.journals()[0].source / "a", (1, 1))

    store.on_request = touch
    options = {"metadata": {}, "tags": [], "primary": False}
    with pytest.MonkeyPatch.context() as patch:
        patched(patch, store, root)
        try:
            upload.push(staging, REF, options, staged=True)
        except ModelError:
            assert rewritten and store.version is None
            assert (upload.journals()[0].source / "a").read_bytes() == now
            return
    assert store.version is not None and store.objects[FOLDER + "a"][0] == data


# ---------------------------------------------------------------------- training state

shared = [torch.arange(4.0), torch.zeros(0), torch.ones(2, 2)]
tensors = st.sampled_from([*shared, shared[0][1:3], shared[2].T])
values = st.recursive(
    tensors | st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.lists(inner, max_size=3).map(tuple)
        | st.dictionaries(st.text(max_size=3) | st.integers(), inner, max_size=3)
    ),
    max_leaves=8,
)


def same(a: Any, b: Any) -> bool:
    if isinstance(a, torch.Tensor):
        return isinstance(b, torch.Tensor) and a.dtype == b.dtype and torch.equal(a, b)
    if isinstance(a, dict):
        return isinstance(b, dict) and list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return type(a) is type(b) and len(a) == len(b) and all(map(same, a, b))
    return type(a) is type(b) and a == b


@given(values)
@example({"weight": shared[0], "tied": shared[0]})  # `tied` was dropped without a word
@example({"ema": {"weight": shared[0]}, "step": 1, "tied": [shared[0]]})  # KeyError on loading
def test_training_state_reads_back_as_saved(
    tmp_path_factory: pytest.TempPathFactory, state: Any
) -> None:
    folder = tmp_path_factory.mktemp("state")
    (path,) = write_training_state({"optimizer": state}, folder)
    found = read_training_state(folder / path)
    if isinstance(state, dict) and all(isinstance(v, torch.Tensor) for v in state.values()):
        assert set(found) == set(state) and all(same(state[k], found[k]) for k in state)
    else:
        assert same(state, found)
