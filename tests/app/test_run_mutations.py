from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

import pytest

from app.api.src.api.dashboard import Snapshot
from app.api.src.api.runs import RunSelection
from app.api.src.core.errors import BadGateway
from tests.app.utils import history_rows, system_samples

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.app.conftest import Client, EventStream, Flocks, FlockServer


RUNS = "/api/v1/projects/flock/p/runs"


def table(api: Client, project: str = "p", columns: str = "tags,group,notes,display_name") -> dict:
    data = api.runs(project, columns=columns, sort="name")
    return {
        name: dict(zip(data["columns"], row))
        for name, *row in zip(data["ids"], *data["data"].values())
    }


# ---------------------------------------------------------------------- edits


def test_patch_sets_and_clears_attributes(
    make_flock: Flocks, events: Callable[..., EventStream]
) -> None:
    server = make_flock()
    api = server.client()
    api.create_run("p", "r1", tags=["a"])
    live = events("p", "r1", client=api)
    live.next_of("hello")

    edit = {"display_name": "nice", "notes": "hello", "tags": ["x", "y"], "group": "g"}
    detail = api.patch(f"{RUNS}/r1", edit).json()
    assert {key: detail[key] for key in edit} == edit
    assert live.next_of("run")["attributes"] == edit
    assert api.runs("p", filter={"group": "g", "tags": "y"})["ids"] == ["r1"]  # filterable now

    detail = api.patch(f"{RUNS}/r1", {"notes": None}).json()
    assert (detail["notes"], detail["group"]) == (None, "g")  # cleared; others unchanged
    assert api.runs("p", filter={"notes": {"$exists": True}})["total"] == 0
    assert api.patch(f"{RUNS}/r1", {"name": "renamed"}).status == 422  # run ids never change
    assert api.patch(f"{RUNS}/ghost", {"notes": "x"}).status == 404

    server.stop()
    restarted = make_flock(reuse=server).client()
    assert table(restarted)["r1"] == {
        "tags": ["x", "y"],
        "group": "g",
        "notes": None,
        "display_name": "nice",
    }


def test_bulk_update_by_filter(api: Client) -> None:
    for i in range(4):
        api.create_run("p", f"r{i}", config={"i": i}, tags=["base", "keep"])
    body = {
        "filter": {"config.i": {"$gte": 2}},
        "set": {"group": "big"},
        "add_tags": ["large"],
        "remove_tags": ["base"],
    }
    resp = api.post(f"{RUNS}/update", body).json()
    assert sorted(resp["ids"]) == ["r2", "r3"]
    rows = table(api, columns="tags,group")
    assert rows["r0"] == {"tags": ["base", "keep"], "group": None}
    assert rows["r3"] == {"tags": ["keep", "large"], "group": "big"}

    dry = api.post(f"{RUNS}/update", {"all": True, "add_tags": ["z"], "dry_run": True}).json()
    assert (dry["count"], dry["dry_run"]) == (4, True)
    assert "z" not in table(api, columns="tags")["r0"]["tags"]
    assert api.post(f"{RUNS}/update", {"add_tags": ["z"]}).status == 400  # selects nothing
    missing = api.post(f"{RUNS}/update", {"runs": ["r0", "nope"], "add_tags": ["z"]})
    assert missing.status == 404
    assert missing.json()["ids"] == ["nope"]
    assert api.post(f"{RUNS}/update", {"all": True, "set": {"state": "x"}}).status == 422


# ---------------------------------------------------------------------- deletes


def test_delete_runs(make_flock: Flocks, events: Callable[..., EventStream]) -> None:
    server = make_flock()
    store = server.store
    api = server.client()
    for i in range(5):
        api.create_run("p", f"r{i}", config={"i": i})
        api.stream(
            "p",
            f"r{i}",
            history_rows(5, only0=float) if i == 0 else history_rows(5, loss=float),
            events=system_samples(2, {"system.cpu": float}),
            complete=None if i == 4 else 0,  # r4 is still running
        )
    r0 = server.call(store.get_run("flock", "p", "r0"))
    pk0 = r0.pk
    server.call(store.save_file(r0, "config.yaml", b"x"))
    server.call(store.flush())
    assert api.workspace()["metrics"] == ["loss", "only0"]
    live = events("p", "r1", client=api)
    live.next_of("hello")

    assert api.delete(f"{RUNS}/r0").status == 204
    assert live.next_of("deleted") == {"runs": ["r0"]}
    assert server.run_files(pk0) == []
    assert api.workspace()["metrics"] == ["loss"]  # no run logs only0 any more

    refused = api.post(f"{RUNS}/delete", {"filter": {"config.i": {"$gte": 3}}})
    assert refused.status == 409
    assert refused.json()["ids"] == ["r4"]
    dry = api.post(f"{RUNS}/delete", {"filter": {"config.i": {"$gte": 3}}, "dry_run": True})
    assert sorted(dry.json()["ids"]) == ["r3", "r4"]
    deleted = api.post(f"{RUNS}/delete", {"filter": {"config.i": {"$gte": 3}}, "force": True})
    assert sorted(deleted.json()["ids"]) == ["r3", "r4"]
    assert api.post(f"{RUNS}/delete", {}).status == 400

    def check(client: Client) -> None:
        assert client.runs("p", sort="config.i")["ids"] == ["r1", "r2"]
        assert client.runs("p")["ids"] == ["r2", "r1"]  # newest first
        assert client.runs("p", filter={"config.i": {"$gt": 1}})["ids"] == ["r2"]
        snapshot = client.workspace(system="true")
        assert [r["id"] for r in snapshot["runs"]] == ["r2", "r1"]
        assert snapshot["curves"][("r1", "loss")] == ([0, 1, 2, 3, 4], [0.0, 1.0, 2.0, 3.0, 4.0])
        assert snapshot["system_metrics"] == ["system.cpu"]
        project = client.get("/api/v1/projects/flock/p").json()
        assert (project["run_count"], project["active_run_count"]) == (2, 0)

    check(api)
    server.call(store.flush())  # the purge
    alive = server.call(store.db.fetch("SELECT name FROM runs ORDER BY name"))
    assert [name for (name,) in alive] == ["r1", "r2"]
    server.stop()
    check(make_flock(reuse=server).client())


