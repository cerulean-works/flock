"""Ending TimescaleDB curve storage (design 044): mirrored writes while `active`, the parity
check and the switch to packed chunks alone."""

import asyncio
import struct
import time
import uuid
from contextlib import closing
from typing import Any

import asyncpg
import numpy as np
import pytest

from app.api.src.core.store import ImportedRun, Store
from app.api.src.db import curve_migration
from app.api.src.db.curve_migration import Mismatch
from tests.app import curves_037
from tests.app.conftest import Flocks, FlockServer

TRIGGERS = """
    SELECT array_agg(tgname::text ORDER BY tgname) FROM pg_trigger
    WHERE tgrelid IN ('series_chunks'::regclass, 'run_metrics'::regclass) AND NOT tgisinternal
"""


@pytest.fixture(autouse=True)
def idle(monkeypatch: pytest.MonkeyPatch) -> None:
    """No background rounds: each test runs them with ``flush``."""

    async def wait(store: Store) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Store, "_work_loop", wait)


def upgrade(make_flock: Flocks, old: FlockServer, state: str = "active") -> FlockServer:
    """Restart ``old``'s database as one an older release left in 037's ``state``."""
    old.stop()
    asyncio.run(curves_037.install(old.database_url, state))
    return make_flock(reuse=old)


