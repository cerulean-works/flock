"""The Datasets tab (013): the managed flock-datasets bucket (D85), finding datasets (D87), the
dataset page's reads (D88-D92), the trash (D93), renames (D95) and tags (D96). Datasets are
written by Lance through the S3 proxy, as users write them."""

import asyncio
import base64
import hashlib
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode

import asyncpg
import boto3
import pytest
from botocore.exceptions import ClientError

from app.api.src.core.datasets import Datasets
from app.api.src.core.errors import BadGateway
from tests.app.conftest import Client, Flocks, FlockServer, S3Flock
from tests.conftest import S3Server

lance = pytest.importorskip("lance")
pa = pytest.importorskip("pyarrow")

BUCKETS = "/api/v1/orgs/flock/buckets"
DATASETS = "/api/v1/orgs/flock/datasets"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 40


# ---------------------------------------------------------------------- helpers


def sql(flock: FlockServer, query: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(flock.database_url)
        try:
            return await conn.fetch(query, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def options(flock: S3Flock, client: Client | None = None, org: str = "flock") -> dict[str, str]:
    """Lance's storage options for writing through the proxy with a user's ephemeral key."""
    creds = flock.credentials(client, org=org)
    return {
        "aws_endpoint": flock.proxy.url,
        "aws_access_key_id": creds["access_key_id"],
        "aws_secret_access_key": creds["secret_access_key"],
        "aws_region": "us-east-1",
        "allow_http": "true",
    }


def table(start: int, count: int) -> Any:
    ids = list(range(start, start + count))
    return pa.table({"id": pa.array(ids, pa.int64()), "text": [f"row {i}" for i in ids]})


class Writer:
    """Writes Lance datasets into the flock's flock-datasets, through the proxy."""

    def __init__(self, flock: S3Flock, org: str = "flock") -> None:
        self.flock = flock
        self.options = options(flock, org=org)

    def uri(self, path: str) -> str:
        return f"s3://flock-datasets/{path}"

    def write(self, path: str, data: Any, mode: str = "create", **kwargs: Any) -> Any:
        return lance.write_dataset(
            data, self.uri(path), mode=mode, storage_options=self.options, **kwargs
        )

    def open(self, path: str, version: int | str | None = None) -> Any:
        return lance.dataset(self.uri(path), version=version, storage_options=self.options)


def upstream_name(flock: S3Flock, org: str = "flock") -> str:
    return f"{flock.bucket_prefix}{flock.call(flock.store.org(org)).pk:05d}-flock-datasets"


def keys(flock: S3Flock, bucket: str, prefix: str = "") -> list[str]:
    pages = (
        flock.s3.client().get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    )
    return sorted(o["Key"] for page in pages for o in page.get("Contents", []))


def put(flock: S3Flock, key: str, body: bytes, org: str = "flock") -> None:
    flock.s3.client().put_object(Bucket=upstream_name(flock, org), Key=key, Body=body)


def datasets(flock: S3Flock) -> Datasets:
    return flock.store.datasets


def tune(monkeypatch: pytest.MonkeyPatch, flock: S3Flock, **values: Any) -> None:
    """Lower one of ``Datasets``' limits for a test (on the running flock)."""
    for name, value in values.items():
        monkeypatch.setattr(datasets(flock), name, value)


def get(client: Client, url: str, **params: Any) -> Any:
    """A GET with query ``params`` (which may be named ``path``, unlike ``Client.get``'s)."""
    return client.request("GET", url, params=params or None)


def delete(client: Client, url: str, **params: Any) -> Any:
    return client.request("DELETE", url, params=params or None)


def query(url: str, **params: Any) -> str:
    return f"{url}?{urlencode(params, doseq=True)}"


def wrap(
    monkeypatch: pytest.MonkeyPatch, flock: S3Flock, method: str, before: Callable[..., Any]
) -> list[tuple]:
    """Spy on one of the upstream client's methods: ``before`` sees each call's arguments."""
    upstream = flock.store.s3.upstream
    assert upstream is not None
    original = getattr(upstream, method)
    calls: list[tuple] = []

    async def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        result = before(*args)
        if asyncio.iscoroutine(result):
            await result
        return await original(*args, **kwargs)

    monkeypatch.setattr(upstream, method, spy)
    return calls


@pytest.fixture
def flock(make_flock: Flocks, s3_server: S3Server) -> S3Flock:
    return make_flock.s3(s3_server)


@pytest.fixture
def writer(flock: S3Flock) -> Writer:
    return Writer(flock)


# ---------------------------------------------------------------------- the managed bucket (D85)


def test_managed_bucket_is_created_with_the_org(flock: S3Flock) -> None:
    api = flock.client()
    # flock-models (014) is the other bucket Flock manages.
    bucket, models = api.get(BUCKETS).json()["buckets"]
    assert (models["name"], models["managed"]) == ("flock-models", "models")
    assert bucket["name"] == "flock-datasets"
    assert bucket["managed"] == "datasets"
    assert bucket["created_by"] is None
    (event,) = api.get(f"{BUCKETS}/flock-datasets").json()["events"]
    assert event["kind"] == "created" and event["user"] is None
    assert event["detail"] == {"via": "flock"}
    assert flock.s3.client().head_bucket(Bucket=upstream_name(flock))

    # A new org gets its own.
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    listed = api.get("/api/v1/orgs/lab/buckets").json()["buckets"]
    assert [(b["name"], b["managed"]) for b in listed] == [
        ("flock-datasets", "datasets"),
        ("flock-models", "models"),
    ]
    assert flock.s3.client().head_bucket(Bucket=upstream_name(flock, "lab"))


def test_startup_creates_missing_buckets_and_adopts_existing_ones(
    make_flock: Flocks, s3_server: S3Server, wait_for: Callable[..., Any]
) -> None:
    # Two orgs from before managed buckets: one already had a bucket named flock-datasets, the
    # other none.
    plain = make_flock()
    api = plain.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    prefix = s3_server.bucket_prefix()
    pk = plain.call(plain.store.org("flock")).pk
    old = f"{prefix}{pk:05d}-flock-datasets"
    s3_server.client().create_bucket(Bucket=old)
    s3_server.client().put_object(Bucket=old, Key="mine.txt", Body=b"kept")

    async def insert(conn: asyncpg.Connection) -> int:
        return await conn.fetchval(
            "INSERT INTO s3_buckets (org_pk, name, upstream_name, created_at) "
            "VALUES ($1, 'flock-datasets', $2, now()) RETURNING pk",
            pk,
            old,
        )

    sql(plain, "DELETE FROM s3_buckets")

    async def run() -> int:
        conn = await asyncpg.connect(plain.database_url)
        try:
            return await insert(conn)
        finally:
            await conn.close()

    bucket_pk = asyncio.run(run())
    plain.stop()
    make_flock.servers.remove(plain)

    flock = make_flock.s3(
        s3_server,
        database_url=plain.database_url,
        bucket_prefix=prefix,
        api_key=plain.api_key,
        token=plain.token,
    )
    api = flock.client()

    def managed(org: str) -> list:
        return [
            (b["name"], b["managed"])
            for b in api.get(f"/api/v1/orgs/{org}/buckets").json()["buckets"]
            if b["managed"] != "models"  # flock-models (014) is ensured with it
        ]

    wait_for(lambda: managed("lab") == [("flock-datasets", "datasets")])
    assert managed("flock") == [("flock-datasets", "datasets")]
    # Adopted, not replaced: the same row and the same objects.
    rows = sql(flock, "SELECT pk FROM s3_buckets WHERE managed = 'datasets' AND org_pk = $1", pk)
    assert [r["pk"] for r in rows] == [bucket_pk]
    assert keys(flock, old) == ["mine.txt"]
    # The tab finds its files.
    files = get(api, f"{DATASETS}/at").json()["files"]
    assert [f["name"] for f in files] == ["mine.txt"]


def test_the_datasets_tab_creates_a_missing_bucket(flock: S3Flock) -> None:
    """When creating it failed earlier, opening the tab tries again."""
    # As if the org's creation had failed to make it: no row, no bucket upstream.
    flock.s3.client().delete_bucket(Bucket=upstream_name(flock))
    sql(flock, "DELETE FROM s3_buckets WHERE managed = 'datasets'")
    names = [b["name"] for b in flock.client().get(BUCKETS).json()["buckets"]]
    assert names == ["flock-models"]
    listing = get(flock.client(), f"{DATASETS}/at")
    assert listing.status == 200, listing.body
    assert listing.json()["datasets"] == []
    names = [b["name"] for b in flock.client().get(BUCKETS).json()["buckets"]]
    assert names == ["flock-datasets", "flock-models"]


def test_managed_bucket_cant_be_deleted_and_flock_names_are_reserved(flock: S3Flock) -> None:
    api = flock.client()
    refused = api.delete(f"{BUCKETS}/flock-datasets")
    assert refused.status == 409
    assert refused.json()["error"] == "flock-datasets is managed by Flock and can't be deleted"
    names = [b["name"] for b in api.get(BUCKETS).json()["buckets"]]
    assert names == ["flock-datasets", "flock-models"]

    named = api.post(BUCKETS, {"name": "flock-models"})
    assert named.status == 422
    assert named.json()["error"] == "Names starting with flock- are reserved."
    assert api.post(BUCKETS, {"name": "flocked"}).status == 201


# ---------------------------------------------------------------------- folders (D87)


def test_listing_finds_datasets_at_any_depth(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("top", table(0, 5))
    writer.write("eval/mmlu", table(0, 5))
    writer.write("eval/mmlu", table(5, 5), mode="append")
    writer.write("eval/deep/x/y", table(0, 3))
    writer.write("eval/old", table(0, 3), enable_v2_manifest_paths=False)
    put(flock, "notes.txt", b"hello")
    put(flock, "eval/README.md", b"# Eval")
    put(flock, "eval/empty/", b"")
    api = flock.client()

    lists = wrap(monkeypatch, flock, "list_objects", lambda *a: None)
    root = get(api, f"{DATASETS}/at").json()
    # One LIST for the folder, and one per subfolder.
    assert len(lists) == 1 + 2
    assert root["kind"] == "folder" and root["path"] == ""
    assert [(d["name"], d["path"], d["version"]) for d in root["datasets"]] == [("top", "top", 1)]
    assert root["datasets"][0]["updated_at"] > 0
    assert [f["path"] for f in root["folders"]] == ["eval"]
    assert [(f["name"], f["size"]) for f in root["files"]] == [("notes.txt", 5)]
    assert root["cursor"] is None

    inside = get(api, f"{DATASETS}/at", path="eval").json()
    assert [(d["path"], d["version"]) for d in inside["datasets"]] == [
        ("eval/mmlu", 2),
        ("eval/old", None),  # the older manifest naming: a dataset, its version unknown
    ]
    assert [f["path"] for f in inside["folders"]] == ["eval/deep", "eval/empty"]
    assert [f["key"] for f in inside["files"]] == ["eval/README.md"]

    deep = get(api, f"{DATASETS}/at", path="eval/deep/x").json()
    assert [d["path"] for d in deep["datasets"]] == ["eval/deep/x/y"]

    dataset = get(api, f"{DATASETS}/at", path="eval/mmlu").json()
    assert dataset == {
        "kind": "dataset",
        "path": "eval/mmlu",
        "version": 2,
        "updated_at": dataset["updated_at"],
    }
    # A dataset's internals aren't browsed here.
    assert get(api, f"{DATASETS}/at", path="eval/mmlu/data").status == 404
    assert get(api, f"{DATASETS}/at", path="eval/mmlu/_versions").status == 404
    empty = get(api, f"{DATASETS}/at", path="eval/empty").json()
    assert (empty["datasets"], empty["folders"], empty["files"]) == ([], [], [])
    assert get(api, f"{DATASETS}/at", path="nowhere").status == 404
    assert get(api, f"{DATASETS}/at", path="/eval").status == 422


def test_listing_details_give_sizes_and_versions(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With ``details``, each dataset has its data size (as ``info`` has it) and a version in
    either naming. Sizes are cached by the manifest's ETag, so a second listing opens nothing."""
    writer.write("eval/mmlu", table(0, 5))
    writer.write("eval/mmlu", table(5, 5), mode="append")
    writer.write("eval/old", table(0, 3), enable_v2_manifest_paths=False)
    writer.write("eval/broken", table(0, 3))
    bucket = upstream_name(flock)
    manifest = keys(flock, bucket, "eval/broken/_versions/")[-1]
    put(flock, manifest, b"not a manifest")
    api = flock.client()

    plain = get(api, f"{DATASETS}/at", path="eval").json()
    assert all("size" not in d for d in plain["datasets"])

    def sizes() -> list[tuple]:
        listing = get(api, f"{DATASETS}/at", path="eval", details="true")
        assert listing.status == 200, listing.body
        return [(d["path"], d["version"], d["size"]) for d in listing.json()["datasets"]]

    def data_size(path: str) -> int:
        return get(api, f"{DATASETS}/info", path=path).json()["data_size"]

    first = sizes()
    mmlu, old = data_size("eval/mmlu"), data_size("eval/old")
    assert mmlu > 0 and old > 0
    # A dataset Lance can't read keeps its listed version, with no size.
    assert first == [("eval/broken", 1, None), ("eval/mmlu", 2, mmlu), ("eval/old", 1, old)]

    opened: list[str] = []
    original = lance.dataset

    def spy(uri: str, **kwargs: Any) -> Any:
        opened.append(uri.removeprefix(f"s3://{bucket}/"))
        return original(uri, **kwargs)

    monkeypatch.setattr(lance, "dataset", spy)
    assert sizes() == first
    # Only the older naming (asked of Lance for its version) and the broken one open again.
    assert sorted(opened) == ["eval/broken", "eval/old"]

    # A new version is a new manifest ETag, so its size is read again.
    writer.write("eval/mmlu", table(0, 50), mode="overwrite")
    opened.clear()
    rewritten = sizes()[1]
    assert "eval/mmlu" in opened
    assert rewritten == ("eval/mmlu", 3, data_size("eval/mmlu"))
    assert rewritten[2] != mmlu


def test_the_datasets_tab_creates_folders(flock: S3Flock, writer: Writer) -> None:
    """The Datasets tab's New folder writes the folder's marker through the Storage tab's
    route, and the empty folder lists."""
    writer.write("eval/mmlu", table(0, 1))
    api = flock.client()
    folders = "/api/v1/orgs/flock/buckets/flock-datasets/folders"
    assert api.post(folders, {"prefix": "eval/new/"}).status == 201
    assert api.post(folders, {"prefix": "fresh/"}).status == 201
    assert [f["path"] for f in get(api, f"{DATASETS}/at").json()["folders"]] == ["eval", "fresh"]
    inside = get(api, f"{DATASETS}/at", path="eval").json()
    assert [f["path"] for f in inside["folders"]] == ["eval/new"]
    empty = get(api, f"{DATASETS}/at", path="eval/new").json()
    assert (empty["datasets"], empty["folders"], empty["files"]) == ([], [], [])


def test_listing_pages(flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch) -> None:
    tune(monkeypatch, flock, PAGE=3)
    writer.write("d1", table(0, 1))
    writer.write("d2", table(0, 1))
    for name in ("a.txt", "b.txt", "c.txt", "f/x.txt"):
        put(flock, name, b"x")
    api = flock.client()
    seen: list[str] = []
    cursor = None
    for _ in range(5):
        page = get(api, f"{DATASETS}/at", **({"cursor": cursor} if cursor else {})).json()
        seen += [d["path"] for d in page["datasets"]]
        seen += [f["path"] for f in page["folders"]]
        seen += [f["key"] for f in page["files"]]
        cursor = page["cursor"]
        if cursor is None:
            break
    assert sorted(seen) == ["a.txt", "b.txt", "c.txt", "d1", "d2", "f"]


# ---------------------------------------------------------------------- the dataset page (D88-D92)


def test_info_rows_and_versions_at_any_version(flock: S3Flock, writer: Writer) -> None:
    path = "eval/mmlu"
    writer.write(path, table(0, 10))
    writer.write(path, table(10, 10), mode="append", transaction_properties={"message": "more"})
    ds = writer.open(path)
    ds.delete("id < 5")
    api = flock.client()
    tagged = api.request("PUT", f"{DATASETS}/tags/v1.0", body={"path": path, "version": 1})
    assert tagged.status == 200, tagged.body

    info = get(api, f"{DATASETS}/info", path=path).json()
    assert info["version"] == 3 and info["latest_version"] == 3
    assert info["rows"] == 15 and info["columns"] == 2
    assert info["fragments"] == 2 and info["data_size"] > 0
    assert info["timestamp"] > 0
    assert [f["name"] for f in info["schema"]] == ["id", "text"]
    assert info["schema"][0] == {
        "name": "id",
        "type": "int64",
        "nullable": True,
        "metadata": {},
        "children": [],
    }
    assert info["details"]["data_storage_version"]
    assert info["details"]["stable_row_ids"] is False
    assert info["tags"] == [{"name": "v1.0", "version": 1}]
    assert info["binary"] is False

    older = get(api, f"{DATASETS}/info", path=path, version="1").json()
    assert (older["version"], older["rows"], older["latest_version"]) == (1, 10, 3)
    by_tag = get(api, f"{DATASETS}/info", path=path, version="v1.0").json()
    assert (by_tag["version"], by_tag["rows"]) == (1, 10)
    assert get(api, f"{DATASETS}/info", path=path, version="9").status == 404
    assert get(api, f"{DATASETS}/info", path=path, version="nope").status == 404
    assert get(api, f"{DATASETS}/info", path="eval").status == 404

    rows = get(api, f"{DATASETS}/rows", path=path, version="3", offset=2, limit=3).json()
    assert rows["total"] == 15 and rows["limit"] == 3 and rows["version"] == 3
    assert [c["name"] for c in rows["columns"]] == ["id", "text"]
    assert [r[0]["v"] for r in rows["rows"]] == [7, 8, 9]
    assert rows["rows"][0][1] == {"k": "str", "v": "row 7"}
    first = get(api, f"{DATASETS}/rows", path=path, version="1", limit=2).json()
    assert [r[0]["v"] for r in first["rows"]] == [0, 1]
    assert get(api, f"{DATASETS}/rows", path=path).json()["limit"] == 50
    one = api.get(query(f"{DATASETS}/rows", path=path, columns=["text"], limit=1)).json()
    assert [c["name"] for c in one["columns"]] == ["text"] and len(one["rows"][0]) == 1
    assert api.get(query(f"{DATASETS}/rows", path=path, columns=["nope"])).status == 422
    beyond = get(api, f"{DATASETS}/rows", path=path, offset=100).json()
    assert beyond["rows"] == [] and beyond["total"] == 15

    history = get(api, f"{DATASETS}/versions", path=path).json()
    assert history["latest"] == 3 and history["cursor"] is None
    assert [
        (v["version"], v["operation"], v["rows"], v["rows_delta"], v["tags"])
        for v in history["versions"]
    ] == [
        (3, "Delete", 15, -5, []),
        (2, "Append", 20, 10, []),
        (1, "Overwrite", 10, None, ["v1.0"]),
    ]
    assert history["versions"][1]["properties"] == {"message": "more"}
    assert all(v["timestamp"] > 0 for v in history["versions"])

    # A page keeps the version it resolved: a write after that doesn't show in its requests.
    writer.write(path, table(100, 5), mode="append")
    pinned = get(api, f"{DATASETS}/rows", path=path, version="3").json()
    assert pinned["total"] == 15
    latest = get(api, f"{DATASETS}/info", path=path, version="3").json()
    assert (latest["version"], latest["latest_version"]) == (3, 4)


def test_versions_page(flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch) -> None:
    tune(monkeypatch, flock, VERSION_PAGE=2)
    writer.write("d", table(0, 1))
    for i in range(4):
        writer.write("d", table(i + 1, 1), mode="append")
    api = flock.client()
    first = get(api, f"{DATASETS}/versions", path="d").json()
    assert [v["version"] for v in first["versions"]] == [5, 4]
    assert first["cursor"] == 4
    assert first["versions"][1]["rows_delta"] == 1  # the version below the page is read too
    second = get(api, f"{DATASETS}/versions", path="d", cursor=4).json()
    assert [v["version"] for v in second["versions"]] == [3, 2]
    third = get(api, f"{DATASETS}/versions", path="d", cursor=second["cursor"]).json()
    assert [v["version"] for v in third["versions"]] == [1] and third["cursor"] is None


def cells_table() -> Any:
    image = pa.struct([("bytes", pa.binary()), ("path", pa.string())])
    features = {
        "info": {
            "features": {
                "label": {"names": ["cat", "dog"], "_type": "ClassLabel"},
                "picture": {"_type": "Image"},
            }
        }
    }
    schema = pa.schema(
        [
            pa.field("n", pa.int64()),
            pa.field("big", pa.int64()),
            pa.field("x", pa.float64()),
            pa.field("ok", pa.bool_()),
            pa.field("text", pa.string()),
            pa.field("at", pa.timestamp("us", tz="Asia/Taipei")),
            pa.field("day", pa.date32()),
            pa.field("png", pa.binary()),
            pa.field("raw", pa.large_binary()),
            pa.field("picture", image),
            pa.field("emb", pa.list_(pa.float32(), 16)),
            pa.field("nums", pa.list_(pa.int32())),
            pa.field("meta", pa.struct([("a", pa.int32()), ("b", pa.string())])),
            pa.field("label", pa.int64()),
            pa.field("blob", pa.large_binary(), metadata={"lance-encoding:blob": "true"}),
        ],
        metadata={"huggingface": json.dumps(features)},
    )
    return pa.table(
        {
            "n": [None, 1],
            "big": [2**60, 3],
            "x": [float("nan"), 1.5],
            "ok": [True, False],
            "text": ["é" * 600, "short"],
            "at": pa.array([1_700_000_000_000_000, 0], pa.timestamp("us", tz="Asia/Taipei")),
            "day": pa.array([19000, 0], pa.date32()),
            "png": [PNG, b"\x00\x01"],
            "raw": [JPEG * 100, b"z"],
            "picture": [{"bytes": JPEG, "path": "a.jpg"}, {"bytes": None, "path": "b.jpg"}],
            "emb": [[float(i) for i in range(16)], [0.0] * 16],
            "nums": [[1, 2, 3], []],
            "meta": [{"a": 1, "b": "x"}, None],
            "label": [1, 5],
            "blob": [b"b" * 3000, b""],
        },
        schema=schema,
    )


def test_rows_are_found_by_an_indexed_column(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = "traces/calls"
    text = "é" * 600  # longer than a page's cells
    rows = [{"key": "it's", "n": 7, "text": text}, {"key": "b", "n": 8, "text": "short"}]
    writer.write(path, pa.Table.from_pylist(rows))
    ds = writer.open(path)
    ds.create_scalar_index("key", "BTREE")
    ds.create_scalar_index("n", "BTREE")
    # Written after the index, which doesn't cover it.
    writer.write(
        path, pa.Table.from_pylist([{"key": "it's", "n": 9, "text": "new"}]), mode="append"
    )
    api = flock.client()

    found = get(api, f"{DATASETS}/find", path=path, column="key", value="it's").json()
    assert [c["name"] for c in found["columns"]] == ["key", "n", "text"]
    assert [r[1]["v"] for r in found["rows"]] == [7, 9]
    assert found["rows"][0][2] == {"k": "str", "v": text}  # in full
    assert found["more"] is False
    known = get(
        api, f"{DATASETS}/find", path=path, column="key", value="it's", indexed_only="true"
    ).json()
    assert [r[1]["v"] for r in known["rows"]] == [7]
    by_number = get(api, f"{DATASETS}/find", path=path, column="n", value="8").json()
    assert [r[0]["v"] for r in by_number["rows"]] == ["b"]
    none = get(api, f"{DATASETS}/find", path=path, column="key", value="' OR 1 = 1 --").json()
    assert none["rows"] == []

    for column, value in (("text", "short"), ("nope", "x"), ("n", "eight")):
        assert get(api, f"{DATASETS}/find", path=path, column=column, value=value).status == 422
    # A version from before the index has none to use.
    old = get(api, f"{DATASETS}/find", path=path, version="1", column="key", value="b")
    assert old.status == 422

    tune(monkeypatch, flock, FOUND_ROWS=1)
    one = get(api, f"{DATASETS}/find", path=path, column="key", value="it's").json()
    assert len(one["rows"]) == 1 and one["more"] is True
    # A row at a time, and none after the first has passed what a lookup may hold.
    tune(monkeypatch, flock, FOUND_ROWS=200, FOUND_BYTES=100)
    held = get(api, f"{DATASETS}/find", path=path, column="key", value="it's").json()
    assert [r[1]["v"] for r in held["rows"]] == [7] and held["more"] is True

    # With every turn taken, a lookup past the index gives up; one within it needs none.
    tune(monkeypatch, flock, _finding=asyncio.Semaphore(0), FIND_WAIT=0.01)
    query = {"path": path, "column": "key", "value": "b"}
    assert get(api, f"{DATASETS}/find", **query).status == 502
    assert get(api, f"{DATASETS}/find", indexed_only="true", **query).status == 200


def test_a_lookup_whose_reader_left_gives_its_turn_up(flock: S3Flock, writer: Writer) -> None:
    writer.write("keys", pa.table({"key": ["a"]}))
    writer.open("keys").create_scalar_index("key", "BTREE")
    org = flock.call(flock.store.org("flock"))

    async def left() -> bool:
        return True

    lookup = datasets(flock).find
    with pytest.raises(BadGateway, match="reader left"):
        flock.call(lookup(org, "keys", None, "key", "a", False, left=left))
    # The turn is free again.
    assert len(flock.call(lookup(org, "keys", None, "key", "a", False))["rows"]) == 1


def test_cells_render_each_type(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    tune(monkeypatch, flock, IMAGE_LIMIT=1000)
    writer.write("cells", cells_table())
    api = flock.client()
    info = get(api, f"{DATASETS}/info", path="cells").json()
    assert info["binary"] is True
    types = {f["name"]: f["type"] for f in info["schema"]}
    assert types["blob"] == "blob"
    assert types["emb"] == "fixed_size_list<item: float>[16]"
    meta = next(f for f in info["schema"] if f["name"] == "meta")
    assert [c["name"] for c in meta["children"]] == ["a", "b"]
    assert "huggingface" in info["metadata"]

    page = get(api, f"{DATASETS}/rows", path="cells").json()
    assert page["limit"] == 10  # binary columns: smaller pages
    names = [c["name"] for c in page["columns"]]
    first, second = ({n: cell for n, cell in zip(names, row, strict=True)} for row in page["rows"])
    assert first["n"] == {"k": "null"} and second["n"] == {"k": "num", "v": 1}
    assert first["big"] == {"k": "num", "v": str(2**60)}  # beyond what JSON numbers hold
    assert first["x"] == {"k": "num", "v": "nan"} and second["x"] == {"k": "num", "v": 1.5}
    assert first["ok"] == {"k": "bool", "v": True}
    assert first["text"] == {"k": "str", "v": "é" * 500, "len": 600}
    assert second["text"] == {"k": "str", "v": "short"}
    assert first["at"] == {"k": "time", "v": "2023-11-15T06:13:20+08:00"}
    assert first["day"] == {"k": "time", "v": "2022-01-08"}
    assert first["png"] == {
        "k": "image",
        "mime": "image/png",
        "size": len(PNG),
        "data": base64.b64encode(PNG).decode(),
    }
    assert second["png"] == {"k": "bin", "size": 2}
    assert first["raw"] == {"k": "bin", "size": len(JPEG) * 100}  # an image, but too large
    assert first["picture"]["k"] == "image" and first["picture"]["mime"] == "image/jpeg"
    assert second["picture"] == {"k": "str", "v": "b.jpg"}
    assert first["emb"] == {
        "k": "vec",
        "dtype": "float",
        "len": 16,
        "head": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0],
    }
    assert first["nums"] == {"k": "json", "v": "[1,2,3]"}
    assert first["meta"] == {"k": "json", "v": '{"a":1,"b":"x"}'}
    assert second["meta"] == {"k": "null"}
    assert first["label"] == {"k": "num", "v": 1, "label": "dog"}
    assert second["label"] == {"k": "num", "v": 5}  # out of the names' range
    assert first["blob"] == {"k": "blob", "size": 3000}
    assert {c["name"]: c.get("feature") for c in page["columns"]}["label"] == "ClassLabel"

    full = get(api, f"{DATASETS}/cell", path="cells", row=0, column="text").json()
    assert full["cell"] == {"k": "str", "v": "é" * 600}
    vector = get(api, f"{DATASETS}/cell", path="cells", row=0, column="emb").json()
    assert json.loads(vector["cell"]["v"]) == [float(i) for i in range(16)]
    assert get(api, f"{DATASETS}/cell", path="cells", row=9, column="text").status == 404
    assert get(api, f"{DATASETS}/cell", path="cells", row=0, column="nope").status == 404


def test_a_page_sends_at_most_its_byte_budget(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    tune(monkeypatch, flock, PAGE_BYTES=len(PNG) * 2)
    writer.write("pics", pa.table({"img": pa.array([PNG] * 4, pa.binary())}))
    page = get(flock.client(), f"{DATASETS}/rows", path="pics").json()
    assert [row[0]["k"] for row in page["rows"]] == ["image", "image", "bin", "bin"]
    assert page["rows"][3][0] == {"k": "bin", "size": len(PNG)}


def test_readme(flock: S3Flock, writer: Writer) -> None:
    writer.write("with", table(0, 1))
    writer.write("without", table(0, 1))
    put(flock, "with/README.md", "# MMLU\n\nQuestions. ✓".encode())
    api = flock.client()
    got = get(api, f"{DATASETS}/readme", path="with").json()
    assert got == {"text": "# MMLU\n\nQuestions. ✓", "truncated": False}
    assert get(api, f"{DATASETS}/readme", path="without").status == 404
    assert get(api, f"{DATASETS}/readme", path="nowhere").status == 404


def test_lance_errors_are_502(flock: S3Flock, writer: Writer) -> None:
    writer.write("broken", table(0, 3))
    data = [k for k in keys(flock, upstream_name(flock), "broken/data/")]
    flock.s3.client().delete_object(Bucket=upstream_name(flock), Key=data[0])
    got = get(flock.client(), f"{DATASETS}/rows", path="broken")
    assert got.status == 502
    assert "Lance" in got.json()["error"]


# ---------------------------------------------------------------------- the trash (D93)


def test_delete_moves_to_the_trash_and_restores(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = "eval/mmlu"
    writer.write(path, table(0, 10))
    writer.write(path, table(10, 10), mode="append")
    put(flock, f"{path}/README.md", b"# card")
    bucket = upstream_name(flock)
    before = keys(flock, bucket, f"{path}/")
    copies = wrap(monkeypatch, flock, "copy_object", lambda *a: None)
    deletes = wrap(monkeypatch, flock, "delete_keys", lambda *a: None)
    api = flock.client()

    deleted = api.post(f"{DATASETS}/delete", {"path": path})
    assert deleted.status == 200, deleted.body
    entry = deleted.json()
    assert entry["path"] == path and entry["latest_version"] == 2
    assert entry["objects"] == len(before) and entry["bytes"] > 0
    assert entry["deleted_by"]["email"] == flock.ADMIN_EMAIL
    assert entry["expires_at"] == pytest.approx(entry["deleted_at"] + 14 * 86400)
    # _versions/ copied last, and deleted first.
    copied = [args[1] for args in copies]
    first_version = next(i for i, k in enumerate(copied) if "/_versions/" in k)
    assert all("/_versions/" in k for k in copied[first_version:])
    assert all("/_versions/" in k for k in deletes[0][1])
    assert keys(flock, bucket, f"{path}/") == []
    assert get(api, f"{DATASETS}/at", path=path).status == 404

    trash = datasets(flock).trash
    prefix = f"{flock.call(flock.store.org('flock')).pk:05d}/{entry['id']}/"
    assert keys(flock, trash, prefix) == [prefix + k.removeprefix(f"{path}/") for k in before]
    (listed,) = get(api, f"{DATASETS}/trash").json()["entries"]
    assert listed["id"] == entry["id"] and listed["moved_at"] is not None

    restored = api.post(f"{DATASETS}/trash/{entry['id']}/restore", {})
    assert restored.status == 200, restored.body
    assert restored.json() == {"path": path, "project": None}
    assert keys(flock, bucket, f"{path}/") == before
    assert keys(flock, trash, prefix) == []
    assert get(api, f"{DATASETS}/trash").json()["entries"] == []
    assert get(api, f"{DATASETS}/info", path=path).json()["rows"] == 20
    assert writer.open(path, 1).count_rows() == 10


def test_the_trash_is_out_of_every_key_s_reach(flock: S3Flock, writer: Writer) -> None:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError

    writer.write("d", table(0, 1))
    assert flock.client().post(f"{DATASETS}/delete", {"path": "d"}).status == 200
    creds = flock.credentials()
    s3 = boto3.client(
        "s3",
        endpoint_url=flock.proxy.url,
        aws_access_key_id=creds["access_key_id"],
        aws_secret_access_key=creds["secret_access_key"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 1}),
    )
    names = [b["Name"] for b in s3.list_buckets()["Buckets"]]
    assert names == ["flock-datasets", "flock-models"]
    trash = datasets(flock).trash
    for name in (trash, "flock-trash"):
        with pytest.raises(ClientError) as raised:
            s3.list_objects_v2(Bucket=name)
        assert raised.value.response["Error"]["Code"] == "NoSuchBucket"


def test_restore_to_another_path_when_the_old_one_is_taken(flock: S3Flock, writer: Writer) -> None:
    writer.write("d", table(0, 3))
    api = flock.client()
    pk = api.post(f"{DATASETS}/delete", {"path": "d"}).json()["id"]
    writer.write("d", table(0, 1))  # a new dataset at the old path
    taken = api.post(f"{DATASETS}/trash/{pk}/restore", {})
    assert taken.status == 409
    assert taken.json() == {
        "error": "Something already exists at d.",
        "errors": [{"message": "Something already exists at d."}],
        "taken": True,
    }
    assert api.post(f"{DATASETS}/trash/{pk}/restore", {"to": "bad path"}).status == 422
    moved = api.post(f"{DATASETS}/trash/{pk}/restore", {"to": "restored/d"})
    assert moved.status == 200, moved.body
    assert get(api, f"{DATASETS}/info", path="restored/d").json()["rows"] == 3
    assert get(api, f"{DATASETS}/info", path="d").json()["rows"] == 1


def test_delete_for_good_and_who_may(flock: S3Flock, writer: Writer) -> None:
    alice = flock.add_user("alice@flock.test", "member")
    api = flock.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    olga = flock.add_user("olga@flock.test", "member", org="lab")
    writer.write("d", table(0, 3))

    # Members delete datasets, but only admins see the trash.
    deleted = alice.api.post(f"{DATASETS}/delete", {"path": "d"})
    assert deleted.status == 200, deleted.body
    pk = deleted.json()["id"]
    assert get(alice.api, f"{DATASETS}/trash").status == 403
    assert alice.api.post(f"{DATASETS}/trash/{pk}/restore", {}).status == 403
    assert alice.api.delete(f"{DATASETS}/trash/{pk}").status == 403

    # Another org's admin sees nothing of it.
    assert api.get("/api/v1/orgs/lab/datasets/trash").json()["entries"] == []
    assert api.post(f"/api/v1/orgs/lab/datasets/trash/{pk}/restore", {}).status == 404

    assert api.delete(f"{DATASETS}/trash/{pk}").status == 204
    prefix = f"{flock.call(flock.store.org('flock')).pk:05d}/{pk}/"
    assert keys(flock, datasets(flock).trash, prefix) == []
    assert get(api, f"{DATASETS}/trash").json()["entries"] == []
    assert api.delete(f"{DATASETS}/trash/{pk}").status == 404

    # Someone outside the org reads a public dataset, and gets 404 everywhere once it is private.
    writer.write("e", table(0, 1))
    assert make_public(api, "e").status == 200
    assert get(olga.api, f"{DATASETS}/info", path="e").status == 200
    assert make_private(api, "e").status == 204
    for method, path, body in [
        ("GET", f"{DATASETS}/at", None),
        ("GET", query(f"{DATASETS}/info", path="e"), None),
        ("GET", query(f"{DATASETS}/rows", path="e"), None),
        ("GET", query(f"{DATASETS}/find", path="e", column="id", value="0"), None),
        ("GET", query(f"{DATASETS}/cell", path="e", row=0, column="id"), None),
        ("GET", query(f"{DATASETS}/versions", path="e"), None),
        ("GET", query(f"{DATASETS}/readme", path="e"), None),
        ("POST", f"{DATASETS}/delete", {"path": "e"}),
        ("GET", f"{DATASETS}/trash", None),
        ("POST", f"{DATASETS}/trash/{pk}/restore", {}),
        ("DELETE", f"{DATASETS}/trash/{pk}", None),
        ("POST", f"{DATASETS}/rename", {"path": "e", "to": "f"}),
        ("PUT", f"{DATASETS}/tags/t", {"path": "e", "version": 1}),
        ("DELETE", query(f"{DATASETS}/tags/t", path="e"), None),
    ]:
        assert olga.api.request(method, path, body=body).status == 404, (method, path)
    assert get(api, f"{DATASETS}/info", path="e").status == 200


def test_delete_limits(flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch) -> None:
    writer.write("d", table(0, 3))
    writer.write("d", table(3, 3), mode="append")
    before = keys(flock, upstream_name(flock), "d/")
    tune(monkeypatch, flock, MOVE_OBJECTS=2)
    refused = flock.client().post(f"{DATASETS}/delete", {"path": "d"})
    assert refused.status == 409
    command = "aws s3 rm --recursive s3://flock-datasets/d/ --profile flock"
    assert refused.json()["command"] == command
    assert command in refused.json()["error"]
    tune(monkeypatch, flock, MOVE_OBJECTS=10_000, MOVE_BYTES=10)
    assert flock.client().post(f"{DATASETS}/delete", {"path": "d"}).status == 409
    assert keys(flock, upstream_name(flock), "d/") == before
    assert get(flock.client(), f"{DATASETS}/trash").json()["entries"] == []


def test_sweep_removes_entries_after_14_days(flock: S3Flock, writer: Writer) -> None:
    writer.write("old", table(0, 1))
    writer.write("new", table(0, 1))
    api = flock.client()
    old = api.post(f"{DATASETS}/delete", {"path": "old"}).json()["id"]
    new = api.post(f"{DATASETS}/delete", {"path": "new"}).json()["id"]
    sql(
        flock, "UPDATE dataset_trash SET deleted_at = now() - interval '15 days' WHERE pk = $1", old
    )
    done = flock.call(datasets(flock).sweep())
    assert done["expired"] == 1
    org = flock.call(flock.store.org("flock")).pk
    trash = datasets(flock).trash
    assert keys(flock, trash, f"{org:05d}/{old}/") == []
    assert keys(flock, trash, f"{org:05d}/{new}/") != []
    assert [e["id"] for e in get(api, f"{DATASETS}/trash").json()["entries"]] == [new]


def test_sweep_settles_stuck_moves_and_orphans(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = flock.call(flock.store.org("flock")).pk
    bucket = upstream_name(flock)
    trash = datasets(flock).trash
    flock.call(datasets(flock)._ensure_trash())
    client = flock.s3.client()

    def stuck(path: str) -> int:
        """A move whose request died after copying: the row and the trash copy."""
        (row,) = sql(
            flock,
            "INSERT INTO dataset_trash (org_pk, path, deleted_at, objects, bytes) "
            "VALUES ($1, $2, now(), 0, 0) RETURNING pk",
            org,
            path,
        )
        for key in keys(flock, bucket, f"{path}/"):
            client.copy_object(
                Bucket=trash,
                Key=f"{org:05d}/{row['pk']}/{key.removeprefix(path + '/')}",
                CopySource={"Bucket": bucket, "Key": key},
            )
        return row["pk"]

    # Still at its path: the move is undone.
    writer.write("kept", table(0, 3))
    kept = stuck("kept")
    # Its _versions/ already deleted: the move is finished.
    writer.write("gone", table(0, 3))
    gone = stuck("gone")
    for key in keys(flock, bucket, "gone/_versions/"):
        client.delete_object(Bucket=bucket, Key=key)
    # A trash prefix with no row at all.
    client.put_object(Bucket=trash, Key=f"{org:05d}/99999/x", Body=b"x")
    # As if an hour had passed (and a day, for the orphan).
    tune(monkeypatch, flock, STUCK_AFTER=0, ORPHAN_AFTER=0)

    done = flock.call(datasets(flock).sweep())
    assert done == {"expired": 0, "settled": 2, "orphans": 1}
    assert keys(flock, trash, f"{org:05d}/{kept}/") == []
    assert get(flock.client(), f"{DATASETS}/info", path="kept").json()["rows"] == 3
    assert keys(flock, bucket, "gone/") == []
    assert keys(flock, trash, f"{org:05d}/{gone}/") != []
    assert keys(flock, trash, f"{org:05d}/99999/") == []
    entries = get(flock.client(), f"{DATASETS}/trash").json()["entries"]
    assert [(e["id"], e["moved_at"] is not None) for e in entries] == [(gone, True)]


def test_deleting_an_org_empties_its_trash(flock: S3Flock, wait_for: Callable[..., Any]) -> None:
    api = flock.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    Writer(flock, "lab").write("d", table(0, 1))
    pk = api.post("/api/v1/orgs/lab/datasets/delete", {"path": "d"}).json()["id"]
    org = flock.call(flock.store.org("lab")).pk
    trash = datasets(flock).trash
    assert keys(flock, trash, f"{org:05d}/") != []
    assert api.delete("/api/v1/orgs/lab").status == 204
    wait_for(lambda: keys(flock, trash, f"{org:05d}/") == [])
    assert sql(flock, "SELECT pk FROM dataset_trash WHERE pk = $1", pk) == []


# ---------------------------------------------------------------------- renaming (D95)


def test_rename_keeps_everything(flock: S3Flock, writer: Writer) -> None:
    writer.write("scratch/mmlu", table(0, 10))
    writer.write("scratch/mmlu", table(10, 10), mode="append")
    ds = writer.open("scratch/mmlu")
    ds.delete("id = 3")
    ds = writer.open("scratch/mmlu")
    ds.create_scalar_index("id", "BTREE")
    ds.tags.create("v1", 1)
    put(flock, "scratch/mmlu/README.md", b"# MMLU")
    api = flock.client()
    before = get(api, f"{DATASETS}/info", path="scratch/mmlu").json()

    renamed = api.post(f"{DATASETS}/rename", {"path": "scratch/mmlu", "to": "eval/new/mmlu"})
    assert renamed.status == 200, renamed.body
    assert renamed.json() == {"path": "eval/new/mmlu", "project": None}
    assert keys(flock, upstream_name(flock), "scratch/") == []
    assert get(api, f"{DATASETS}/at", path="scratch/mmlu").status == 404

    after = get(api, f"{DATASETS}/info", path="eval/new/mmlu").json()
    # The time of each version is Lance's, not the copy's.
    names = ("version", "timestamp", "rows", "columns", "fragments", "data_size", "tags", "schema")
    for name in names:
        assert after[name] == before[name], name
    assert after["rows"] == 19
    assert [i["columns"] for i in after["details"]["indices"]] == [["id"]]
    versions = get(api, f"{DATASETS}/versions", path="eval/new/mmlu").json()["versions"]
    assert [v["version"] for v in versions] == [4, 3, 2, 1]
    assert get(api, f"{DATASETS}/info", path="eval/new/mmlu", version="v1").json()["rows"] == 10
    assert get(api, f"{DATASETS}/readme", path="eval/new/mmlu").json()["text"] == "# MMLU"
    moved = writer.open("eval/new/mmlu")
    assert moved.to_table(filter="id = 15").num_rows == 1


def test_rename_refusals(flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch) -> None:
    writer.write("a", table(0, 3))
    writer.write("b", table(0, 3))
    put(flock, "files/x.txt", b"x")
    api = flock.client()

    def rename(to: str) -> Any:
        return api.post(f"{DATASETS}/rename", {"path": "a", "to": to})

    taken = rename("b")
    assert taken.status == 409 and taken.json()["error"] == "Something already exists at b."
    assert rename("files").status == 409
    assert rename("a/inner").status == 422
    assert rename("a").status == 422
    assert rename("b/inner").status == 422  # inside another dataset
    for bad in ("x//y", "/x", "x/", "spa ce", "é", "x/../y", "x/_versions", "x" * 513):
        assert rename(bad).status == 422, bad
    assert api.post(f"{DATASETS}/rename", {"path": "nope", "to": "c"}).status == 404
    tune(monkeypatch, flock, MOVE_OBJECTS=2)
    limited = rename("c")
    assert limited.status == 409
    assert limited.json()["command"] == (
        "aws s3 mv --recursive s3://flock-datasets/a/ s3://flock-datasets/c/ --profile flock"
    )
    assert keys(flock, upstream_name(flock), "c/") == []
    assert get(api, f"{DATASETS}/info", path="a").status == 200


def test_rename_refused_when_written_during_the_copy(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("a", table(0, 3))
    wrote = []

    async def append(*args: Any) -> None:
        if not wrote:
            wrote.append(True)
            await asyncio.to_thread(writer.write, "a", table(3, 3), "append")

    wrap(monkeypatch, flock, "copy_object", append)
    refused = flock.client().post(f"{DATASETS}/rename", {"path": "a", "to": "b"})
    assert refused.status == 409
    assert refused.json()["error"] == "The dataset changed while it was being renamed. Try again."
    assert keys(flock, upstream_name(flock), "b/") == []
    assert get(flock.client(), f"{DATASETS}/info", path="a").json()["rows"] == 6


def test_rename_copies_large_objects_in_parts(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("a", table(0, 3))
    big = bytes(range(256)) * (12 * 4096)  # 12 MiB
    put(flock, "a/extra/big.bin", big)
    tune(monkeypatch, flock, COPY_LIMIT=8 * 1024 * 1024, COPY_PART=5 * 1024 * 1024)
    parts = wrap(monkeypatch, flock, "copy_large", lambda *a: None)
    renamed = flock.client().post(f"{DATASETS}/rename", {"path": "a", "to": "b"})
    assert renamed.status == 200, renamed.body
    assert [args[1] for args in parts] == ["a/extra/big.bin"]
    got = flock.s3.client().get_object(Bucket=upstream_name(flock), Key="b/extra/big.bin")
    assert hashlib.sha256(got["Body"].read()).digest() == hashlib.sha256(big).digest()
    assert get(flock.client(), f"{DATASETS}/info", path="b").json()["rows"] == 3


# ---------------------------------------------------------------------- tags (D96)


def test_tags(flock: S3Flock, writer: Writer) -> None:
    writer.write("d", table(0, 1))
    writer.write("d", table(1, 1), mode="append")
    writer.write("d", table(2, 1), mode="append")
    api = flock.client()
    tags = f"{DATASETS}/tags"

    def put_tag(tag: str, version: int, **body: Any) -> Any:
        return api.request(
            "PUT", f"{tags}/{quote(tag, safe='')}", body={"path": "d", "version": version, **body}
        )

    assert put_tag("v1.0", 1).json() == {"tag": "v1.0", "version": 1}
    assert put_tag("v1.0", 1).status == 200  # already there
    moving = put_tag("v1.0", 3)
    assert moving.status == 409
    assert moving.json()["error"] == "v1.0 is on version 1." and moving.json()["version"] == 1
    assert put_tag("v1.0", 3, move=True).status == 200
    assert get(api, f"{DATASETS}/info", path="d", version="v1.0").json()["version"] == 3
    history = get(api, f"{DATASETS}/versions", path="d").json()["versions"]
    assert [v["tags"] for v in history] == [["v1.0"], [], []]

    # Created elsewhere meanwhile: the second gets 409, offering the move.
    writer.open("d").tags.create("best", 2)
    raced = put_tag("best", 1)
    assert raced.status == 409 and raced.json()["version"] == 2

    for bad in ("ü", ".hidden", "-x", "a b", "x" * 101, "123"):
        assert put_tag(bad, 1).status in (404, 422), bad
    assert put_tag("x" * 100, 1).status == 200
    assert put_tag("t", 9).status == 404

    assert delete(api, f"{tags}/v1.0", path="d").status == 204
    assert get(api, f"{DATASETS}/info", path="d", version="v1.0").status == 404
    assert delete(api, f"{tags}/v1.0", path="d").status == 404
    assert sorted(t["name"] for t in get(api, f"{DATASETS}/info", path="d").json()["tags"]) == [
        "best",
        "x" * 100,
    ]


# ---------------------------------------------------------------------- public datasets (D115)


def make_public(client: Client, path: str) -> Any:
    return client.request("PUT", query(f"{DATASETS}/public", path=path))


def make_private(client: Client, path: str) -> Any:
    return client.request("DELETE", query(f"{DATASETS}/public", path=path))


def private_paths(flock: S3Flock) -> list[str]:
    return [r["path"] for r in sql(flock, "SELECT path FROM private_datasets ORDER BY path")]


def test_only_explicitly_granted_datasets_are_public(flock: S3Flock, writer: Writer) -> None:
    path = "eval/mmlu"
    writer.write(path, table(0, 10))
    writer.write(path, table(10, 10), mode="append")
    writer.write("eval/sibling", table(0, 1))
    put(flock, f"{path}/README.md", b"# card")
    api = flock.client()
    assert get(api, f"{DATASETS}/info", path=path).json()["public"] is False
    assert make_public(api, path).status == 200
    assert make_public(api, "eval/sibling").status == 200
    tagged = api.request("PUT", f"{DATASETS}/tags/v1.0", body={"path": path, "version": 1})
    assert tagged.status == 200, tagged.body
    member = flock.add_user("m@x.io")
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    outsider = flock.add_user("o@x.io", org="lab").api
    anon = flock.anonymous()
    reads = [
        ("info", {}),
        ("info", {"version": "1"}),
        ("info", {"version": "v1.0"}),
        ("rows", {"version": "v1.0"}),
        ("cell", {"row": 0, "column": "text"}),
        ("versions", {}),
        ("readme", {}),
    ]
    assert get(api, f"{DATASETS}/info", path=path).json()["public"] is True
    for client in (outsider, anon):
        for route, params in reads:
            resp = get(client, f"{DATASETS}/{route}", path=path, **params)
            assert resp.status == 200, (route, params, resp.body)
        assert get(client, f"{DATASETS}/info", path=path, version="v1.0").json()["version"] == 1
        assert get(client, f"{DATASETS}/rows", path=path).json()["total"] == 20
        assert get(client, f"{DATASETS}/readme", path=path).json()["text"] == "# card"
        assert get(client, f"{DATASETS}/info", path="eval/sibling").status == 200
        # Datasets only: folders, the trash and listings stay members-only, and a public
        # dataset doesn't open the org's page (D114).
        assert get(client, f"{DATASETS}/info", path="eval").status == 404
        assert get(client, f"{DATASETS}/at", path="eval").status in (401, 404)
        assert get(client, f"{DATASETS}/trash").status in (401, 404)
        assert client.get("/api/v1/orgs/flock").status == 404
    assert anon.post(f"{DATASETS}/rename", {"path": path, "to": "x"}).status == 401
    assert outsider.post(f"{DATASETS}/delete", {"path": path}).status == 404

    # Admins only.
    assert make_private(member.api, path).status == 403
    assert make_private(outsider, path).status == 404
    assert make_private(api, path).status == 204
    assert make_private(api, path).status == 204  # already private
    assert get(api, f"{DATASETS}/info", path=path).json()["public"] is False
    assert get(member.api, f"{DATASETS}/rows", path=path).status == 200
    for client in (outsider, anon):
        for route, params in reads:
            assert get(client, f"{DATASETS}/{route}", path=path, **params).status == 404, route
        # Only the exact path.
        assert get(client, f"{DATASETS}/info", path="eval/sibling").status == 200

    assert make_public(member.api, path).status == 403
    made = make_public(api, path)
    assert made.status == 200, made.body
    assert made.json() == {"path": path, "public": True}
    assert get(anon, f"{DATASETS}/info", path=path).status == 200
    events = sql(
        flock,
        "SELECT kind, path, from_visibility, to_visibility FROM visibility_events ORDER BY pk",
    )
    assert [tuple(e) for e in events] == [
        ("dataset_visibility", path, "private", "public"),
        ("dataset_visibility", "eval/sibling", "private", "public"),
        ("dataset_visibility", path, "public", "private"),
        ("dataset_visibility", path, "private", "public"),
    ]


def test_a_path_made_private_ahead_is_private_from_its_first_version(
    flock: S3Flock, writer: Writer
) -> None:
    api = flock.client()
    anon = flock.anonymous()
    assert make_private(api, "exam/v1").status == 204
    writer.write("exam/v1", table(0, 3))
    assert get(anon, f"{DATASETS}/info", path="exam/v1").status == 404
    assert get(api, f"{DATASETS}/info", path="exam/v1").json()["public"] is False


def test_private_follows_renames_and_outlives_deletes(flock: S3Flock, writer: Writer) -> None:
    writer.write("a", table(0, 3))
    writer.write("open", table(0, 3))
    api = flock.client()
    assert make_public(api, "open").status == 200
    anon = flock.anonymous()
    assert make_private(api, "a").status == 204
    renamed = api.post(f"{DATASETS}/rename", {"path": "a", "to": "b/c"})
    assert renamed.status == 200, renamed.body
    assert get(anon, f"{DATASETS}/info", path="b/c").status == 404
    assert private_paths(flock) == ["b/c"]

    # A deleted dataset's flag stays: it comes back private, and so does a new one at its path.
    deleted = api.post(f"{DATASETS}/delete", {"path": "b/c"})
    assert deleted.status == 200, deleted.body
    writer.write("b/c", table(0, 1))
    assert get(anon, f"{DATASETS}/info", path="b/c").status == 404
    restored = api.post(f"{DATASETS}/trash/{deleted.json()['id']}/restore", {"to": "d"})
    assert restored.status == 200, restored.body
    assert get(anon, f"{DATASETS}/info", path="d").status == 404
    assert get(api, f"{DATASETS}/info", path="d").json()["rows"] == 3

    # A public dataset renamed onto a private path becomes private.
    assert make_private(api, "e").status == 204
    renamed = api.post(f"{DATASETS}/rename", {"path": "open", "to": "e"})
    assert renamed.status == 200, renamed.body
    assert get(anon, f"{DATASETS}/info", path="e").status == 404
    assert private_paths(flock) == ["b/c", "d", "e"]


# ---------------------------------------------------------------------- moving and deleting many (019)


def versions_last(keys: list[str]) -> bool:
    """Whether every ``_versions/`` key comes after every other one."""
    first = next((i for i, k in enumerate(keys) if "/_versions/" in k), len(keys))
    return all("/_versions/" in k for k in keys[first:])


def test_move_several_when_one_fails(flock: S3Flock, writer: Writer) -> None:
    writer.write("eval/mmlu", table(0, 3))
    writer.write("eval/arc", table(0, 2))
    writer.write("archive/arc", table(0, 1))
    put(flock, "eval/notes/x.txt", b"x")
    api = flock.client()

    moved = api.post(
        f"{DATASETS}/move",
        {"paths": ["eval/mmlu", "eval/arc", "eval/notes", "eval/nope"], "to": "archive"},
    )
    assert moved.status == 200, moved.body
    assert moved.json() == {
        "results": [
            {
                "path": "eval/mmlu",
                "to": "archive/mmlu",
                "project": None,
                "moved": True,
                "error": None,
                "taken": False,
            },
            {
                "path": "eval/arc",
                "to": "archive/arc",
                "project": None,
                "moved": False,
                "error": "Something already exists at archive/arc.",
                "taken": True,
            },
            {
                "path": "eval/notes",
                "to": "archive/notes",
                "project": None,
                "moved": True,
                "error": None,
                "taken": False,
            },
            {
                "path": "eval/nope",
                "to": "archive/nope",
                "project": None,
                "moved": False,
                "error": "Nothing exists at eval/nope.",
                "taken": False,
            },
        ]
    }
    assert get(api, f"{DATASETS}/info", path="archive/mmlu").json()["rows"] == 3
    assert get(api, f"{DATASETS}/info", path="eval/arc").json()["rows"] == 2
    assert get(api, f"{DATASETS}/info", path="archive/arc").json()["rows"] == 1
    bucket = upstream_name(flock)
    assert keys(flock, bucket, "archive/notes/") == ["archive/notes/x.txt"]
    assert keys(flock, bucket, "eval/mmlu/") == keys(flock, bucket, "eval/notes/") == []

    # To the top, and the request's own checks.
    top = api.post(f"{DATASETS}/move", {"paths": ["archive/mmlu"], "to": ""})
    assert top.json()["results"][0]["moved"] is True
    assert get(api, f"{DATASETS}/info", path="mmlu").json()["rows"] == 3
    for body in (
        {"paths": [], "to": "x"},
        {"paths": ["mmlu"]},
        {"paths": ["mmlu"], "to": "bad path"},
        {"paths": ["mmlu"], "to": "x", "path": "mmlu"},
    ):
        assert api.post(f"{DATASETS}/move", body).status == 422, body


def test_move_a_folder_with_its_loose_files(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("scratch/a", table(0, 3))
    writer.write("scratch/a", table(3, 3), mode="append")
    writer.write("scratch/deep/b", table(0, 2))
    put(flock, "scratch/notes.txt", b"notes")
    put(flock, "scratch/deep/README.md", b"# deep")
    api = flock.client()
    assert make_private(api, "scratch/a").status == 204
    assert make_public(api, "scratch/deep/b").status == 200
    bucket = upstream_name(flock)
    before = keys(flock, bucket, "scratch/")
    copies = wrap(monkeypatch, flock, "copy_object", lambda *a: None)
    deletes = wrap(monkeypatch, flock, "delete_keys", lambda *a: None)

    moved = api.post(f"{DATASETS}/move", {"paths": ["scratch"], "to": "eval"})
    assert moved.status == 200, moved.body
    assert moved.json()["results"] == [
        {
            "path": "scratch",
            "to": "eval/scratch",
            "project": None,
            "moved": True,
            "error": None,
            "taken": False,
        }
    ]
    assert keys(flock, bucket, "scratch/") == []
    assert keys(flock, bucket, "eval/scratch/") == ["eval/" + k for k in before]
    # Every dataset's _versions/ copied last and deleted first, so none is ever broken.
    assert versions_last([args[1] for args in copies])
    assert all("/_versions/" in k for k in deletes[0][1])
    assert {k for args in deletes for k in args[1] if "/_versions/" in k} == {
        k for k in before if "/_versions/" in k
    }
    assert get(api, f"{DATASETS}/info", path="eval/scratch/a").json()["rows"] == 6
    assert get(api, f"{DATASETS}/info", path="eval/scratch/deep/b").json()["rows"] == 2
    assert private_paths(flock) == ["eval/scratch/a"]

    # Renaming a folder is the same move, to any path.
    renamed = api.post(f"{DATASETS}/rename", {"path": "eval/scratch", "to": "done"})
    assert renamed.status == 200, renamed.body
    assert renamed.json() == {"path": "done", "project": None}
    assert keys(flock, bucket, "done/") == ["done/" + k.removeprefix("scratch/") for k in before]
    assert get(api, f"{DATASETS}/info", path="done/deep/b").json()["rows"] == 2
    listing = get(api, f"{DATASETS}/at", path="done").json()
    assert [d["name"] for d in listing["datasets"]] == ["a"]
    assert [f["name"] for f in listing["folders"]] == ["deep"]
    assert [f["name"] for f in listing["files"]] == ["notes.txt"]


def test_folder_moves_refused(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("f/a", table(0, 3))
    writer.write("g", table(0, 1))
    put(flock, "f/x.txt", b"x")
    api = flock.client()

    def rename(path: str, to: str) -> Any:
        return api.post(f"{DATASETS}/rename", {"path": path, "to": to})

    inside = rename("f", "f/sub")
    assert inside.status == 422
    assert inside.json()["error"] == "The new path can't be inside the folder."
    assert rename("f", "g").status == 409
    assert rename("f", "g/inner").status == 422  # inside a dataset
    assert rename("g/_versions", "h").status == 404  # inside a dataset isn't a folder

    moved = api.post(f"{DATASETS}/move", {"paths": ["f", "f/a", "g"], "to": "f/sub"})
    assert moved.status == 200, moved.body
    assert [(r["moved"], r["error"]) for r in moved.json()["results"]] == [
        (False, "f can't move into itself."),
        (True, None),
        (True, None),
    ]
    again = api.post(f"{DATASETS}/move", {"paths": ["f/sub"], "to": "f"})
    assert again.json()["results"][0]["error"] == "f/sub is already in f."

    # A dataset in the folder written to during the copy stops the whole folder.
    wrote = []

    async def append(*args: Any) -> None:
        if not wrote:
            wrote.append(True)
            await asyncio.to_thread(writer.write, "f/sub/a", table(3, 3), "append")

    wrap(monkeypatch, flock, "copy_object", append)
    changed = rename("f", "h")
    assert changed.status == 409
    assert changed.json()["error"] == (
        "A dataset in the folder changed while it was being moved. Try again."
    )
    assert keys(flock, upstream_name(flock), "h/") == []
    assert get(api, f"{DATASETS}/info", path="f/sub/a").json()["rows"] == 6


def test_limits_count_the_whole_request(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("a", table(0, 3))
    writer.write("b", table(0, 3))
    bucket = upstream_name(flock)
    before = keys(flock, bucket)
    # Each fits on its own, the two together don't.
    tune(monkeypatch, flock, MOVE_OBJECTS=len(keys(flock, bucket, "a/")))
    api = flock.client()

    moved = api.post(f"{DATASETS}/move", {"paths": ["a", "b"], "to": "x"})
    assert moved.status == 409
    assert moved.json()["command"] == (
        "aws s3 mv --recursive s3://flock-datasets/a/ s3://flock-datasets/x/a/ --profile flock\n"
        "aws s3 mv --recursive s3://flock-datasets/b/ s3://flock-datasets/x/b/ --profile flock"
    )
    deleted = api.post(f"{DATASETS}/delete", {"paths": ["a", "b"]})
    assert deleted.status == 409
    assert deleted.json()["command"] == (
        "aws s3 rm --recursive s3://flock-datasets/a/ --profile flock\n"
        "aws s3 rm --recursive s3://flock-datasets/b/ --profile flock"
    )
    assert keys(flock, bucket) == before
    assert get(api, f"{DATASETS}/trash").json()["entries"] == []

    # A folder's own limits are D95's: the folder holding both is too large.
    put(flock, "f/x.txt", b"x")
    assert api.post(f"{DATASETS}/move", {"paths": ["a"], "to": "f"}).status == 200
    assert api.post(f"{DATASETS}/move", {"paths": ["b"], "to": "f"}).status == 200
    refused = api.post(f"{DATASETS}/rename", {"path": "f", "to": "g"})
    assert refused.status == 409
    assert refused.json()["command"] == (
        "aws s3 mv --recursive s3://flock-datasets/f/ s3://flock-datasets/g/ --profile flock"
    )
    assert api.post(f"{DATASETS}/delete", {"path": "f"}).status == 409
    assert keys(flock, bucket, "g/") == []


def test_delete_a_folder_and_restore_it(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer.write("f/a", table(0, 3))
    writer.write("f/b/c", table(0, 2))
    put(flock, "f/x.txt", b"x")
    bucket = upstream_name(flock)
    before = keys(flock, bucket, "f/")
    copies = wrap(monkeypatch, flock, "copy_object", lambda *a: None)
    api = flock.client()

    deleted = api.post(f"{DATASETS}/delete", {"path": "f"})
    assert deleted.status == 200, deleted.body
    entry = deleted.json()
    assert entry["kind"] == "folder" and entry["path"] == "f"
    assert entry["latest_version"] is None and entry["objects"] == len(before)
    assert entry["deleted_by"]["email"] == flock.ADMIN_EMAIL
    assert versions_last([args[1] for args in copies])
    assert keys(flock, bucket, "f/") == []
    trash = datasets(flock).trash
    prefix = f"{flock.call(flock.store.org('flock')).pk:05d}/{entry['id']}/"
    assert keys(flock, trash, prefix) == [prefix + k.removeprefix("f/") for k in before]
    (listed,) = get(api, f"{DATASETS}/trash").json()["entries"]
    assert listed == entry

    # Restored as a whole, to another path when its own is taken.
    put(flock, "f/new.txt", b"new")
    taken = api.post(f"{DATASETS}/trash/{entry['id']}/restore", {})
    assert taken.status == 409 and taken.json()["taken"] is True
    restored = api.post(f"{DATASETS}/trash/{entry['id']}/restore", {"to": "g"})
    assert restored.status == 200, restored.body
    assert restored.json() == {"path": "g", "project": None}
    assert keys(flock, bucket, "g/") == ["g/" + k.removeprefix("f/") for k in before]
    assert get(api, f"{DATASETS}/info", path="g/b/c").json()["rows"] == 2
    assert keys(flock, trash, prefix) == []

    # And deleted for good.
    gone = api.post(f"{DATASETS}/delete", {"path": "g"}).json()
    assert api.delete(f"{DATASETS}/trash/{gone['id']}").status == 204
    assert get(api, f"{DATASETS}/trash").json()["entries"] == []


def test_delete_several(flock: S3Flock, writer: Writer) -> None:
    writer.write("a", table(0, 3))
    writer.write("f/b", table(0, 2))
    writer.write("solo", table(0, 1))
    api = flock.client()

    deleted = api.post(f"{DATASETS}/delete", {"paths": ["a", "f", "nope"]})
    assert deleted.status == 200, deleted.body
    results = deleted.json()["results"]
    assert [(r["path"], r["deleted"], r["error"]) for r in results] == [
        ("a", True, None),
        ("f", True, None),
        ("nope", False, "Nothing exists at nope."),
    ]
    assert results[0]["entry"]["kind"] == "dataset" and results[0]["entry"]["latest_version"] == 1
    assert results[1]["entry"]["kind"] == "folder"
    assert results[0]["entry"]["deleted_by"]["email"] == flock.ADMIN_EMAIL
    assert results[2]["entry"] is None
    entries = get(api, f"{DATASETS}/trash").json()["entries"]
    assert sorted(e["path"] for e in entries) == ["a", "f"]
    assert keys(flock, upstream_name(flock), "a/") == keys(flock, upstream_name(flock), "f/") == []

    # One path still answers its entry.
    solo = api.post(f"{DATASETS}/delete", {"path": "solo"})
    assert solo.status == 200, solo.body
    assert solo.json()["kind"] == "dataset" and solo.json()["path"] == "solo"
    assert api.post(f"{DATASETS}/delete", {"path": "nope"}).status == 404
    for body in ({}, {"path": "a", "paths": ["a"]}, {"paths": []}):
        assert api.post(f"{DATASETS}/delete", body).status == 422, body


def test_sweep_settles_stuck_folder_moves(
    flock: S3Flock, writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = flock.call(flock.store.org("flock")).pk
    bucket = upstream_name(flock)
    trash = datasets(flock).trash
    flock.call(datasets(flock)._ensure_trash())
    client = flock.s3.client()

    def stuck(path: str, copied: int) -> int:
        """A folder's move whose request died after copying ``copied`` objects."""
        objects = keys(flock, bucket, f"{path}/")
        (row,) = sql(
            flock,
            "INSERT INTO dataset_trash (org_pk, path, deleted_at, objects, bytes, kind) "
            "VALUES ($1, $2, now(), $3, 0, 'folder') RETURNING pk",
            org,
            path,
            len(objects),
        )
        for key in objects[:copied]:
            client.copy_object(
                Bucket=trash,
                Key=f"{org:05d}/{row['pk']}/{key.removeprefix(path + '/')}",
                CopySource={"Bucket": bucket, "Key": key},
            )
        return row["pk"]

    writer.write("kept/a", table(0, 3))
    kept = stuck("kept", 1)  # its copy is incomplete: undone
    writer.write("gone/a", table(0, 3))
    gone = stuck("gone", 100)  # its copy is complete: finished
    tune(monkeypatch, flock, STUCK_AFTER=0)

    done = flock.call(datasets(flock).sweep())
    assert done["settled"] == 2
    assert keys(flock, trash, f"{org:05d}/{kept}/") == []
    assert get(flock.client(), f"{DATASETS}/info", path="kept/a").json()["rows"] == 3
    assert keys(flock, bucket, "gone/") == []
    assert keys(flock, trash, f"{org:05d}/{gone}/") != []
    entries = get(flock.client(), f"{DATASETS}/trash").json()["entries"]
    assert [(e["id"], e["kind"], e["moved_at"] is not None) for e in entries] == [
        (gone, "folder", True)
    ]


@pytest.mark.parametrize(
    "path",
    [
        "eval/private/",
        "eval/Private",
        "eval/%70rivate",
        "eval/x/../private",
        "eval/./private",
        "eval/private2",
        "eval",
        "eval/private/child",
    ],
)
def test_private_dataset_path_variants_do_not_read_its_rows(
    flock: S3Flock, writer: Writer, path: str
) -> None:
    writer.write("eval/private", table(0, 1))
    api = flock.client()
    assert make_private(api, "eval/private").status == 204
    assert api.post("/api/v1/orgs", {"name": "other"}).status == 201
    outsider = flock.add_user("outsider@x.io", org="other").api
    for client in (flock.anonymous(), outsider):
        for version in (None, "1"):
            params = {"path": path, "limit": 1}
            if version is not None:
                params["version"] = version
            response = get(client, f"{DATASETS}/rows", **params)
            assert response.status in (400, 404, 422), response.body
    assert get(api, f"{DATASETS}/rows", path="eval/private").status == 200


def test_private_dataset_refusal_does_not_reveal_its_organization(
    flock: S3Flock, writer: Writer
) -> None:
    writer.write("private", table(0, 1))
    api = flock.client()
    assert make_private(api, "private").status == 204
    assert api.post("/api/v1/orgs", {"name": "other"}).status == 201
    outsider = flock.add_user("outside@x.io", org="other").api
    for client in (flock.anonymous(), outsider):
        hidden = get(client, f"{DATASETS}/info", path="private")
        missing = get(client, "/api/v1/orgs/missing/datasets/info", path="private")
        assert hidden.status == missing.status == 404
        assert hidden.body == missing.body


def test_new_paths_are_private_after_the_visibility_cutover(flock: S3Flock, writer: Writer) -> None:
    writer.write("existing/public", table(0, 2))
    writer.write("existing/private", table(0, 2))
    api = flock.client()
    assert make_private(api, "existing/private").status == 204

    anon = flock.anonymous()
    assert api.post("/api/v1/orgs", {"name": "outsiders"}).status == 201
    outsider = flock.add_user("outside@default.test", org="outsiders").api
    assert get(outsider, f"{DATASETS}/info", path="existing/public").status == 404
    assert get(anon, f"{DATASETS}/info", path="existing/public").status == 404
    assert get(anon, f"{DATASETS}/info", path="existing/private").status == 404
    writer.write("new", table(0, 2))
    put(flock, "new/README.md", b"# private")
    assert get(api, f"{DATASETS}/info", path="new").json()["public"] is False
    for route, params in (
        ("info", {}),
        ("info", {"version": "1"}),
        ("rows", {}),
        ("cell", {"row": 0, "column": "text"}),
        ("versions", {}),
        ("readme", {}),
    ):
        for client in (anon, outsider):
            assert get(client, f"{DATASETS}/{route}", path="new", **params).status == 404
    assert make_public(api, "new").status == 200
    assert get(outsider, f"{DATASETS}/info", path="new").status == 200
    assert get(anon, f"{DATASETS}/info", path="new").status == 200
    assert make_private(api, "new").status == 204
    assert get(anon, f"{DATASETS}/info", path="new").status == 404


def test_explicit_grants_follow_moves_without_opening_private_targets(
    flock: S3Flock, writer: Writer
) -> None:
    api = flock.client()
    anon = flock.anonymous()
    writer.write("folder/public", table(0, 2))
    writer.write("folder/private", table(0, 2))
    assert make_public(api, "folder/public").status == 200
    moved = api.post(f"{DATASETS}/rename", {"path": "folder", "to": "moved"})
    assert moved.status == 200, moved.body
    assert get(anon, f"{DATASETS}/info", path="moved/public").status == 200
    assert get(anon, f"{DATASETS}/info", path="moved/private").status == 404
    writer.write("folder/public", table(0, 1))
    assert get(anon, f"{DATASETS}/info", path="folder/public").status == 404

    assert make_private(api, "blocked").status == 204
    assert api.post(f"{DATASETS}/rename", {"path": "moved/public", "to": "blocked"}).status == 200
    assert get(anon, f"{DATASETS}/info", path="blocked").status == 404
    # A stale destination grant must not expose an implicitly private source.
    assert make_public(api, "destination").status == 200
    writer.write("implicit", table(0, 2))
    assert api.post(f"{DATASETS}/rename", {"path": "implicit", "to": "destination"}).status == 200
    assert get(anon, f"{DATASETS}/info", path="destination").status == 404
    assert make_public(api, "destination").status == 200
    deleted = api.post(f"{DATASETS}/delete", {"path": "destination"})
    assert deleted.status == 200
    restored = api.post(f"{DATASETS}/trash/{deleted.json()['id']}/restore", {"to": "restored"})
    assert restored.status == 200, restored.body
    assert get(anon, f"{DATASETS}/info", path="restored").status == 200


def test_new_orgs_and_closed_legacy_orgs_do_not_get_implicit_grants(
    flock: S3Flock, writer: Writer
) -> None:
    writer.write("closed", table(0, 1))
    sql(flock, "UPDATE orgs SET open_datasets = false WHERE name = 'flock'")
    api = flock.client()
    assert get(flock.anonymous(), f"{DATASETS}/info", path="closed").status == 404
    assert make_public(api, "closed").status == 200
    assert api.post("/api/v1/orgs", {"name": "neworg"}).status == 201
    assert sql(flock, "SELECT open_datasets FROM orgs WHERE name = 'neworg'") == [(False,)]
    other = Writer(flock, org="neworg")
    other.write("new", table(0, 1))
    assert get(flock.anonymous(), "/api/v1/orgs/neworg/datasets/info", path="new").status == 404


@pytest.mark.parametrize("folder", [False, True])
@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("public_child", [False, True])
@pytest.mark.parametrize("child", ["child", "_versions/child/_versions/nested"])
def test_nested_visibility_survives_moves_and_restores(
    flock: S3Flock, writer: Writer, folder: bool, restore: bool, public_child: bool, child: str
) -> None:
    parent = "source/outer" if folder else "source"
    target = "dest/outer" if folder else "dest"
    writer.write(parent, table(0, 1))
    writer.write(f"{parent}/{child}", table(1, 1))
    api = flock.client()
    anon = flock.anonymous()
    assert make_public(api, f"{parent}/{child}" if public_child else parent).status == 200
    # Stale destination grants must never publish a private source or private descendant.
    for path in (target, f"{target}/{child}"):
        assert make_public(api, path).status == 200
    member = flock.add_user("nested@member.test").api
    if restore:
        deleted = member.post(f"{DATASETS}/delete", {"path": "source"})
        assert deleted.status == 200, deleted.body
        route = f"{DATASETS}/trash/{deleted.json()['id']}/restore"
        assert member.post(route, {"to": "dest"}).status == 403
        response = api.post(route, {"to": "dest"})
    else:
        response = member.post(f"{DATASETS}/rename", {"path": "source", "to": "dest"})
    assert response.status == 200, response.body
    for path, public in ((target, not public_child), (f"{target}/{child}", public_child)):
        assert get(member, f"{DATASETS}/rows", path=path).status == 200
        assert get(anon, f"{DATASETS}/rows", path=path).status == (200 if public else 404)


def test_obsolete_read_predicate_stays_closed_after_cutover(flock: S3Flock, writer: Writer) -> None:
    writer.write("existing", table(0, 1))
    writer.write("new", table(1, 1))
    # An already running old binary still executes this predicate before its next heartbeat.
    for path in ("existing", "new"):
        assert sql(
            flock,
            "SELECT open_datasets AND NOT EXISTS (SELECT FROM private_datasets "
            "WHERE org_pk = orgs.pk AND path = $1) FROM orgs WHERE name = 'flock'",
            path,
        ) == [(False,)]
    with pytest.raises(asyncpg.CheckViolationError):
        sql(flock, "UPDATE orgs SET open_datasets = true WHERE name = 'flock'")
    assert get(flock.anonymous(), f"{DATASETS}/rows", path="existing").status == 404
    assert get(flock.anonymous(), f"{DATASETS}/rows", path="new").status == 404


# ---------------------------------------------------------------------- project scopes (022)


def project(flock: S3Flock, name: str = "pretrain") -> int:
    """A project of the flock org; returns its pk."""
    made = flock.client().post("/api/v1/projects", {"entity": "flock", "name": name})
    assert made.status == 201, made.body
    return sql(flock, "SELECT pk FROM projects WHERE name = $1", name)[0][0]


def test_a_project_s_datasets_live_under_its_folder(flock: S3Flock, writer: Writer) -> None:
    api = flock.client()
    pk = project(flock, "pre train")  # a space, as wandb allows
    scoped = {"project": "pre train"}

    where = get(api, f"{DATASETS}/location", path="eval/mmlu", **scoped)
    assert where.status == 200, where.body
    assert where.json() == {
        "bucket": "flock-datasets",
        "key": f"-projects/{pk}/eval/mmlu",
        "uri": f"s3://flock-datasets/-projects/{pk}/eval/mmlu",
        "path": "eval/mmlu",
        "project": "pre train",
    }
    writer.write(f"-projects/{pk}/eval/mmlu", table(0, 3))
    writer.write("eval/mmlu", table(0, 5))  # the global one of the same name

    # Paths in answers are the project's own; the global root doesn't show -projects.
    root = get(api, f"{DATASETS}/at", **scoped).json()
    assert [f["path"] for f in root["folders"]] == ["eval"]
    listed = get(api, f"{DATASETS}/at", path="eval", **scoped).json()
    assert [(d["path"], d["version"]) for d in listed["datasets"]] == [("eval/mmlu", 1)]
    assert [f["name"] for f in get(api, f"{DATASETS}/at").json()["folders"]] == ["eval"]
    assert get(api, f"{DATASETS}/info", path="eval/mmlu", **scoped).json()["rows"] == 3
    assert get(api, f"{DATASETS}/info", path="eval/mmlu").json()["rows"] == 5
    tagged = api.request(
        "PUT", query(f"{DATASETS}/tags/v1", **scoped), body={"path": "eval/mmlu", "version": 1}
    )
    assert tagged.status == 200, tagged.body
    assert get(api, f"{DATASETS}/info", path="eval/mmlu", version="v1", **scoped).status == 200

    # -projects is Flock's in the global scope, and a project that doesn't exist is 404.
    assert get(api, f"{DATASETS}/at", path="-projects").status == 422
    assert get(api, f"{DATASETS}/info", path=f"-projects/{pk}/eval/mmlu").status == 422
    assert get(api, f"{DATASETS}/at", project="nope").status == 404
    # Never public (D165).
    assert api.request("PUT", query(f"{DATASETS}/public", path="eval/mmlu", **scoped)).status == 422


def test_the_proxy_writes_only_into_live_projects(
    flock: S3Flock, writer: Writer, wait_for: Callable[..., Any]
) -> None:
    pk = project(flock)
    proxy = boto3.client(
        "s3",
        endpoint_url=flock.proxy.url,
        aws_access_key_id=writer.options["aws_access_key_id"],
        aws_secret_access_key=writer.options["aws_secret_access_key"],
        region_name="us-east-1",
    )
    proxy.put_object(Bucket="flock-datasets", Key=f"-projects/{pk}/x.txt", Body=b"ok")
    for key in ("-projects/999999/x.txt", "-projects/notes.txt", "-projects/abc/x.txt"):
        with pytest.raises(Exception, match="AccessDenied"):
            proxy.put_object(Bucket="flock-datasets", Key=key, Body=b"no")
    # Reads and deletes still work, so what's there can be cleaned up.
    assert proxy.get_object(Bucket="flock-datasets", Key=f"-projects/{pk}/x.txt")["Body"].read()
    proxy.delete_object(Bucket="flock-datasets", Key=f"-projects/{pk}/x.txt")
    assert keys(flock, upstream_name(flock), "-projects/") == []

    # Once the project is deleted, writes there stop.
    # The proxy drops its cached projects on a NOTIFY, which can land after the 204.
    assert flock.client().delete("/api/v1/projects/flock/pretrain", force="true").status == 204

    def refused() -> bool:
        try:
            proxy.put_object(Bucket="flock-datasets", Key=f"-projects/{pk}/y.txt", Body=b"late")
        except ClientError as error:
            assert error.response["Error"]["Code"] == "AccessDenied"
            return True
        return False

    wait_for(refused, timeout=10.0)


def test_moving_datasets_between_scopes(flock: S3Flock, writer: Writer) -> None:
    api = flock.client()
    pk = project(flock)
    bucket = upstream_name(flock)
    writer.write(f"-projects/{pk}/scratch/mmlu", table(0, 3))
    writer.write("eval/arc", table(0, 2))
    made = api.request("PUT", query(f"{DATASETS}/public", path="eval/arc"))
    assert made.status == 200, made.body

    # Promote: project to global, arriving private (D155).
    up = api.post(
        query(f"{DATASETS}/move", project="pretrain"),
        {"paths": ["scratch/mmlu"], "to": "eval", "to_project": None},
    )
    assert up.status == 200, up.body
    assert up.json()["results"][0] | {"error": None} == {
        "path": "scratch/mmlu",
        "to": "eval/mmlu",
        "project": None,
        "moved": True,
        "error": None,
        "taken": False,
    }
    assert keys(flock, bucket, f"-projects/{pk}/scratch/") == []
    assert get(api, f"{DATASETS}/info", path="eval/mmlu").json()["rows"] == 3
    assert get(api, f"{DATASETS}/info", path="eval/mmlu").json()["public"] is False

    # Into a project: the public grant doesn't follow (D165).
    down = api.post(
        f"{DATASETS}/rename", {"path": "eval/arc", "to": "eval/arc", "to_project": "pretrain"}
    )
    assert down.status == 200, down.body
    assert down.json() == {"path": "eval/arc", "project": "pretrain"}
    assert get(api, f"{DATASETS}/info", path="eval/arc", project="pretrain").json()["rows"] == 2
    assert sql(flock, "SELECT path FROM public_datasets") == []
    assert keys(flock, bucket, "eval/arc/") == []

    # A taken target in the other scope.
    writer.write("eval/arc", table(0, 1))
    taken = api.post(
        query(f"{DATASETS}/rename", project="pretrain"),
        {"path": "eval/arc", "to": "eval/arc", "to_project": None},
    )
    assert taken.status == 409 and taken.json()["taken"] is True
    assert taken.json()["error"] == "Something already exists at eval/arc."


def test_a_project_s_trash_and_purge(flock: S3Flock, writer: Writer) -> None:
    api = flock.client()
    pk = project(flock)
    bucket = upstream_name(flock)
    writer.write(f"-projects/{pk}/a", table(0, 3))
    writer.write(f"-projects/{pk}/b", table(0, 3))

    deleted = api.post(query(f"{DATASETS}/delete", project="pretrain"), {"path": "a"})
    assert deleted.status == 200, deleted.body
    entry = deleted.json()
    assert (entry["path"], entry["project"]) == ("a", "pretrain")
    listed = api.get(f"{DATASETS}/trash").json()["entries"]
    assert [(e["path"], e["project"]) for e in listed] == [("a", "pretrain")]
    restored = api.post(f"{DATASETS}/trash/{entry['id']}/restore", {})
    assert restored.status == 200 and restored.json() == {"path": "a", "project": "pretrain"}
    assert keys(flock, bucket, f"-projects/{pk}/a/_versions/")

    storage = api.get("/api/v1/projects/flock/pretrain/storage").json()
    assert storage["datasets"] == 2 and storage["models"] == 0 and storage["bytes"] > 0
    items = storage["items"]
    assert [(i["kind"], i["path"]) for i in items] == [("dataset", "a"), ("dataset", "b")]
    assert all(i["bytes"] > 0 for i in items) and sum(i["bytes"] for i in items) == storage["bytes"]

    # Deleting the project deletes its datasets, and its trash, for good (D167).
    trashed = api.post(query(f"{DATASETS}/delete", project="pretrain"), {"path": "b"}).json()
    assert api.delete("/api/v1/projects/flock/pretrain", force="true").status == 204
    flock.call(flock.store.flush())
    assert keys(flock, bucket, f"-projects/{pk}/") == []
    assert sql(flock, "SELECT pk FROM dataset_trash") == []
    org_pk = flock.call(flock.store.org("flock")).pk
    assert keys(flock, datasets(flock).trash, f"{org_pk:05d}/{trashed['id']}/") == []