def test_delete_while_reading(make_flock: Flocks) -> None:
    server = make_flock()
    store = server.store
    api = server.client()
    for i in range(10):
        api.create_run("p", f"r{i}")
        api.stream("p", f"r{i}", history_rows(50, loss=float), complete=0)
    server.call(store.flush())

    async def race() -> None:
        project = await store.project("flock", "p")
        assert project is not None
        runs = (await RunSelection(sort="created_at").select(store, project))[0]
        reads = [
            asyncio.ensure_future(store.histories(runs, ["loss"])),
            asyncio.ensure_future(
                Snapshot.build(store, project, RunSelection(sort="-created_at"), 0, 100, 500)
            ),
        ]
        await asyncio.sleep(0)  # both are now waiting on the database
        await store.delete_runs(project, runs[::2])
        await asyncio.gather(*reads)

    server.call(race())
    assert [r["id"] for r in api.workspace()["runs"]] == ["r9", "r7", "r5", "r3", "r1"]


def test_files_of_a_deleted_run_go_once_the_s3_server_answers(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch, wait_for: Callable[..., Any]
) -> None:
    """The run is deleted all the same, and its files stay queued (D325), over a restart too."""
    server = make_flock()
    store = server.store
    api = server.client()
    api.create_run("p", "r1")
    run = server.call(store.get_run("flock", "p", "r1"))
    server.call(store.save_file(run, "config.yaml", b"x"))

    async def down(*_: object) -> None:
        raise BadGateway("the S3 server couldn't be reached")

    monkeypatch.setattr(store.files, "delete", down)
    api.stream("p", "r1", complete=0)
    assert api.delete(f"{RUNS}/r1").status == 204
    assert api.get(f"{RUNS}/r1").status == 404
    assert server.run_files(run.pk) == ["config.yaml"]
    server.stop()

    restarted = make_flock(reuse=server)
    restarted.call(restarted.store.flush())
    wait_for(lambda: not restarted.run_files(run.pk))


# ---------------------------------------------------------------------- moves


