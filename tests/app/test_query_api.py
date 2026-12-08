from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import orjson
import pytest

from tests.app.utils import history_rows

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from tests.app.conftest import Client, Flocks, FlockServer


# ---------------------------------------------------------------------- protocol


def test_upsert_creates_then_updates(api: Client) -> None:
    first = api.create_run("p", "r1", config={"lr": 0.1}, tags=["a"])
    assert first["inserted"] is True
    assert first["bucket"]["name"] == "r1"
    assert first["bucket"]["project"]["name"] == "p"
    assert first["bucket"]["project"]["entity"]["name"] == "flock"
    assert first["bucket"]["displayName"].endswith("-1")  # generated adjective-noun-N
    second = api.create_run("p", "r1", config={"lr": 0.2, "bs": 8}, display_name="renamed")
    assert second["inserted"] is False
    assert second["bucket"]["displayName"] == "renamed"
    assert json.loads(second["bucket"]["config"]) == {"lr": {"value": 0.2}, "bs": {"value": 8}}
    row = api.runs("p", columns=["config.*", "tags", "display_name"])["data"]
    assert row == {
        "config.bs": [8],
        "config.lr": [0.2],
        "tags": [["a"]],
        "display_name": ["renamed"],
    }


def test_file_stream_retries_do_not_duplicate_history(api: Client) -> None:
    api.create_run("p", "r1")
    batch = history_rows(10, loss=lambda s: 1 / (s + 1))
    api.stream("p", "r1", batch[:6])
    api.stream("p", "r1", batch[4:], offset=4)  # overlapping retry
    api.stream("p", "r1", batch[4:], offset=4)
    curve = api.get("/api/v1/projects/flock/p/runs/r1/history", keys="loss").json()["series"]
    assert curve["loss"]["x"] == list(range(10))


def test_non_finite_values_and_bad_lines(api: Client) -> None:
    api.create_run("p", "r1")
    history = [
        '{"_step": 0, "loss": NaN}',
        '{"_step": 1, "loss": Infinity}',
        "{not json",
        '{"_step": 3, "loss": 0.5, "nested": {"a": {"b": 2}}, "img": {"_type": "image-file"}}',
    ]
    api.stream("p", "r1", history)
    series = api.get("/api/v1/projects/flock/p/runs/r1/history").json()["series"]
    assert series["loss"] == {"x": [0, 1, 3], "y": [None, None, 0.5]}
    assert series["nested.a.b"] == {"x": [3], "y": [2.0]}
    assert "img" not in series


def test_summary_replaces_previous_summary(api: Client) -> None:
    api.create_run("p", "r1")
    api.stream("p", "r1", summary={"loss": 1.0, "gone": 5, "nested": {"x": 1}})
    api.stream("p", "r1", summary={"loss": 0.5, "nested": {"y": 2}})
    data = api.runs("p", columns=["summary.*"])["data"]
    assert data == {"summary.loss": [0.5], "summary.nested.y": [2]}


def test_run_states(api: Client) -> None:
    for name in ("ok", "bad", "pre"):
        api.create_run("p", name)
    api.stream("p", "ok", complete=0)
    api.stream("p", "bad", complete=137)
    api.stream("p", "pre", preempting=True)
    data = api.runs("p", columns=["state", "exitcode"], sort=["name"])
    assert data["ids"] == ["bad", "ok", "pre"]
    assert data["data"] == {
        "state": ["failed", "finished", "preempting"],
        "exitcode": [137, 0, None],
    }


def test_resume_status_reports_tail(api: Client) -> None:
    api.create_run("p", "r1", config={"lr": 0.1})
    api.stream("p", "r1", history_rows(3, loss=float), summary={"loss": 2.0})
    query = """
    query RunResumeStatus($project: String, $entity: String, $name: String!) {
      model(name: $project, entityName: $entity) {
        bucket(name: $name, missingOk: true) {
          historyLineCount historyTail summaryMetrics config wandbConfig(keys: ["t"])
        }
      }
    }"""
    bucket = api.graphql(query, {"project": "p", "name": "r1"}).json()["data"]["model"]["bucket"]
    assert bucket["historyLineCount"] == 3
    (last,) = json.loads(bucket["historyTail"])
    assert json.loads(last)["_step"] == 2
    assert json.loads(bucket["summaryMetrics"]) == {"loss": 2.0}
    missing = api.graphql(query, {"project": "p", "name": "nope"}).json()["data"]["model"]
    assert missing["bucket"] is None
    assert api.graphql(query, {"project": "zz", "name": "r1"}).json()["data"]["model"] is None


