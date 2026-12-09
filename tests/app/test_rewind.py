"""Rewinding a run to a history row, as ``wandb.init(resume_from=...)`` asks."""

from __future__ import annotations

from contextlib import closing
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest

from tests.app.test_metric_points import point_database, point_server  # noqa: F401

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.app.conftest import Client, EventStream, Flocks, FlockServer

REWIND = """
mutation RewindRun($runName: String!, $entity: String, $project: String,
                   $metricName: String!, $metricValue: Float!) {
  rewindRun(input: {runName: $runName, entityName: $entity, projectName: $project,
                    metricName: $metricName, metricValue: $metricValue}) {
    rewoundRun { id name historyLineCount config project { name entity { name } } }
  }
}
"""
RESUME_STATUS = """
query RunResumeStatus($project: String, $entity: String, $name: String!) {
  model(name: $project, entityName: $entity) {
    bucket(name: $name) { historyLineCount eventsLineCount logLineCount }
  }
}
"""
# Enough rows that Timescale materializes blocks on both sides of the rewind.
ROWS = 3000
STEP = 1500


def rewind(api: Client, run: str, step: float, metric: str = "_step") -> dict[str, Any]:
    variables = {"runName": run, "project": "p", "metricName": metric, "metricValue": step}
    return api.graphql(REWIND, variables).json()


def rewind_and_relog(server: FlockServer, compact: bool = False) -> None:
    with closing(server.client()) as api:
        api.create_run("p", "r", config={"lr": 0.5})
        half = ROWS // 2
        for start in (0, half):
            rows = [{"_step": i, "loss": float(i)} for i in range(start, start + half)]
            api.stream("p", "r", rows, offset=start, events=[{"gpu": start}], events_offset=start)
        api.stream("p", "r", complete=1)  # crashed
        if compact:
            server.call(server.store.compact())
        server.call(server.store.flush())

        if server.store.rollup_storage:
            api.run_history("p", "r", keys="loss", x_min=10, x_max=50)
            assert (
                server.call(server.store.db.fetchval("SELECT stop FROM metric_zoom_axes")) == ROWS
            )
        body = rewind(api, "r", STEP)
        if server.store.rollup_storage:
            assert not server.call(
                server.store.db.fetchval("SELECT EXISTS (SELECT FROM metric_zoom_axes)")
            )
        assert "errors" not in body, body
        rewound = body["data"]["rewindRun"]["rewoundRun"]
        # Dropped lines aren't reused: the client goes on one past the old count.
        assert rewound["historyLineCount"] == ROWS + 1
        assert rewound["name"] == "r"
        assert rewound["config"] and '"lr"' in rewound["config"]

        # The rewound client logs from STEP + 1 at the line count it was given, and numbers
        # its system metric samples from 0 again.
        relogged = [{"_step": i, "loss": -float(i)} for i in range(STEP + 1, STEP + 4)]
        api.stream("p", "r", relogged, offset=ROWS + 1, events=[{"gpu": -1}])
        api.stream("p", "r", complete=0)
        server.call(server.store.flush())

        loss = api.run_history("p", "r", keys="loss", max_points=0)["loss"]
        assert loss["x"] == [*range(STEP + 1), *range(STEP + 1, STEP + 4)]
        assert loss["y"] == [float(i) for i in range(STEP + 1)] + [
            -float(i) for i in range(STEP + 1, STEP + 4)
        ]
        db = server.store.db
        events = server.call(db.fetch("SELECT line, data FROM events ORDER BY line"))
        assert [line for line, _ in events] == [0, 1500, 1501]  # after the stored ones
        assert '"gpu": -1' in events[-1][1]


def test_catalog_and_stream_invalidate_rewritten_curves(
    api: Client, events: Callable[..., EventStream]
) -> None:
    api.create_run("p", "r")
    api.stream("p", "r", [{"_step": i, "loss": i} for i in range(3)])
    first = api.workspace(layout="charts")["runs"][0]
    stream = events("p", runs=f"r:{first['lines']}:0", history=False)
    assert stream.next()[0] == "hello"
    result = rewind(api, "r", 1)
    assert "errors" not in result
    kind, event = stream.next()
    assert kind == "run" and event["rewound"] and event["lines"] > first["lines"]
    api.stream("p", "r", [{"_step": 2, "loss": -2}], offset=event["lines"])
    current = api.workspace(layout="charts")["runs"][0]
    assert current["instance"] == first["instance"] and current["lines"] > first["lines"]
    curves = api.workspace(path="workspace/curves", runs="r", keys="loss", points=32)
    assert curves["curves"]["r", "loss"] == ([0, 1, 2], [0, 1, -2])


