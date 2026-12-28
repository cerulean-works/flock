"""Run files in the org's managed bucket ``flock-runs`` (051)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from botocore.exceptions import ClientError

from app.api.src.core.errors import Invalid
from tests.app.utils import history_rows
from tests.s3.conftest import S3Env, code, make_env

if TYPE_CHECKING:
    from tests.app.conftest import Flocks
    from tests.conftest import S3Server

FILES = "/api/v1/projects/flock/p/runs/r1/files"
BUCKET = "/api/v1/orgs/flock/buckets/flock-runs"


def test_run_files_live_in_the_bucket(make_flock: Flocks, s3_server: S3Server) -> None:
    flock = make_flock.s3(s3_server)
    store = flock.store
    api = flock.client()
    api.create_run("p", "r1")
    api.stream("p", "r1", history_rows(2, loss=float), complete=0)
    run = flock.call(store.get_run("flock", "p", "r1"))
    flock.call(store.save_file(run, "media/table.json", b'{"a": 1}'))
    flock.call(store.save_file(run, "wandb-metadata.json", b'{"gpu": "H100", "gpu_count": 2}'))

    assert flock.run_files(run.pk) == ["media/table.json", "wandb-metadata.json"]
    got = api.get(f"{FILES}/media/table.json")
    assert (got.status, got.body) == (200, b'{"a": 1}')
    assert got.headers["content-type"].startswith("application/json")
    assert api.get(f"{FILES}/missing.txt").status == 404
    assert api.get("/api/v1/projects/flock/p/runs/r1").json()["gpu_type"] == "H100"

    assert api.delete("/api/v1/projects/flock/p/runs/r1").status == 204
    assert flock.run_files(run.pk) == []


def test_members_read_run_files_but_dont_change_them(
    make_flock: Flocks, s3_server: S3Server
) -> None:
    env: S3Env = make_env(make_flock, s3_server)
    flock = env.flock
    flock.client().create_run("p", "r1")
    run = flock.call(flock.store.get_run("flock", "p", "r1"))
    flock.call(flock.store.save_file(run, "config.yaml", b"lr: 0.1\n"))
    key = f"{run.pk}/config.yaml"

    s3 = env.s3(env.key("alice"))
    assert s3.get_object(Bucket="flock-runs", Key=key)["Body"].read() == b"lr: 0.1\n"
    for change in (
        lambda: s3.put_object(Bucket="flock-runs", Key=key, Body=b"mine"),
        lambda: s3.put_object(Bucket="flock-runs", Key="new", Body=b"mine"),
        lambda: s3.delete_object(Bucket="flock-runs", Key=key),
    ):
        with pytest.raises(ClientError) as raised:
            change()
        assert code(raised.value) == "AccessDenied"
    api = env.api("alice")
    assert api.post(f"{BUCKET}/objects/delete", {"keys": [key], "prefixes": []}).status == 403
    assert api.post(f"{BUCKET}/folders", {"prefix": "x/"}).status == 403
    for method in ("put", "multipart", "abort", "complete"):
        body = {"method": method, "key": key, "size": 1, "upload_id": "x"}
        assert api.post(f"{BUCKET}/presign", body).status == 403
    assert api.post(f"{BUCKET}/presign", {"method": "get", "key": key}).status == 200
    assert env.api("admin").delete(BUCKET).status == 409
    assert flock.run_files(run.pk) == ["config.yaml"]


def test_a_refused_read_releases_its_s3_response(make_flock: Flocks, s3_server: S3Server) -> None:
    """A file over ``read_file``'s limit is refused before it's read (025, D185), and the S3
    response is let go: more refusals than the upstream pool has connections still leave room
    for a read."""
    flock = make_flock.s3(s3_server)
    store = flock.store
    flock.client().create_run("p", "r1")
    run = flock.call(store.get_run("flock", "p", "r1"))
    flock.call(store.save_file(run, "predictions/t.jsonl", b"x" * 100))

    for _ in range(70):  # the upstream pool holds 64
        with pytest.raises(Invalid, match="more than the 99 bytes"):
            flock.call(store.read_file(run, "predictions/t.jsonl", max_bytes=99))
    assert flock.call(store.read_file(run, "predictions/t.jsonl", max_bytes=100)) == b"x" * 100