def test_unknown_operations_and_bad_requests(api: Client, flock: FlockServer) -> None:
    body = api.graphql("query Mystery { mystery { id } }").json()
    assert body["data"] is None and "Mystery" in body["errors"][0]["message"]
    # Operations are recognised by their root field when no name is sent.
    viewer = api.graphql("{ viewer { entity } }").json()
    assert viewer["data"]["viewer"]["entity"] == "flock"
    assert api.post("/graphql", b"not json").status == 400
    assert api.post("/sdk/otel/v1/metrics", b"\x00\x01").status == 200
    api.create_run("p", "r1")
    bad_upload = api.request(
        "PUT", "/storage/flock/p/r1/config.yaml", params={"sig": "x"}, body=b"a"
    )
    assert bad_upload.status == 403


def test_uploads_use_signed_urls(api: Client) -> None:
    api.create_run("p", "r1")
    query = """
    mutation CreateRunFiles($entity: String!, $project: String!, $run: String!, $files: [String!]!) {
      createRunFiles(input: {entityName: $entity, projectName: $project, runName: $run, files: $files}) {
        runID uploadHeaders files { name uploadUrl }
      }
    }"""
    files = ["config.yaml", "media/images/a.png", "../escape.txt"]
    resp = api.graphql(query, {"entity": "flock", "project": "p", "run": "r1", "files": files})
    assert "invalid file name" in resp.json()["errors"][0]["message"]
    resp = api.graphql(query, {"entity": "flock", "project": "p", "run": "r1", "files": files[:2]})
    urls = {f["name"]: f["uploadUrl"] for f in resp.json()["data"]["createRunFiles"]["files"]}
    path = urls["media/images/a.png"].split(str(api.port), 1)[1]
    assert api.request("PUT", path, body=b"\x89PNG").status == 200
    listing = api.get("/api/v1/projects/flock/p/runs/r1/files").json()["files"]
    assert [f["name"] for f in listing] == ["media/images/a.png"]
    assert api.get("/api/v1/projects/flock/p/runs/r1/files/media/images/a.png").body == b"\x89PNG"


def test_unnamed_projects_and_public_upload_urls(make_flock: Flocks) -> None:
    server = make_flock(
        web_url="https://dashboard.example.com/",
        api_public_url="https://api.example.com/",
    )
    api = server.client()
    created = api.create_run(None, "r1")
    assert created["bucket"]["project"]["name"] == "uncategorized"
    upload = api.graphql(
        """mutation CreateRunFiles($run: String!, $files: [String!]!) {
          createRunFiles(input: {runName: $run, files: $files}) {
            files { name uploadUrl }
          }
        }""",
        {"run": "r1", "files": ["config.yaml"]},
    ).json()["data"]["createRunFiles"]["files"][0]["uploadUrl"]
    assert upload.startswith("https://api.example.com/storage/flock/uncategorized/r1/")
    parsed = urlsplit(upload)
    assert api.request("PUT", f"{parsed.path}?{parsed.query}", body=b"lr: 0.1").status == 200
    state = api.graphql(
        "query RunState($run: String!) { project { run { state } } }", {"run": "r1"}
    ).json()
    assert "errors" not in state, state


def test_stale_runs_are_marked_crashed_and_revive(
    make_flock: Flocks, wait_for: Callable[..., Any]
) -> None:
    server = make_flock(crash_timeout=0.3)
    api = server.client()
    api.create_run("p", "r1")
    api.stream("p", "r1", history_rows(2, loss=float))
    wait_for(lambda: api.runs("p", columns=["state"])["data"]["state"] == ["crashed"])
    api.stream("p", "r1", history_rows(1, start=2, loss=float), offset=2)  # client came back
    assert api.runs("p", columns=["state"])["data"]["state"] == ["running"]


