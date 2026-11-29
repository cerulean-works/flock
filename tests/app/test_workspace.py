from __future__ import annotations

import asyncio
import itertools
import time
from typing import TYPE_CHECKING

import numpy as np
import pytest

from app.api.src.api import dashboard
from app.api.src.api.dashboard import Snapshot
from app.api.src.core.history import SampledCache
from app.api.src.core.live import Subscriber, points_message
from app.api.src.core.metric_defs import parse_metric_defs
from tests.app.utils import history_rows, sample_runtimes, system_samples

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Any

    from app.api.src.core.history import History
    from app.api.src.core.store import Run
    from tests.app.conftest import Client, EventStream, Flocks, FlockServer, WandbClient
    from tests.conftest import Clock


# ---------------------------------------------------------------------- snapshot


def test_snapshot_with_chunks_appended_after_run_selection(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(1, loss=float))
    histories = flock.store.histories

    def append() -> None:
        writer = flock.client()
        try:
            writer.stream(
                "p", "r", [{"_step": 1, "_runtime": 1}, {"_step": 2, "_runtime": 2}], offset=1
            )
        finally:
            writer.close()

    async def histories_after_append(
        runs: Sequence[Run], keys: list[str] | None = None, stream: str = "history"
    ) -> list[History]:
        assert runs[0].history_line_count == 1
        await asyncio.to_thread(append)
        return await histories(runs, keys, stream)

    monkeypatch.setattr(flock.store, "histories", histories_after_append)
    snap = api.workspace()
    assert snap["curves"][("r", "loss")] == ([0], [0.0])
    assert snap["mappings"][("r", "_runtime")] == ([0, 2], [0, 2])


def test_snapshot_has_table_cells_and_curves(api: Client) -> None:
    api.create_run("p", "old", config={"lr": 0.1, "opt": "adam", "model": {"depth": 4}})
    api.stream("p", "old", history_rows(10, loss=lambda s: 10 - s), summary={"loss": 1, "tag": "x"})
    api.stream("p", "old", complete=0)
    api.create_run("p", "new", config={"lr": 0.2})
    # val_loss is logged every 3rd step, acc at irregular steps.
    history = history_rows(7, loss=lambda s: s * 0.5)
    for row in history:
        if row["_step"] % 3 == 0:
            row["val_loss"] = row["_step"] + 0.25
        if row["_step"] in (0, 1, 5):
            row["acc"] = row["_step"] / 10
    api.stream("p", "new", history)

    snap = api.workspace()
    assert [r["id"] for r in snap["runs"]] == ["new", "old"]  # newest first
    assert [r["state"] for r in snap["runs"]] == ["running", "finished"]
    assert [r["lines"] for r in snap["runs"]] == [7, 10]
    assert snap["total"] == 2 and snap["active"] == 1
    assert snap["metrics"] == ["acc", "loss", "val_loss"]

    kinds = {c["key"]: c["kind"] for c in snap["columns"]}
    keys = list(kinds)
    assert keys[:3] == ["state", "name", "created_at"]
    assert keys.index("config.lr") < keys.index("summary.loss")
    assert kinds["state"] == "state" and kinds["created_at"] == "time"
    assert kinds["config.lr"] == "num" and kinds["config.opt"] == "str"

    cells = snap["cells"]
    assert cells["config.lr"] == [0.2, 0.1]
    assert cells["config.model.depth"] == [None, 4.0]
    assert cells["config.opt"] == [None, "adam"]
    assert cells["summary.tag"] == [None, "x"]

    curves = snap["curves"]
    assert curves[("old", "loss")] == (list(range(10)), [10.0 - s for s in range(10)])
    assert curves[("new", "val_loss")] == ([0, 3, 6], [0.25, 3.25, 6.25])  # regular, stride 3
    assert curves[("new", "acc")][0] == [0, 1, 5]  # irregular: x sent explicitly
    assert curves[("new", "acc")][1] == pytest.approx([0.0, 0.1, 0.5])
    assert ("old", "acc") not in curves