def log_runs(server: FlockServer) -> None:
    with closing(server.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": i, "loss": i / 3, "acc": -i} for i in range(9)])
        # A resend keeps the plotted value, and a sparse metric starts later.
        api.stream("p", "r", [{"_step": 2, "loss": -99}], offset=2)
        api.stream(
            "p",
            "r",
            [{"_step": i, "loss": -0.0 if i == 9 else i / 3, "val": i} for i in range(9, 14)],
            offset=9,
            events=[{"gpu": i} for i in range(4)],
        )
        api.create_run("p", "other")
        api.stream("p", "other", [{"_step": i, "loss": np.nan} for i in range(3)], complete=0)


def mismatches(url: str, **options: Any) -> list[Mismatch]:
    async def run() -> list[Mismatch]:
        conn = await asyncpg.connect(url)
        try:
            found = []
            async for batch in curve_migration.check(conn, **options):
                found += batch.mismatches
            return found
        finally:
            await conn.close()

    return asyncio.run(run())


def command(monkeypatch: pytest.MonkeyPatch, url: str, *args: str) -> int:
    monkeypatch.setenv("FLOCK_DATABASE_URL", url)
    return asyncio.run(curve_migration.main(list(args)))


def execute(url: str, *statements: str) -> None:
    """Change the database as a writer that mirrors points would (or a bug might)."""

    async def run() -> None:
        conn = await asyncpg.connect(url)
        try:
            async with conn.transaction():
                await conn.execute(curve_migration.MIRRORED)
                for statement in statements:
                    await conn.execute(statement)
        finally:
            await conn.close()

    asyncio.run(run())


def older_replica(url: str) -> uuid.UUID:
    """A live API replica of a release before 0035, which reads metric_points."""
    instance = uuid.uuid4()

    async def run() -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(
                "INSERT INTO flock_instances (id, service, knows) VALUES ($1, 'api', '0034')",
                instance,
            )
        finally:
            await conn.close()

    asyncio.run(run())
    return instance


def state(server: FlockServer) -> str | None:
    return server.call(server.store.db.fetchval(curve_migration.STATE))


def test_active_storage_mirrors_points_until_the_switch(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    db = server.store.db
    assert server.store.mirror_points
    with closing(server.client()) as api:
        # Appends, a rewind, an import and a compaction all go to both stores.
        api.stream("p", "r", [{"_step": i, "loss": i, "new": 1} for i in range(14, 20)], offset=14)
        variables = {"runName": "r", "project": "p", "metricName": "_step", "metricValue": 16}
        api.graphql(
            """mutation R($runName: String!, $project: String, $metricName: String!,
                          $metricValue: Float!) {
                 rewindRun(input: {runName: $runName, projectName: $project,
                                   metricName: $metricName, metricValue: $metricValue}) {
                   rewoundRun { historyLineCount } } }""",
            variables,
        )
        api.stream("p", "r", [{"_step": 17, "loss": -17}], offset=21, complete=0)
        project = server.call(server.store.project("flock", "p"))
        now = time.time()
        imported = ImportedRun(
            "imported", None, "finished", now, now, history=['{"_step":1,"loss":3}']
        )
        assert server.call(server.store.import_run(project, imported)) is not None
        server.call(server.store.flush())
        loss = api.run_history("p", "r", keys="loss", max_points=0)["loss"]
        assert loss["x"] == [*range(17), 17]
        assert loss["y"][2] == 2 / 3  # the resend kept the plotted value
    stored = asyncio.run(curves_037.points(server.database_url, "r", "loss"))
    assert [line for line, _ in stored] == [*range(17), 21]
    assert mismatches(server.database_url, runs=1) == []

    replica = older_replica(server.database_url)
    assert command(monkeypatch, server.database_url, "switch") == 2
    assert state(server) == "active"
    server.call(db.execute("DELETE FROM flock_instances WHERE id = $1", replica))
    assert command(monkeypatch, server.database_url, "switch") == 0
    assert state(server) == "packed"
    assert server.call(db.fetchval(TRIGGERS)) is None
    server.call(server.store.flush())
    assert not server.store.mirror_points

    points = "SELECT count(*) FROM metric_points"
    before = server.call(db.fetchval(points))
    with closing(server.client()) as api:
        api.stream("p", "r", [{"_step": 18, "loss": -18}], offset=22)
        assert api.run_history("p", "r", keys="loss", max_points=0)["loss"]["x"][-2:] == [17, 18]
        # A chunk write that mirrors nothing, as releases before 037 made, is fine now.
        server.call(db.execute("UPDATE series_chunks SET n = n WHERE key = 'loss'"))
        assert api.delete("/api/v1/projects/flock/p/runs/other").status in (200, 204)
    server.call(server.store.flush())
    assert server.call(db.fetchval(points)) == before
    assert command(monkeypatch, server.database_url, "check") == 0  # nothing to compare


def test_a_new_replica_starting_after_the_switch_writes_no_points(make_flock: Flocks) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    with closing(server.client()) as api:
        api.stream("p", "r", [{"_step": 14, "loss": 1}], offset=14)

    async def switch() -> None:
        conn = await asyncpg.connect(server.database_url)
        try:
            with pytest.raises(curve_migration.SwitchRefused, match="compare every series"):
                await curve_migration.switch(conn)
            assert await curve_migration.switch(conn, checked=True) == "packed"
        finally:
            await conn.close()

    asyncio.run(switch())
    restarted = make_flock(reuse=server)
    assert not restarted.store.mirror_points
    before = asyncio.run(curves_037.points(server.database_url, "r", "loss"))
    with closing(restarted.client()) as api:
        api.stream("p", "r", [{"_step": 15, "loss": 2}], offset=15)
        assert api.run_history("p", "r", keys="loss")["loss"]["y"][-2:] == [1, 2]
    assert asyncio.run(curves_037.points(server.database_url, "r", "loss")) == before


OVERLAP = (
    "INSERT INTO series_chunks SELECT run_pk, stream, key, 2, 1, '\\x0000000000000000' "
    "FROM series_chunks WHERE key = 'loss'"
)
BITS = {
    # Signed zero, a subnormal, infinities and NaNs with different payloads.
    "loss": [0x8000000000000000, 1, 0x7FF0000000000000, 0xFFF0000000000000],
    "nan": [0x7FF8000000000042, 0x7FF0000000000001, 0x7FF8000000000000, 0],
}


@pytest.mark.parametrize(
    ("change", "key", "reason", "line"),
    [
        ("UPDATE metric_points SET value = '0' WHERE line = 0 AND {series}", "loss", "points", 0),
        ("UPDATE metric_points SET value = 'NaN' WHERE line = 0 AND {series}", "nan", "points", 0),
        ("DELETE FROM metric_points WHERE line = 3 AND {series}", "loss", "counts", 3),
        (
            "INSERT INTO metric_points SELECT series_id, 42, 1 FROM run_metrics WHERE key = 'loss'",
            "loss",
            "counts",
            42,
        ),
        ("DELETE FROM series_chunks WHERE key = 'nan'", "nan", "no packed chunk", 0),
        (
            OVERLAP,
            "loss",
            "overlap",
            None,
        ),
        ("UPDATE series_chunks SET n = 3 WHERE key = 'loss'", "loss", "bytes for 3", None),
    ],
)
def test_parity_reports_each_differing_series(
    make_flock: Flocks,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    key: str,
    reason: str,
    line: int | None,
) -> None:
    old = make_flock()
    with closing(old.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"loss": 1, "nan": 1} for _ in range(4)])
    # Exact bits the JSON lines can't carry, as 037's copy test wrote them.
    for name, bits in BITS.items():
        old.call(
            old.store.db.execute(
                "UPDATE series_chunks SET data = $1 WHERE key = $2",
                struct.pack(f"<{len(bits)}Q", *bits),
                name,
            )
        )
    server = upgrade(make_flock, old)
    assert mismatches(server.database_url) == []  # every bit copied
    series = f"series_id = (SELECT series_id FROM run_metrics WHERE key = '{key}')"
    execute(server.database_url, change.format(series=series))
    (found,) = mismatches(server.database_url)
    assert (found.run, found.stream, found.key, found.line) == ("flock/p/r", "history", key, line)
    assert reason in found.reason
    assert command(monkeypatch, server.database_url, "switch") == 1
    assert state(server) == "active"
    assert server.store.mirror_points