def chunk_counts(server: FlockServer, name: str) -> dict[str, int]:
    """How many chunks each history metric of run ``name`` (project ``p``) is stored in."""
    records = server.call(
        server.store.db.fetch(
            "SELECT key, count(*) FROM series_chunks c JOIN runs r ON r.pk = c.run_pk "
            "WHERE r.name = $1 AND c.stream = 'history' GROUP BY key",
            name,
        )
    )
    return dict(records)


def test_finished_runs_are_compacted_into_one_chunk_per_metric(make_flock: Flocks) -> None:
    server = make_flock()
    api = server.client()
    expected = {}
    for i in range(5):
        name = f"r{i}"
        api.create_run("p", name)
        history = history_rows(40, loss=lambda s, i=i: i + s / 100, acc=lambda s: s / 40)
        api.stream("p", name, history[:20])
        api.stream("p", name, history[20:], offset=20, complete=0)
        expected[name] = [i + s / 100 for s in range(40)]
    server.call(server.store.flush())
    assert set(chunk_counts(server, "r0").values()) == {1}
    data = api.get("/api/v1/projects/flock/p/history", keys="loss,acc").json()["runs"]
    assert {r["id"]: r["series"]["loss"]["y"] for r in data} == pytest.approx(expected)

    server.stop()
    restarted = make_flock(reuse=server)
    data = restarted.client().get("/api/v1/projects/flock/p/history", keys="loss").json()["runs"]
    assert {r["id"]: r["series"]["loss"]["y"] for r in data} == pytest.approx(expected)


def test_active_runs_compact_once_they_have_many_chunks(api: Client, flock: FlockServer) -> None:
    api.create_run("p", "r1")
    api.create_run("p", "few")
    every = flock.store.COMPACT_AFTER
    for start in range(every):
        api.stream("p", "r1", history_rows(1, start=start, loss=float), offset=start)
    for start in range(2):
        api.stream("p", "few", history_rows(1, start=start, loss=float), offset=start)
    flock.call(flock.store.flush())
    assert chunk_counts(flock, "r1")["loss"] == 1
    assert chunk_counts(flock, "few")["loss"] == 2  # one per request, until there are many
    api.stream("p", "r1", history_rows(2, start=every, loss=float), offset=every)
    series = api.get("/api/v1/projects/flock/p/runs/r1/history", keys="loss").json()["series"]
    assert series["loss"]["y"] == [float(s) for s in range(every + 2)]


def test_resumed_compacted_run_appends(api: Client, flock: FlockServer) -> None:
    api.create_run("p", "r1")
    api.stream("p", "r1", history_rows(5, loss=float), complete=0)
    flock.call(flock.store.flush())  # compacted into one chunk per metric
    api.stream("p", "r1", history_rows(3, start=5, loss=float), offset=5)
    series = api.get("/api/v1/projects/flock/p/runs/r1/history", keys="loss").json()["series"]
    assert series["loss"]["x"] == list(range(8))
    assert api.runs("p", columns=["state"])["data"]["state"] == ["running"]


def test_resumed_uncompacted_run_does_not_duplicate_history(
    api: Client, flock: FlockServer
) -> None:
    """A finished run whose chunks were never compacted (e.g. a server crash) resumes; the
    lines of the resuming request, and lines it resends, must not be applied twice."""
    api.create_run("p", "r1")
    api.stream("p", "r1", history_rows(5, loss=float), complete=0)
    api.stream("p", "r1", history_rows(5, start=3, loss=float), offset=3)  # resends 3 and 4
    series = api.get("/api/v1/projects/flock/p/runs/r1/history", keys="loss").json()["series"]
    assert series["loss"]["x"] == list(range(8))
    assert series["loss"]["y"] == [float(s) for s in range(8)]