def test_move_runs(make_flock: Flocks, events: Callable[..., EventStream]) -> None:
    server = make_flock()
    store = server.store
    api = server.client()
    api.create_run("src", "a", config={"k": 1})
    api.stream("src", "a", history_rows(3, a_only=float), summary={"acc": 0.5}, complete=0)
    api.create_run("dst", "x")
    api.stream("dst", "x", history_rows(2, loss=float), complete=0)
    api.create_run("src", "b")
    api.stream("src", "b", history_rows(3, loss=float), events=system_samples(2, {"cpu": float}))
    api.stream("src", "b", complete=0)
    api.create_run("src", "live")  # still running
    server.call(
        store.save_file(server.call(store.get_run("flock", "src", "a")), "config.yaml", b"k: 1\n")
    )
    server.call(store.flush())
    source_events = events("src", "a", client=api)
    target_events = events("dst", "x", client=api)
    source_events.next_of("hello")
    target_events.next_of("hello")
    base = "/api/v1/projects/flock/src/runs"

    refused = api.post(f"{base}/move", {"runs": ["a", "live"], "to": "dst"})
    assert refused.status == 409
    assert refused.json()["ids"] == ["live"]
    missing = api.post(f"{base}/move", {"runs": ["a"], "to": "nowhere"})
    assert missing.status == 404
    moved = api.post(f"{base}/move", {"runs": ["a", "b"], "to": "dst"}).json()
    assert moved["ids"] == ["a", "b"]
    assert source_events.next_of("deleted") == {"runs": ["a", "b"], "moved_to": "dst"}
    assert {target_events.next_of("created")["run"] for _ in range(2)} == {"a", "b"}

    def check(client: Client) -> None:
        assert client.runs("src")["ids"] == ["live"]
        assert client.runs("dst")["ids"] == ["b", "x", "a"]  # by creation time, newest first
        row = client.runs("dst", filter={"config.k": 1}, columns="summary.acc,state")
        assert (row["ids"], row["data"]) == (["a"], {"summary.acc": [0.5], "state": ["finished"]})
        assert client.run_history("dst", "a", keys="a_only")["a_only"]["y"] == [0.0, 1.0, 2.0]
        assert client.run_history("dst", "b", stream="system", keys="cpu")["cpu"]["y"] == [0, 1]
        files = client.get("/api/v1/projects/flock/dst/runs/a/files").json()["files"]
        assert [f["name"] for f in files] == ["config.yaml"]
        assert client.workspace("src")["metrics"] == []
        assert client.workspace("dst")["metrics"] == ["a_only", "loss"]
        assert client.get("/api/v1/projects/flock/src/runs/a").status == 404

    check(api)
    clash = api.post(f"{base}/move", {"runs": ["live"], "to": "dst"})  # active, so refused
    assert clash.status == 409
    api.create_run("src", "x")
    api.stream("src", "x", complete=0)
    collision = api.post(f"{base}/move", {"runs": ["x"], "to": "dst"})
    assert collision.status == 409
    assert collision.json()["ids"] == ["x"]
    created = api.post(f"{base}/move", {"runs": ["x"], "to": "fresh", "create": True})
    assert created.json()["ids"] == ["x"]
    assert api.delete("/api/v1/projects/flock/fresh/runs/x").status == 204

    server.stop()
    check(make_flock(reuse=server).client())


# ---------------------------------------------------------------------- imports


def test_import_adds_a_finished_run_with_its_own_times(flock: FlockServer, api: Client) -> None:
    alice = flock.add_user("alice@lab.test")
    api.create_run("p", "r1")
    body = {
        "name": "nest1",
        "created_at": 1_766_000_000.0,
        "heartbeat_at": 1_766_003_600.0,
        "config": {"run_name": "w2-200m-s0"},
        "summary": {"train/loss": 2.5},
        "display_name": "",
        "tags": ["backfilled", "backfilled"],
        "history": [
            {"_step": 1, "train/loss": 3.0, "val/loss": 2.9},
            {"_step": 2, "train/loss": 2.5, "val/loss": None},
        ],
        "gpu_type": "H200",
        "gpu_count": 8,
    }
    resp = alice.api.post(f"{RUNS}/import", body)
    assert resp.status == 201, resp.body
    run = resp.json()
    assert (run["state"], run["tags"], run["owner"]) == ("finished", ["backfilled"], alice.id)
    assert run["display_name"] is None  # shown by its id, as a run with no name
    assert run["config"] == {"run_name": "w2-200m-s0"}
    assert (run["runtime"], run["gpu_hours"]) == (3600, 8)
    assert (run["gpu_type"], run["history_line_count"]) == ("H200", 2)
    assert "train/loss" in run["history_keys"]

    # Each metric's last value: a null in a later row is not a value.
    assert (run["summary"]["train/loss"], run["summary"]["val/loss"]) == (2.5, 2.9)

    assert alice.api.post(f"{RUNS}/import", body).status == 409  # ids stay unique
    refused = [
        {"state": "running"},
        {"heartbeat_at": body["created_at"] - 1},
        {"heartbeat_at": time.time() + 86_400},
        {"gpu_count": None},
        {"history": [{"train/loss": 3.0}]},
        {"history": [{"_step": 2}, {"_step": 1}]},
        {"history": [{"_step": True}]},
        {"tags": ["a\x00b"]},
        {"config": {"opt": {"l\x00r": 1}}},
    ]
    for change in refused:
        assert alice.api.post(f"{RUNS}/import", body | {"name": "x"} | change).status == 422
    # Past 64 bits: sent as text, since the test client writes JSON with orjson.
    big = json.dumps(body | {"name": "x", "config": {"seed": 2**64}}).encode()
    assert alice.api.post(f"{RUNS}/import", big).status == 422
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    outsider = flock.add_user("o@x.io", org="lab")
    assert outsider.api.post(f"{RUNS}/import", body | {"name": "y"}).status == 404


def test_import_keeps_what_a_logged_run_keeps(api: Client) -> None:
    api.create_run("p", "r1")
    row = '{"_step": 1, "train/loss": NaN}'  # what the SDK writes for a diverged loss
    body = (
        '{"name": "cpu", "created_at": 1766000000, "heartbeat_at": 1766000060,'
        f' "gpu_count": 0, "history": [{row}]}}'
    )
    resp = api.post(f"{RUNS}/import", body.encode())
    assert resp.status == 201, resp.body
    run = resp.json()
    assert (run["gpu_count"], run["gpu_hours"]) == (0, 0)  # no GPU, not unknown ones
    assert "train/loss" in run["history_keys"]  # kept, not turned into a null