def test_check_reads_runs_in_batches_and_resumes(make_flock: Flocks) -> None:
    old = make_flock()
    with closing(old.client()) as api:
        for i in range(5):
            api.create_run("p", f"r{i}")
            api.stream("p", f"r{i}", [{"loss": i + j} for j in range(i + 1)])
    server = upgrade(make_flock, old)

    async def batches(**options: Any) -> list[tuple[int, int, int, int]]:
        conn = await asyncpg.connect(server.database_url)
        try:
            return [
                (b.last_run, b.runs, b.series, b.points)
                async for b in curve_migration.check(conn, **options)
            ]
        finally:
            await conn.close()

    assert asyncio.run(batches(runs=2)) == [(2, 2, 2, 3), (4, 2, 2, 7), (5, 1, 1, 5)]
    assert asyncio.run(batches(runs=2, after=3)) == [(5, 2, 2, 9)]


def test_an_unfinished_copy_ends_when_this_release_starts(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old, "copying")
    db = server.store.db
    assert state(server) == "packed"
    assert not server.store.mirror_points
    assert server.call(db.fetchval(TRIGGERS)) is None
    pending = server.call(db.fetchval("SELECT count(*) FROM curve_migration_pending"))
    with closing(server.client()) as api:
        api.stream("p", "r", [{"_step": 14, "loss": 5}], offset=14)
        assert api.run_history("p", "r", keys="loss", max_points=0)["loss"]["x"][-1] == 14
    server.call(server.store.flush())
    assert server.call(db.fetchval("SELECT count(*) FROM curve_migration_pending")) == pending
    assert command(monkeypatch, server.database_url, "switch") == 0


def test_the_journal_lets_a_packed_database_through(make_flock: Flocks) -> None:
    """0035's journal: a database recorded `packed` with the trigger still in place (set by
    hand, say) takes chunk writes that mirror nothing, without queuing them."""
    old = make_flock()
    log_runs(old)
    old.stop()
    asyncio.run(curves_037.install(old.database_url))

    async def run() -> int:
        conn = await asyncpg.connect(old.database_url)
        try:
            with pytest.raises(asyncpg.RaiseError, match="migration-aware"):
                await conn.execute("UPDATE series_chunks SET n = n WHERE key = 'loss'")
            await conn.execute("UPDATE meta SET value = 'packed' WHERE key = 'curve_storage'")
            await conn.execute("UPDATE series_chunks SET n = n WHERE key = 'loss'")
            return await conn.fetchval("SELECT count(*) FROM curve_migration_pending")
        finally:
            await conn.close()

    assert asyncio.run(run()) == 0


def test_the_037_fixture_is_timescale_on_the_timescale_image(make_flock: Flocks) -> None:
    """On the TimescaleDB image, the upgrade tests start from prod's layout: a hypertable
    with continuous aggregates."""
    server = make_flock()
    server.stop()
    if not asyncio.run(curves_037.install(server.database_url)):
        pytest.skip("requires the TimescaleDB test image")
    restarted = make_flock(reuse=server)
    found = restarted.call(
        restarted.store.db.fetchrow(
            "SELECT (SELECT count(*) FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'metric_points'), (SELECT count(*) FROM "
            "timescaledb_information.continuous_aggregates)"
        )
    )
    assert tuple(found) == (1, 2)