# ---------------------------------------------------------------------- run table queries


@pytest.fixture
def table_api(api: Client) -> Client:
    """Six runs with mixed config/summary types, created oldest (r0) to newest (r5)."""
    specs = [
        ({"lr": 0.1, "opt": "adam", "amp": True}, {"loss": 0.9, "acc": 0.1}, ["base"]),
        ({"lr": 0.01, "opt": "sgd", "amp": False}, {"loss": 0.5, "acc": 0.5}, ["base", "v2"]),
        ({"lr": 0.001, "opt": "adamw"}, {"loss": 0.2, "acc": 0.7, "extra": "yes"}, ["v2"]),
        ({"lr": 0.001, "opt": "adam"}, {"loss": 0.4}, []),
        ({"opt": "lion", "layers": [1, 2]}, {"loss": float("nan")}, ["exp"]),
        ({"lr": 0.05, "opt": "sgd"}, {"acc": 0.9, "loss": "diverged"}, ["exp", "base"]),
    ]
    for i, (config, summary, tags) in enumerate(specs):
        api.create_run("t", f"r{i}", config=config, tags=tags)
        api.stream("t", f"r{i}", summary=summary, complete=0 if i % 2 == 0 else None)
    return api


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ({"config.lr": {"$lt": 0.01}}, ["r3", "r2"]),
        ({"config.lr": {"$gte": 0.01, "$lte": 0.05}}, ["r5", "r1"]),
        ({"config.opt": "adam"}, ["r3", "r0"]),
        ({"config.opt": {"$in": ["adam", "sgd"]}}, ["r5", "r3", "r1", "r0"]),
        ({"config.opt": {"$nin": ["adam", "sgd"]}}, ["r4", "r2"]),
        ({"config.opt": {"$regex": "^adam"}}, ["r3", "r2", "r0"]),
        ({"config.lr": {"$ne": 0.001}}, ["r5", "r4", "r1", "r0"]),  # missing counts as "not equal"
        ({"config.lr": {"$exists": False}}, ["r4"]),
        ({"config.amp": True}, ["r0"]),
        ({"config.amp": False}, ["r1"]),
        ({"config.layers": 2}, ["r4"]),  # list membership
        ({"tags": "base"}, ["r5", "r1", "r0"]),
        ({"tags": {"$in": ["v2", "exp"]}}, ["r5", "r4", "r2", "r1"]),
        ({"tags": []}, ["r3"]),
        ({"summary.loss": {"$lt": 0.5}}, ["r3", "r2"]),  # NaN and strings never compare
        ({"summary.loss": "diverged"}, ["r5"]),
        ({"summary_metrics.acc": {"$gt": 0.4}}, ["r5", "r2", "r1"]),
        ({"summary.extra": {"$exists": True}}, ["r2"]),
        ({"state": "running"}, ["r5", "r3", "r1"]),
        ({"$or": [{"summary.acc": {"$gt": 0.8}}, {"config.opt": "adamw"}]}, ["r5", "r2"]),
        ({"$and": [{"tags": "base"}, {"$not": {"config.opt": "sgd"}}]}, ["r0"]),
        ({"$nor": [{"tags": "base"}, {"tags": "exp"}]}, ["r3", "r2"]),
        ({"config.opt": {"$not": {"$in": ["adam", "sgd"]}}}, ["r4", "r2"]),
        ({"no.such.column": {"$gt": 1}}, []),
        ({"no.such.column": None}, ["r5", "r4", "r3", "r2", "r1", "r0"]),
        # A column no run has, beside clauses that bind values: the dropped ones' too.
        ({"$and": [{"config.opt": "adam"}, {"no.such.column": "x"}]}, []),
        ({"$and": [{"state": {"$nin": ["failed"]}}, {"no.such.column": "x"}]}, []),
        (
            {"$or": [{"config.opt": "lion"}, {"config.opt": "adam", "no.such.column": 1}]},
            ["r4"],
        ),
        # And one that matches every run, which drops the other side of an `$or`.
        (
            {"$or": [{"config.opt": "adam"}, {"no.such.column": None}]},
            ["r5", "r4", "r3", "r2", "r1", "r0"],
        ),
    ],
)
def test_filters(
    table_api: Client,
    expr: dict[str, Any],
    expected: list[str],
) -> None:
    data = table_api.runs("t", filter=expr, all_ids=True)
    assert data["all_ids"] == expected
    assert data["total"] == len(expected)