def test_rewind_drops_history_after_the_step(flock: FlockServer) -> None:
    rewind_and_relog(flock)


def test_rewind_trims_compacted_chunks(flock: FlockServer) -> None:
    rewind_and_relog(flock, compact=True)


def test_rewind_drops_points_and_rollups(point_server: FlockServer) -> None:  # noqa: F811
    rewind_and_relog(point_server)


def test_rewind_past_the_last_step_keeps_every_line(flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": i, "loss": i} for i in range(5)], complete=1)
        body = rewind(api, "r", 4)
        assert body["data"]["rewindRun"]["rewoundRun"]["historyLineCount"] == 5
        assert api.run_history("p", "r", keys="loss")["loss"]["x"] == [0, 1, 2, 3, 4]


def test_resuming_after_a_rewind_uses_the_stored_line_counts(flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": i} for i in range(4)], events=[{"gpu": 0}] * 2)
        rewind(api, "r", 1)
        api.stream("p", "r", [{"_step": 2}], offset=5, events=[{"gpu": 1}])
        status = api.graphql(RESUME_STATUS, {"project": "p", "name": "r"}).json()
        bucket = status["data"]["model"]["bucket"]
        assert (bucket["historyLineCount"], bucket["eventsLineCount"]) == (6, 3)
        # A resuming client sends absolute line numbers again.
        api.stream("p", "r", [{"_step": 3}], offset=6, events=[{"gpu": 2}], events_offset=3)
        lines = flock.call(flock.store.db.fetch("SELECT line FROM events ORDER BY line"))
        assert [line for (line,) in lines] == [0, 1, 2, 3]


@pytest.mark.parametrize(
    ("run", "metric", "error"),
    [
        ("missing", "_step", None),
        ("r", "_runtime", "runs can only be rewound to a _step"),
    ],
)
def test_rewind_refusals(flock: FlockServer, run: str, metric: str, error: str | None) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        body = rewind(api, run, 1, metric)
        if error is None:
            assert body["data"] == {"rewindRun": None}  # the SDK reports "run not found"
        else:
            assert body["errors"][0]["message"] == error


def test_only_the_runs_owner_rewinds_it(flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": i} for i in range(3)])
    body = rewind(flock.add_user("bob@lab.test").api, "r", 0)
    assert "belongs to another user" in body["errors"][0]["message"]


@pytest.mark.parametrize("point_database", ["timescale_native"], indirect=True)
def test_rewind_after_rollups_turned_off_reads_exact(
    point_database: str,  # noqa: F811
    make_flock: Flocks,
) -> None:
    """Blocks refreshed earlier stay readable once refreshes stop: a rewind lowers the run's
    recorded progress, and every later line comes from the raw points."""
    rolled = make_flock(database_url=point_database, timescale_rollups=True)
    ordinary = make_flock()
    rows = [{"_step": i, "loss": float(i % 97)} for i in range(9000)]
    relog = [{"_step": 5001 + i, "loss": -1000.0 - i} for i in range(4000)]
    with closing(rolled.client()) as a, closing(ordinary.client()) as b:
        for server, api in ((rolled, a), (ordinary, b)):
            api.create_run("p", "r")
            api.stream("p", "r", rows, complete=0)
            server.call(server.store.flush())
    progress = "SELECT stop FROM metric_rollup_progress WHERE stream='history'"
    assert rolled.call(rolled.store.db.fetchval(progress)) == 8192
    rolled.stop()
    off = make_flock(reuse=rolled)
    with closing(off.client()) as a, closing(ordinary.client()) as b:
        for server, api in ((off, a), (ordinary, b)):
            assert "errors" not in rewind(api, "r", 5000)
            api.stream("p", "r", relog, offset=len(rows) + 1)  # past the old count
            server.call(server.store.flush())
        assert off.call(off.store.db.fetchval(progress)) == 4096
        for points in (0, 100):
            np.testing.assert_equal(
                a.run_history("p", "r", keys="loss", max_points=points),
                b.run_history("p", "r", keys="loss", max_points=points),
            )