def test_snapshot_downsampling_sorting_and_paging(api: Client) -> None:
    for i in range(5):
        api.create_run("p", f"r{i}", config={"order": (i * 3) % 5})
        api.stream("p", f"r{i}", history_rows(1000, loss=lambda s, i=i: s + i))
    snap = api.workspace(sort="config.order", offset=1, limit=2, max_points=50)
    assert snap["total"] == 5
    assert [r["id"] for r in snap["runs"]] == ["r2", "r4"]  # order 1, 2
    x, y = snap["curves"][("r2", "loss")]
    assert len(x) == 50 and x[0] == 0 and x[-1] == 999
    assert y == [s + 2 for s in x]  # sampled points are real points


def test_snapshot_filters_runs(api: Client) -> None:
    for i in range(4):
        api.create_run("p", f"r{i}", config={"lr": i / 10, "opt": "adam" if i % 2 else "sgd"})
        api.stream("p", f"r{i}", history_rows(3, loss=float))
        if i < 3:
            api.stream("p", f"r{i}", complete=0)
    snap = api.workspace(filter='{"config.opt": "adam"}', sort="config.lr")
    assert snap["total"] == 2 and snap["runs_total"] == 4
    assert [r["id"] for r in snap["runs"]] == ["r1", "r3"]
    assert snap["active"] == 1  # the project's live runs, filtered or not
    assert snap["cells"]["config.lr"] == [0.1, 0.3]
    snap = api.workspace(filter='{"config.lr": {"$lt": 0.15}}', running="true")
    assert snap["total"] == 0 and snap["runs"] == []
    assert [r["id"] for r in api.workspace(running="true")["runs"]] == ["r3"]
    bad = api.get("/api/v1/projects/flock/p/workspace", filter='{"config.lr": {"$bogus": 1}}')
    assert bad.status == 400
    assert api.get("/api/v1/projects/flock/p/workspace", filter="{").status == 400


def test_snapshot_has_and_filters_on_run_owners(flock: FlockServer, api: Client) -> None:
    alice = flock.add_user("alice@lab.test")
    me = api.get("/api/v1/me").json()["id"]
    api.create_run("p", "mine")
    alice.api.create_run("p", "hers")
    snap = api.workspace()
    kinds = {c["key"]: c["kind"] for c in snap["columns"]}
    assert kinds["owner"] == "user"
    assert [r["id"] for r in snap["runs"]] == ["hers", "mine"]
    assert snap["cells"]["owner"] == [alice.id, me]
    snap = api.workspace(filter=f'{{"owner": {alice.id}}}')
    assert [r["id"] for r in snap["runs"]] == ["hers"]


def test_snapshot_lists_only_the_metrics_of_its_runs(api: Client) -> None:
    # Old runs logged metrics newer ones don't: their pages would chart them empty.
    api.create_run("p", "old", config={"kind": "old"})
    api.stream("p", "old", history_rows(3, loss=float, **{"lr/group0": float, "perf/mfu": float}))
    api.stream("p", "old", complete=0)
    api.create_run("p", "new", config={"kind": "new"})
    api.stream("p", "new", history_rows(3, loss=float, **{"eval/acc": float}))
    api.stream("p", "new", complete=0)
    assert api.workspace()["metrics"] == ["eval/acc", "loss", "lr/group0", "perf/mfu"]
    assert api.workspace(limit=1)["metrics"] == ["eval/acc", "loss"]  # "new" only
    assert api.workspace(offset=1, limit=1)["metrics"] == ["loss", "lr/group0", "perf/mfu"]
    assert api.workspace(filter='{"config.kind": "new"}')["metrics"] == ["eval/acc", "loss"]
    assert api.workspace(filter='{"config.kind": "none"}')["metrics"] == []


def test_snapshot_point_budget(api: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Snapshot, "POINT_BUDGET", 200)
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(1000, a=float, b=float))
    snap = api.workspace()
    # a, b and the _runtime mapping share the budget: 66 each, down to the step below (D246)
    assert snap["points"] == 64
    assert len(snap["curves"][("r", "a")][0]) == 64