def test_filter_via_query_string(table_api: Client) -> None:
    resp = table_api.get(
        "/api/v1/projects/flock/t/runs", filter=json.dumps({"config.opt": "sgd"}), columns="name"
    )
    assert resp.json()["data"]["name"] == ["r5", "r1"]


@pytest.mark.parametrize(
    "bad",
    [
        {"$bogus": []},
        {"config.lr": {"$near": 1}},
        {"config.opt": {"$regex": "("}},
        {"config.opt": {"$regex": r"\bsgd"}},  # PostgreSQL reads \b differently (012)
        [1, 2],
    ],
)
def test_invalid_filters_are_rejected(
    table_api: Client,
    bad: dict[str, Any] | list[int],
) -> None:
    resp = table_api.post("/api/v1/projects/flock/t/runs/query", {"filter": bad})
    assert resp.status == 400
    assert "error" in resp.json()


def test_sorting(table_api: Client) -> None:
    by_lr = table_api.runs("t", sort="config.lr", columns=["config.lr"])
    assert by_lr["ids"] == ["r2", "r3", "r1", "r5", "r0", "r4"]  # missing last
    by_lr_desc = table_api.runs("t", sort="-config.lr")
    assert by_lr_desc["ids"] == ["r0", "r5", "r1", "r2", "r3", "r4"]
    by_opt = table_api.runs("t", sort=[{"key": "config.opt"}, {"key": "name", "desc": True}])
    assert by_opt["ids"] == ["r3", "r0", "r2", "r4", "r5", "r1"]
    mixed = table_api.runs("t", sort="summary.loss")
    assert mixed["ids"][:3] == ["r2", "r3", "r1"]
    assert table_api.runs("t")["ids"] == ["r5", "r4", "r3", "r2", "r1", "r0"]


def test_columns_and_paging(table_api: Client) -> None:
    page = table_api.runs("t", columns=["config.l*", "summary.loss", "nope"], limit=2, offset=1)
    assert page["total"] == 6
    assert page["ids"] == ["r4", "r3"]
    assert page["columns"] == ["config.layers", "config.lr", "summary.loss", "nope"]
    assert page["data"]["config.lr"] == [None, 0.001]
    assert page["data"]["config.layers"] == [[1, 2], None]
    assert page["data"]["summary.loss"][1] == 0.4 and page["data"]["summary.loss"][0] is None
    assert page["data"]["nope"] == [None, None]

    cols = table_api.get("/api/v1/projects/flock/t/columns", prefix="summary.").json()["columns"]
    kinds = {c["name"]: (c["type"], c["count"]) for c in cols}
    assert kinds["summary.loss"] == ("mixed", 6)
    assert kinds["summary.acc"] == ("number", 4)
    assert kinds["summary.extra"] == ("string", 1)
    found = table_api.get("/api/v1/projects/flock/t/columns", q="AMP").json()["columns"]
    assert [c["name"] for c in found] == ["config.amp"]


def test_run_values_count_each_value(api: Client) -> None:
    api.create_run("p", "r1", config={"opt": "adam", "lr": 0.1, "amp": True}, tags=["a", "b"])
    api.create_run("p", "r2", config={"opt": "adam", "lr": 0.2}, tags=["a"])
    api.create_run("p", "r3", config={"opt": "sgd", "lr": 0.1, "amp": False})
    url = "/api/v1/projects/flock/p/runs/values"
    found = api.get(url, keys="config.opt,tags,config.lr,config.amp,nope").json()["values"]
    assert found["config.opt"] == [{"value": "adam", "runs": 2}, {"value": "sgd", "runs": 1}]
    assert found["tags"] == [{"value": "a", "runs": 2}, {"value": "b", "runs": 1}]
    assert found["config.lr"] == [{"value": 0.1, "runs": 2}, {"value": 0.2, "runs": 1}]
    assert found["config.amp"] == [{"value": "false", "runs": 1}, {"value": "true", "runs": 1}]
    assert found["nope"] == []
    narrowed = api.get(url, keys="config.opt", filter='{"tags": "a"}').json()["values"]
    assert narrowed["config.opt"] == [{"value": "adam", "runs": 2}]


