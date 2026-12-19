"""Rewinding a run to a history row, as ``wandb.init(resume_from=...)`` asks."""

from __future__ import annotations

import asyncio
from contextlib import closing
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest

from app.api.src.db import curve_migration
from tests.app import curves_037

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
# Enough rows for older releases' 1,024-line blocks on both sides of the rewind.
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

        body = rewind(api, "r", STEP)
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


@pytest.mark.parametrize("compact", [False, True])
def test_rewind_in_active_curve_storage_drops_points_too(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch, compact: bool
) -> None:
    """While older replicas read TimescaleDB's points (design 044, D289), a rewind cuts them
    as it cuts the chunks, and lowers the progress of their blocks and zoom checks."""
    old = make_flock()
    with closing(old.client()) as api:
        api.create_run("p", "other")
        api.stream("p", "other", [{"_step": 0, "loss": 1}])
    old.stop()
    asyncio.run(curves_037.install(old.database_url))
    server = make_flock(reuse=old)
    assert server.store.mirror_points
    db = server.store.db

    async def older_reads() -> None:
        # What an older replica's refresh and zoom would have recorded for run "r".
        await db.execute(
            "INSERT INTO metric_rollup_progress SELECT pk, 'history', 3072 FROM runs WHERE name='r'"
        )
        await db.execute(
            "INSERT INTO metric_zoom_axes SELECT pk, 'history', 3000, 2999 FROM runs WHERE name='r'"
        )

    real = server.store.rewind_run

    async def rewind_run(*args: Any, **kwargs: Any) -> Any:
        await older_reads()
        return await real(*args, **kwargs)

    monkeypatch.setattr(server.store, "rewind_run", rewind_run)
    rewind_and_relog(server, compact=compact)
    assert server.call(db.fetchval("SELECT stop FROM metric_rollup_progress")) == 1024
    assert not server.call(db.fetchval("SELECT EXISTS (SELECT FROM metric_zoom_axes)"))
    stored = asyncio.run(curves_037.points(server.database_url, "r", "loss"))
    assert [line for line, _ in stored] == [*range(STEP + 1), *range(ROWS + 1, ROWS + 4)]

    async def parity() -> list[Any]:
        conn = await asyncpg.connect(server.database_url)
        try:
            return [m async for b in curve_migration.check(conn) for m in b.mismatches]
        finally:
            await conn.close()

    assert asyncio.run(parity()) == []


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