def test_snapshot_inlines_curves_of_its_first_and_running_runs(
    api: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Snapshot, "POINT_BUDGET", 400)
    # Newest first: d (finished), c (running), b and a (finished). Only a logs "extra".
    for name in "abcd":
        api.create_run("p", name)
        if name == "a":
            rows = history_rows(500, loss=float, extra=float)
        else:
            rows = history_rows(500, loss=float)
        api.stream("p", name, rows)
        if name != "c":
            api.stream("p", name, complete=0)
    full = api.workspace()
    assert "pending" not in full
    assert full["metric_runs"] == [1, 4]  # extra, loss

    part = api.workspace(inline=1)
    assert part["pending"] == ["b", "a"]
    assert {run for run, _ in part["curves"]} == {"d", "c"}
    assert {run for run, _ in part["mappings"]} == {"d", "c"}
    # Everything derived from all of the page's runs is as without inline.
    for key in ("metrics", "metric_runs", "points", "axes", "total"):
        assert part[key] == full[key]
    assert part["cells"] == full["cells"]

    rest = api.workspace(path="workspace/curves", runs="b,a", points=part["points"])
    assert rest["columns"] == [] and "pending" not in rest
    assert {r["id"] for r in rest["runs"]} == {"a", "b"}
    assert rest["metrics"] == ["extra", "loss"]
    for key in [("a", "extra"), ("a", "loss"), ("b", "loss")]:
        assert rest["curves"][key] == full["curves"][key]
    assert rest["mappings"][("a", "_runtime")] == full["mappings"][("a", "_runtime")]