def test_long_strings_and_lists_are_kept_and_filtered(api: Client) -> None:
    """Values too long to index (0013) are stored, filtered and sorted like short ones."""
    long_text = "x" * 3000 + "".join(f"{i:04d}" for i in range(2000))  # 11 kB, varied
    long_list = [f"item-{i:04d}" for i in range(200)]
    api.create_run("p", "long", tags=long_list[:70])
    api.stream("p", "long", summary={"note": long_text, "items": long_list})
    api.create_run("p", "short", tags=["baseline"])
    api.stream("p", "short", summary={"note": "short", "items": ["item-0001"]})
    data = api.runs("p", columns=["summary.note", "summary.items"], sort="-summary.note")
    assert data["ids"] == ["long", "short"]
    assert data["data"]["summary.note"] == [long_text, "short"]
    assert data["data"]["summary.items"] == [long_list, ["item-0001"]]

    def ids(expr: dict) -> list[str]:
        return sorted(api.runs("p", filter=expr)["ids"])

    assert ids({"summary.note": long_text}) == ["long"]
    assert ids({"summary.note": {"$in": [long_text, "short"]}}) == ["long", "short"]
    assert ids({"summary.note": {"$gt": "w"}}) == ["long"]
    assert ids({"summary.note": {"$regex": "1999$"}}) == ["long"]
    assert ids({"summary.note": {"$contains": "0042"}}) == ["long"]
    assert ids({"summary.items": "item-0150"}) == ["long"]
    assert ids({"summary.items": "item-0001"}) == ["long", "short"]
    assert ids({"summary.items": {"$in": ["item-0199", "nope"]}}) == ["long"]
    assert ids({"summary.items": {"$nin": ["item-0001"]}}) == []
    assert ids({"tags": "item-0069"}) == ["long"]
    assert ids({"tags": {"$ne": "baseline"}}) == ["long"]


def test_not_found(api: Client) -> None:
    assert api.get("/api/v1/projects/flock/nope/runs").status == 404
    api.create_run("p", "r1")
    assert api.get("/api/v1/projects/flock/p/runs/nope").status == 404
    assert api.get("/api/v1/projects/flock/p/runs/r1/files/x.txt").status == 404


# ---------------------------------------------------------------------- curves


@pytest.fixture
def curves_api(api: Client) -> Client:
    for i in range(60):
        name = f"c{i:02d}"
        api.create_run("curves", name, config={"idx": i})
        history = history_rows(30, loss=lambda s, i=i: i + s / 100, epoch=lambda s: s // 10)
        api.stream("curves", name, history, complete=None if i >= 57 else 0)
    return api


def test_history_defaults_to_newest_50_runs(curves_api: Client) -> None:
    data = curves_api.get("/api/v1/projects/flock/curves/history", keys="loss").json()
    assert [r["id"] for r in data["runs"]] == [f"c{i:02d}" for i in range(59, 9, -1)]
    first = data["runs"][0]
    assert first["state"] == "running"
    assert first["series"]["loss"]["x"] == list(range(30))
    assert first["series"]["loss"]["y"] == pytest.approx([59 + s / 100 for s in range(30)])


def test_history_selection(curves_api: Client) -> None:
    base = "/api/v1/projects/flock/curves/history"
    running = curves_api.get(base, keys="loss", running="1").json()["runs"]
    assert [r["id"] for r in running] == ["c59", "c58", "c57"]
    explicit = curves_api.get(base, keys="loss,missing", runs="c03,c01,zzz").json()["runs"]
    assert [r["id"] for r in explicit] == ["c03", "c01"]
    assert set(explicit[0]["series"]) == {"loss"}
    filtered = curves_api.post(
        f"{base}/query",
        {"keys": ["loss"], "filter": {"config.idx": {"$lt": 5}}, "sort": "config.idx", "limit": 3},
    ).json()["runs"]
    assert [r["id"] for r in filtered] == ["c00", "c01", "c02"]
    assert curves_api.get(base).status == 422  # keys is required


def test_history_x_axis_and_downsampling(curves_api: Client) -> None:
    base = "/api/v1/projects/flock/curves/runs/c05/history"
    by_time = curves_api.get(base, keys="loss", x="_runtime").json()["series"]["loss"]
    assert by_time["x"] == pytest.approx([s * 0.1 for s in range(30)])
    sampled = curves_api.get(base, keys="loss", max_points=7).json()["series"]["loss"]
    assert len(sampled["x"]) == 7
    assert sampled["x"][0] == 0 and sampled["x"][-1] == 29
    assert sampled["y"][-1] == pytest.approx(5.29)
    by_epoch = curves_api.get(base, keys="loss", x="epoch").json()["series"]["loss"]
    assert by_epoch["x"][:11] == [0.0] * 10 + [1.0]
    assert all(not math.isnan(v) for v in by_epoch["y"])


def test_sampled_history_keeps_spikes_in_its_envelope(api: Client) -> None:
    # Steps grow unevenly; a spike, a dip and a NaN-only stretch fall between sampled points.
    n, spike, dip = 1000, 123, 777
    rows = []
    for i in range(n):
        loss = 100.0 if i == spike else -50.0 if i == dip else math.nan if i % 9 == 0 else 1.0
        rows.append({"_step": i * i, "loss": math.nan if 400 <= i < 560 else loss})
    api.create_run("p", "r")
    api.stream("p", "r", rows)
    sampled = api.run_history("p", "r", keys="loss", max_points=11)["loss"]
    expected = [round(k * (n - 1) / 10) for k in range(11)]
    assert sampled["x"] == [i * i for i in expected]  # the sampled points are unchanged
    assert spike not in expected and dip not in expected
    assert sampled["y"].count(100.0) == 0 and sampled["y"].count(-50.0) == 0
    lo, hi = sampled["lo"], sampled["hi"]
    assert len(lo) == len(hi) == 11
    # The spike shows at the sampled point nearest to it, the dip likewise.
    assert hi[1] == 100.0 and max(v for v in hi if v is not None) == 100.0
    assert lo[8] == -50.0 and min(v for v in lo if v is not None) == -50.0
    # NaNs are skipped; a point standing only for NaNs has a null envelope.
    assert lo[5] is None and hi[5] is None and sampled["y"][5] is None
    for k, y in enumerate(sampled["y"]):
        if y is not None:
            assert lo[k] <= y <= hi[k]
    # Everything sent: no envelope.
    for cap in (0, n, n + 5):
        full = api.run_history("p", "r", keys="loss", max_points=cap)["loss"]
        assert set(full) == {"x", "y"} and len(full["x"]) == n
    # The project-wide history reads carry it too.
    many = api.post(
        "/api/v1/projects/flock/p/history/query",
        {"keys": ["loss"], "runs": ["r"], "max_points": 11},
    ).json()["runs"][0]["series"]["loss"]
    assert many == sampled
    got = api.get("/api/v1/projects/flock/p/history", keys="loss", runs="r", max_points=11).json()
    assert got["runs"][0]["series"]["loss"] == sampled


def test_history_reads_a_zoomed_range_at_its_cap(api: Client) -> None:
    # 10,000 lines at steps 0, 5, 10, ...; a spike at step 25,005 between sampled points.
    n = 10_000
    rows = [{"_step": 5 * i, "loss": 100.0 if i == 5001 else float(i % 7)} for i in range(n)]
    events = [{"_runtime": float(t), "cpu": float(t)} for t in range(0, 1000, 10)]
    api.create_run("p", "r")
    api.stream("p", "r", rows, events=events)
    whole = api.run_history("p", "r", keys="loss", max_points=100)["loss"]
    assert whole["x"][1] - whole["x"][0] > 400  # the page's curve: ~500 steps apart

    # A range: every point within it, and the one either side, at the logging interval.
    part = api.run_history("p", "r", keys="loss", max_points=100, x_min=1000, x_max=1200)
    assert part["loss"]["x"] == list(range(995, 1206, 5))
    assert set(part["loss"]) == {"x", "y"}  # every point sent: no envelope
    # Ends between points, an open end, a range past the curve.
    assert api.run_history("p", "r", keys="loss", x_min=1002, x_max=1003)["loss"]["x"] == [
        1000,
        1005,
    ]
    assert api.run_history("p", "r", keys="loss", x_max=7)["loss"]["x"] == [0, 5, 10]
    assert api.run_history("p", "r", keys="loss", x_min=5 * n - 5)["loss"]["x"] == [
        5 * n - 10,
        5 * n - 5,
    ]
    assert api.run_history("p", "r", keys="loss", x_min=10 * n) == {}

    # A wide range is sampled to the cap, with the envelope keeping the spike.
    wide = api.run_history("p", "r", keys="loss", max_points=11, x_min=20_000, x_max=30_000)
    loss = wide["loss"]
    assert len(loss["x"]) == 11 and loss["x"][0] == 19_995 and loss["x"][-1] == 30_005
    assert 25_005 not in loss["x"] and max(loss["hi"]) == 100.0
    assert all(lo <= y <= hi for lo, y, hi in zip(loss["lo"], loss["y"], loss["hi"], strict=True))

    # System metrics: the range is on their runtime.
    cpu = api.run_history("p", "r", stream="system", keys="cpu", x_min=95, x_max=120)["cpu"]
    assert cpu["x"] == [90, 100, 110, 120, 130]

    # The project's history reads take a range too.
    query = {"keys": ["loss"], "runs": ["r"], "max_points": 100, "x_min": 1000, "x_max": 1200}
    many = api.post("/api/v1/projects/flock/p/history/query", query).json()["runs"][0]
    assert many["series"] == part
    got = api.get(
        "/api/v1/projects/flock/p/history", keys="loss", runs="r", x_min=1000, x_max=1200
    ).json()["runs"][0]["series"]
    assert got == part

    assert api.get("/api/v1/projects/flock/p/runs/r/history", x_min=5, x_max=1).status == 422
    resp = api.get("/api/v1/projects/flock/p/history", keys="loss", x_min=5, x_max=1)
    assert resp.status == 422
    resp = api.post(
        "/api/v1/projects/flock/p/history/query", {"keys": ["loss"], "x_min": 5, "x_max": 1}
    )
    assert resp.status == 422


def test_run_detail_and_logs(api: Client) -> None:
    api.create_run("p", "r1", config={"lr": 0.1, "_wandb": {"t": 1}})
    api.stream(
        "p",
        "r1",
        history_rows(2, loss=float),
        summary={"loss": 1.0, "_wandb": {"runtime": 3}},
    )
    api.file_stream(
        "flock",
        "p",
        "r1",
        {"files": {"output.log": {"offset": 0, "content": ["line a", "line b"]}}},
    )
    api.file_stream(
        "flock", "p", "r1", {"files": {"output.log": {"offset": 1, "content": ["line b!"]}}}
    )
    detail = api.get("/api/v1/projects/flock/p/runs/r1").json()
    assert detail["config"] == {"lr": 0.1}
    assert detail["summary"] == {"loss": 1.0}
    assert detail["history_keys"] == ["_runtime", "_step", "loss"]
    logs = api.get("/api/v1/projects/flock/p/runs/r1/logs").json()
    assert logs == {
        "total": 2,
        "lines": [{"line": 0, "text": "line a"}, {"line": 1, "text": "line b!"}],
    }
    assert orjson.loads(api.get("/api/v1/projects").body)["projects"][0]["run_count"] == 1