def record_histories(flock: FlockServer, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of the runs whose series ``Store.histories`` reads from now on."""
    read: list[str] = []
    histories = flock.store.histories

    async def recorded(
        runs: Sequence[Run], keys: list[str] | None = None, stream: str = "history"
    ) -> list[History]:
        read.extend(run.name for run in runs)
        return await histories(runs, keys, stream)

    monkeypatch.setattr(flock.store, "histories", recorded)
    return read


def test_snapshot_reads_only_the_series_of_runs_it_sends(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in "abc":
        api.create_run("p", name)
        api.stream("p", name, history_rows(50, loss=float), complete=0)
    read = record_histories(flock, monkeypatch)
    snap = api.workspace(inline=1)
    assert snap["pending"] == ["b", "a"]
    assert read == ["c"]  # b and a are counted from their chunks' row counts (D244)
    assert snap["metric_runs"] == [3]


def test_finished_runs_curves_are_kept_once_sampled(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.create_run("p", "done")
    api.stream("p", "done", history_rows(50, loss=float), complete=0)
    api.create_run("p", "live")
    api.stream("p", "live", history_rows(50, loss=float))
    read = record_histories(flock, monkeypatch)
    first = api.workspace()
    assert sorted(read) == ["done", "live"]
    read.clear()
    again = api.workspace()
    assert read == ["live"]  # a running run's curves change, so they're read every time
    assert again["curves"] == first["curves"] and again["mappings"] == first["mappings"]

    # Another point budget samples again.
    read.clear()
    api.workspace(max_points=Snapshot.MIN_POINTS)
    assert sorted(read) == ["done", "live"]

    # A resumed run logs more lines: its line count names new entries (D245).
    api.stream("p", "done", history_rows(10, start=50, loss=float), offset=50, complete=0)
    read.clear()
    resumed = api.workspace()
    assert sorted(read) == ["done", "live"]
    assert resumed["curves"][("done", "loss")][0] == list(range(60))


def record_presence(flock: FlockServer, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names of the runs whose chunks ``Store.series_present`` reads from now on."""
    read: list[str] = []
    present = flock.store.series_present

    async def recorded(runs: Sequence[Run], keys: Any, stream: str = "history") -> list[set[str]]:
        read.extend(run.name for run in runs)
        return await present(runs, keys, stream)

    monkeypatch.setattr(flock.store, "series_present", recorded)
    return read


def test_budget_steps_down_to_its_ladder() -> None:
    assert Snapshot._step_down(10_000, 500) == 500  # the asked cap, whatever the ladder
    assert Snapshot._step_down(500, 500) == 500
    assert Snapshot._step_down(499, 500) == 431
    assert Snapshot._step_down(243, 500) == 215
    assert Snapshot._step_down(10, 500) == Snapshot.MIN_POINTS
    assert Snapshot._step_down(200, 150) == 150  # system metrics' cap
    steps = Snapshot.LADDER
    assert steps[0] == Snapshot.MIN_POINTS and all(
        b / a < 1.25 for a, b in itertools.pairwise(steps)
    )


def test_kept_samples_serve_every_replica_without_reading_series(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    replicas = make_flock.replicas(2)
    first, second = replicas[0], replicas[1]
    api = first.client()
    api.create_run("p", "done")
    api.stream("p", "done", history_rows(300, loss=float), events=system_samples(5, {"cpu": float}))
    api.stream("p", "done", complete=0)
    api.create_run("p", "live")
    api.stream("p", "live", history_rows(300, loss=float))
    snap = api.workspace(system=True)
    first.call(first.store.flush())  # the samples are kept after the response

    other = second.client()
    histories, presence = (
        record_histories(second, monkeypatch),
        record_presence(second, monkeypatch),
    )
    again = other.workspace(system=True)
    assert histories == ["live", "live"]  # history and system: a running run is always read
    assert presence == ["live", "live"]
    assert again["curves"] == snap["curves"] and again["mappings"] == snap["mappings"]
    assert again["metric_runs"] == snap["metric_runs"] and again["points"] == snap["points"]


def test_a_resumed_runs_kept_samples_are_replaced(api: Client, flock: FlockServer) -> None:
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(50, loss=float), complete=0)
    api.workspace()
    api.stream("p", "r", history_rows(10, start=50, loss=float), offset=50, complete=0)
    snap = api.workspace()
    flock.call(flock.store.flush())
    assert snap["curves"][("r", "loss")][0] == list(range(60))
    rows = flock.call(
        flock.store.db.fetch("SELECT kind, key, lines FROM series_samples ORDER BY kind, key")
    )
    assert {tuple(row) for row in rows} >= {("c", "loss", 60), ("p", "", 60)}
    assert {row["lines"] for row in rows} == {60}  # none left at 50

    flock.store.sampled = SampledCache()  # as after a restart
    assert api.workspace()["curves"] == snap["curves"]


def test_warming_reads_the_runs_pages_of_recently_updated_projects(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    for project in ("recent", "old"):
        api.create_run(project, "r")
        api.stream(project, "r", history_rows(30, loss=float), complete=0)
    flock.call(
        flock.store.db.execute(
            "UPDATE runs SET updated_at = now() - interval '2 days' WHERE project_pk = "
            "(SELECT pk FROM projects WHERE name = 'old')"
        )
    )
    assert flock.call(dashboard.warm(flock.store, 24)) == 1
    flock.call(flock.store.flush())
    read = record_histories(flock, monkeypatch)
    api.workspace("recent", inline=20)
    assert read == []  # warm
    api.workspace("old", inline=20)
    assert read == ["r"]


def test_a_replica_warms_recent_projects_at_startup(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = make_flock()
    api = server.client()
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(30, loss=float), complete=0)
    server.stop()

    restarted = make_flock(reuse=server, warm_interval=3600)
    deadline = time.monotonic() + 10
    while not len(restarted.store.sampled) and time.monotonic() < deadline:
        time.sleep(0.05)
    restarted.call(restarted.store.flush())
    read = record_histories(restarted, monkeypatch)
    restarted.client().workspace(inline=20)
    assert read == []


def spiky(step: int) -> float:
    """1 everywhere but a spike at step 501, and a dip at step 700."""
    return 100.0 if step == 501 else -5.0 if step == 700 else 1.0


def test_sampled_curves_keep_each_points_least_and_greatest_value(
    api: Client, flock: FlockServer
) -> None:
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(1000, loss=spiky, flat=float), complete=0)
    snap = api.workspace(max_points=Snapshot.MIN_POINTS)
    x, y = snap["curves"][("r", "loss")]
    assert len(x) == 32 and 501 not in x and 700 not in x  # sampling steps over both
    lo, hi = snap["envelopes"][("r", "loss")]
    assert max(hi) == 100 and min(lo) == -5  # the envelope doesn't
    spike = next(i for i, v in enumerate(hi) if v == 100)
    assert abs(x[spike] - 501) <= 1000 / 32  # on the point nearest to it
    assert all(a <= b <= c for a, b, c in zip(lo, y, hi, strict=True))
    assert hi.count(100) == 1 and lo.count(-5) == 1

    # Kept and read back with their envelopes, as after a restart.
    flock.call(flock.store.flush())
    flock.store.sampled = SampledCache()
    again = api.workspace(max_points=Snapshot.MIN_POINTS)
    assert again["envelopes"] == snap["envelopes"] and again["curves"] == snap["curves"]

    whole = api.workspace(max_points=1000)  # every point fits: nothing to envelope
    assert len(whole["curves"][("r", "loss")][0]) == 1000 and whole["envelopes"] == {}


def test_curves_of_some_metrics_in_an_x_range_or_at_every_point(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.create_run("p", "r")
    api.stream(
        "p",
        "r",
        history_rows(1000, loss=spiky, acc=float),
        events=system_samples(400, {"cpu": float}),
        complete=0,
    )
    path = "workspace/curves"
    some = api.workspace(path=path, runs="r", keys="loss", points=64)
    assert some["metrics"] == ["loss"] and len(some["curves"][("r", "loss")][0]) == 64

    # A zoomed chart: the points within the range, at its own cap, no mappings.
    zoomed = api.workspace(path=path, runs="r", keys="loss", points=64, x_min=480, x_max=520)
    x, y = zoomed["curves"][("r", "loss")]
    assert x == list(range(480, 521)) and y[x.index(501)] == 100
    assert zoomed["axes"] == [] and zoomed["mappings"] == {}
    wide = api.workspace(path=path, runs="r", keys="loss", points=32, x_min=0, x_max=799)
    assert len(wide["curves"][("r", "loss")][0]) == 32
    assert max(wide["envelopes"][("r", "loss")][1]) == 100

    # Every point (one run's chart once focused), and the system metrics' own cap.
    every = api.workspace(path=path, runs="r", keys="loss", points=0)
    assert every["curves"][("r", "loss")][0] == list(range(1000))
    sys_part = api.workspace(
        path=path, runs="r", history="false", system="true", system_points=0, x_max=100.0
    )
    sys_x = sys_part["curves"][("r", "cpu")][0]
    assert (
        sys_x
        and max(sys_x) <= 100
        and len(sys_x) == sum(1 for t in sample_runtimes(range(400)) if t <= 100)
    )

    # None of these are kept: they're no page's samples.
    flock.call(flock.store.flush())
    kept = flock.call(flock.store.db.fetchval("SELECT count(*) FROM series_samples"))
    read = record_histories(flock, monkeypatch)
    api.workspace(path=path, runs="r", keys="loss", points=64, x_min=480, x_max=520)
    assert read == ["r"]  # read again
    flock.call(flock.store.flush())
    assert flock.call(flock.store.db.fetchval("SELECT count(*) FROM series_samples")) == kept

    resp = api.get("/api/v1/projects/flock/p/workspace/curves", runs="r", points=10)
    assert resp.status == 422


def test_sampled_cache_drops_the_least_recently_used_past_its_size() -> None:
    cache = SampledCache(max_bytes=100)
    cache.put(("a",), "A", 40)
    cache.put(("b",), "B", 40)
    assert cache.get(("a",)) == "A"  # now b is the least recently used
    cache.put(("c",), None, 40)  # a series without plottable points is kept too
    assert cache.get(("b",)) is cache.MISSING
    assert cache.get(("a",)) == "A" and cache.get(("c",)) is None
    assert cache.bytes == 80 and len(cache) == 2
    cache.put(("big",), "X", 101)  # bigger than the whole cache: not kept
    assert cache.get(("big",)) is cache.MISSING and len(cache) == 2


def test_snapshot_sends_whole_steps_as_u32_offsets(api: Client) -> None:
    # Logged at uneven whole steps far from 0: u32 offsets from the first, exact (D243).
    api.create_run("p", "r")
    steps = [5_000_000_000 + s for s in (0, 3, 4, 10, 4_000_000_000)]
    api.stream(
        "p", "r", [{"_step": s, "_runtime": i, "loss": float(i)} for i, s in enumerate(steps)]
    )
    snap = api.workspace()
    assert snap["curves"][("r", "loss")] == (steps, [0.0, 1.0, 2.0, 3.0, 4.0])
    assert snap["step_x_len"] == 5 and snap["x_len"] == 0


def test_workspace_curves_reads_only_the_projects_runs(api: Client) -> None:
    api.create_run("p", "r")
    api.stream("p", "r", history_rows(3, loss=float))
    api.create_run("q", "other")
    api.stream("q", "other", history_rows(3, loss=float))
    rest = api.workspace(path="workspace/curves", runs="r,other,missing", points=64)
    assert [r["id"] for r in rest["runs"]] == ["r"]
    assert set(rest["curves"]) == {("r", "loss")}


def test_unknown_project_and_metric_keys_survive_restart(make_flock: Flocks) -> None:
    server = make_flock()
    api = server.client()
    assert api.get("/api/v1/projects/flock/nope/workspace").status == 404
    api.create_run("p", "done")
    api.stream("p", "done", history_rows(5, loss=float, **{"eval/acc": float}))
    api.stream("p", "done", complete=0)
    server.call(server.store.flush())  # compaction: keys now live in history_columns only
    api.close()
    server.stop()

    restarted = make_flock(reuse=server)
    api = restarted.client()
    snap = api.workspace()
    assert snap["metrics"] == ["eval/acc", "loss"]
    assert snap["curves"][("done", "eval/acc")] == ([0, 1, 2, 3, 4], [0, 1, 2, 3, 4])
    api.close()


# ---------------------------------------------------------------------- x axes

# What wandb-core records for Hugging Face's WandbCallback (``define_metric("train/global_step")``,
# ``define_metric("*", step_metric="train/global_step", step_sync=True)``) and for
# ``define_metric("debug", hidden=True)``.
HF_METRICS = [
    {"1": "train/global_step", "6": [3], "7": []},
    {"2": "*", "5": 1, "6": [1], "7": []},
    {"1": "debug", "6": [3, 2], "7": []},
]


def test_metric_definitions_are_parsed_from_the_config() -> None:
    config = {"lr": {"value": 0.1}, "_wandb": {"value": {"m": HF_METRICS}}}
    assert parse_metric_defs(config) == [
        {"key": "train/global_step"},
        {"glob": "*", "step": "train/global_step"},
        {"key": "debug", "hidden": True},
    ]
    # Older SDKs name the step metric; broken and self-referencing records are skipped.
    legacy = [
        {"1": "loss", "4": "epoch"},
        {"1": "epoch", "5": 2},
        {"2": "eval/", "5": 1},
        {"1": "acc", "5": 99},
        "junk",
        {"6": [2]},
    ]
    assert parse_metric_defs({"_wandb": {"value": {"m": legacy}}}) == [
        {"key": "loss", "step": "epoch"},
        {"key": "epoch"},
        {"key": "acc"},
    ]
    assert parse_metric_defs({}) == parse_metric_defs({"_wandb": {"value": {"m": 3}}}) == []


def test_snapshot_carries_metric_definitions_and_axis_mappings(api: Client) -> None:
    api.create_run("p", "hf", config={"lr": 0.1, "_wandb": {"m": HF_METRICS}})
    rows = []
    for s in range(40):
        # Every 10th line is an evaluation at the same global step as the line before it.
        gs = 16 * (s - s // 10)
        row = {"_step": s, "_runtime": s * 0.5, "_timestamp": 1.79e9 + s * 0.5}
        row |= {"eval/loss": 1 / gs} if s % 10 == 9 else {"train/loss": 1 / (gs + 16)}
        rows.append(row | {"train/global_step": gs + (0 if s % 10 == 9 else 16)})
    api.stream("p", "hf", rows, events=system_samples(3, {"system.cpu": float}))
    api.create_run("p", "plain")
    api.stream("p", "plain", history_rows(5, loss=float))

    snap = api.workspace(system="true", sort="created_at")
    hf, plain = snap["runs"]
    assert hf["metric_defs"] == [
        {"key": "train/global_step"},
        {"glob": "*", "step": "train/global_step"},
        {"key": "debug", "hidden": True},
    ]
    assert plain["metric_defs"] == []
    assert snap["axes"] == ["_runtime", "_timestamp", "train/global_step"]
    assert snap["system_axes"] == ["_timestamp"]

    maps = snap["mappings"]
    # A mapping keeps only the knots interpolation needs: the ends and where the stride
    # changes. Wall times keep full float64 precision.
    steps, values = maps[("hf", "train/global_step")]
    assert len(steps) < 20
    interpolated = np.interp(np.arange(40), steps, values)
    assert interpolated.tolist() == [r["train/global_step"] for r in rows]
    assert maps[("hf", "_timestamp")] == ([0, 39], [1.79e9, 1.79e9 + 19.5])
    assert maps[("hf", "_runtime")] == ([0, 39], [0, 19.5])
    assert maps[("hf", "system:_timestamp")] == ([0.25, 3.25], [1.79e9, 1.79e9 + 3])
    steps, runtimes = maps[("plain", "_runtime")]
    assert steps[0] == 0 and steps[-1] == 4 and runtimes[-1] == pytest.approx(0.4)
    assert ("plain", "train/global_step") not in maps
    # Metrics are still sent against _step.
    assert snap["curves"][("hf", "train/loss")][0][:3] == [0, 1, 2]

    # A page whose runs define no step metrics maps wandb's times only.
    bare = api.workspace("p", filter='{"name": "plain"}')
    assert bare["axes"] == ["_runtime", "_timestamp"] and bare["system_axes"] == []


def test_stream_announces_new_metric_definitions(
    api: Client, events: Callable[..., EventStream]
) -> None:
    api.create_run("p", "r1", config={"lr": 0.1})
    live = events("p", "r1:0")
    live.next_of("hello")
    api.create_run("p", "r1", config={"lr": 0.1, "_wandb": {"m": HF_METRICS}})
    update = live.next_of("run")
    assert update["metric_defs"][1] == {"glob": "*", "step": "train/global_step"}
    api.create_run("p", "r1", config={"lr": 0.2, "_wandb": {"m": HF_METRICS}})  # unchanged
    assert "metric_defs" not in live.next_of("run")
    rows = [{"_step": 0, "_runtime": 0.5, "_timestamp": 1.79e9, "loss": 1.0}]
    api.stream("p", "r1", rows)
    series = live.next_of("history")["series"]
    assert series["_timestamp"] == {"rows": [0], "x": [0], "y": [1.79e9]}
    assert "_step" not in series


# ---------------------------------------------------------------------- live stream


def test_stream_replays_missed_points_then_streams_new_ones(
    api: Client,
    events: Callable[..., EventStream],
    flock: FlockServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api.create_run("p", "r1")
    api.stream("p", "r1", history_rows(3, loss=float))
    lines = api.workspace()["runs"][0]["lines"]
    assert lines == 3
    api.stream(
        "p", "r1", history_rows(2, start=3, loss=float), offset=3
    )  # logged after the snapshot

    histories = flock.store.histories

    async def histories_with_overlap(
        runs: Sequence[Run], keys: list[str] | None = None, stream: str = "history"
    ) -> list[History]:
        result = await histories(runs, keys, stream)
        # Deliver the write while subscribed but before its replay is sent. This
        # overlap is part of the SSE contract; slower CI scheduling exposed it.
        run = runs[0]
        await flock.store.relay.deliver(
            points_message(run.project.pk, run.pk, run.name, stream, lines, 5)
        )
        return result

    monkeypatch.setattr(flock.store, "histories", histories_with_overlap)
    live = events("p", f"r1:{lines}")
    hello = live.next_of("hello")
    assert hello["runs"] == {"r1": {"state": "running", "lines": 5}}
    replay = live.next_of("history")
    assert replay["run"] == "r1" and replay["lines"] == 5
    assert replay["series"]["loss"] == {"rows": [3, 4], "x": [3, 4], "y": [3.0, 4.0]}
    assert "_step" not in replay["series"]

    api.stream("p", "r1", history_rows(1, start=5, loss=float, acc=lambda s: 0.5), offset=5)
    new = live.next_of("history")
    overlaps = 0
    while new["lines"] <= replay["lines"]:
        assert new["run"] == "r1"
        assert all(
            row < replay["lines"] for series in new["series"].values() for row in series["rows"]
        )
        overlaps += 1
        new = live.next_of("history")
    assert overlaps >= 1  # the replay hook always exercises the overlap
    assert new["run"] == "r1"
    assert new["lines"] == 6
    assert new["series"] == {
        "loss": {"rows": [5], "x": [5], "y": [5.0]},
        "acc": {"rows": [5], "x": [5], "y": [0.5]},
        # Streamed too, so dashboards can plot against time.
        "_runtime": {"rows": [5], "x": [5], "y": [0.5]},
    }


def test_stream_reports_summary_state_and_new_runs(
    api: Client, events: Callable[..., EventStream]
) -> None:
    api.create_run("p", "r1")
    api.create_run("p", "other")
    live = events("p", "r1")
    live.next_of("hello")

    api.stream("p", "other", history_rows(2, loss=float))  # not watched: no history event
    api.stream("p", "r1", summary={"loss": 0.5, "best": {"acc": 0.9}})
    update = live.next_of("run")
    assert update["run"] == "r1" and update["state"] == "running"
    assert update["summary"] == {"summary.loss": 0.5, "summary.best.acc": 0.9}

    api.stream("p", "r1", summary={"loss": 0.4, "best": {"acc": 0.9}})
    assert live.next_of("run")["summary"] == {"summary.loss": 0.4}

    api.stream("p", "r1", complete=1)
    done = live.next_of("run")
    assert done["state"] == "failed"

    api.create_run("p", "fresh")
    created = live.next_of("created")
    assert created["run"] == "fresh" and created["state"] == "running"


def test_crashed_runs_are_announced(
    make_flock: Flocks, events: Callable[..., EventStream], clock: Callable[[str], Clock]
) -> None:
    # Keep heartbeat age fixed until subscribed: a crash before then would be missed
    # (PR #49). The real crash watcher still detects and publishes the stale run.
    wall = clock("app.api.src.core.store")
    server = make_flock(crash_timeout=0.3)
    api = server.client()
    api.create_run("p", "r1")
    live = events("p", "r1", client=api)
    assert live.next_of("hello")["runs"]["r1"]["state"] == "running"
    wall.advance(1)
    assert live.next_of("run")["state"] == "crashed"
    live.close()
    api.close()


def test_slow_subscribers_are_disconnected(
    api: Client, flock: FlockServer, monkeypatch: pytest.MonkeyPatch, wait_for: Callable[..., Any]
) -> None:
    monkeypatch.setattr(Subscriber, "QUEUE_SIZE", 2)
    api.create_run("p", "r1")

    async def subscribe() -> Subscriber:
        project = await flock.store.project("flock", "p")
        assert project is not None
        return flock.store.live.subscribe(project.pk, ["r1"])

    sub = flock.call(subscribe())
    for i in range(5):
        api.stream("p", "r1", history_rows(1, start=i, loss=float), offset=i)
    wait_for(lambda: sub.closed)  # events reach the hub through notifications (D79)
    items = []
    while not sub.queue.empty():
        items.append(sub.queue.get_nowait())
    assert items[-1] is None  # end-of-stream marker made it into the full queue

    async def unsubscribe() -> None:
        project = await flock.store.project("flock", "p")
        assert project is not None
        flock.store.live.unsubscribe(project.pk, sub)

    flock.call(unsubscribe())


def test_wandb_sdk_points_reach_a_dashboard_stream(
    flock: FlockServer,
    api: Client,
    wandb_client: WandbClient,
    events: Callable[..., EventStream],
    wait_for: Callable[..., Any],
) -> None:
    """End to end: a run logging through the real SDK, watched from a snapshot's cursor."""
    proc = wandb_client.popen(
        """
        import sys
        run = wandb.init(project="live", settings=SETTINGS)
        for step in range(10):
            run.log({"loss": 1.0 / (step + 1)})
        print("LOGGED", run.id, flush=True)
        sys.stdin.readline()
        for step in range(10, 15):
            run.log({"loss": 1.0 / (step + 1), "eval/acc": step / 100})
        run.finish()
        """
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        line = proc.stdout.readline()
        assert line.startswith("LOGGED"), line + proc.stderr.read()
        run_id = line.split()[1]
        snap = wait_for(lambda: (s := api.workspace("live")) and s["runs"][0]["lines"] >= 10 and s)
        lines = snap["runs"][0]["lines"]
        live = events("live", f"{run_id}:{lines}")
        assert live.next_of("hello")["runs"][run_id]["state"] == "running"

        proc.stdin.write("\n")
        proc.stdin.flush()
        steps: list[int] = []
        while len(steps) < 5:
            data = live.next_of("history")
            assert data["run"] == run_id
            steps += data["series"]["loss"]["x"]
        assert steps == list(range(10, 15))
        assert live.next_of("run")  # summary / final state follow
        assert proc.wait(timeout=120) == 0, proc.stderr.read()
    finally:
        if proc.poll() is None:
            proc.kill()
    assert api.workspace("live")["runs"][0]["state"] == "finished"
