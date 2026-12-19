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
# 037's triggers, which the switch leaves for contract 0036 (D289).
TIMESCALE_TRIGGERS = [
    "clear_blocks",
    "journal_curve_chunk",
    "remove_points",
    "retire_blocks",
    "truncate_points",
]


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
    # Only `meta` changed: the triggers stay until contract 0036 (D289).
    assert server.call(db.fetchval(TRIGGERS)) == TIMESCALE_TRIGGERS
    server.call(server.store.flush())
    assert not server.store.mirror_points

    before = asyncio.run(curves_037.points(server.database_url, "r", "loss"))
    with closing(server.client()) as api:
        api.stream("p", "r", [{"_step": 18, "loss": -18}], offset=22)
        assert api.run_history("p", "r", keys="loss", max_points=0)["loss"]["x"][-2:] == [17, 18]
        # A chunk write that mirrors nothing, as releases before 037 made, is fine now.
        server.call(db.execute("UPDATE series_chunks SET n = n WHERE key = 'loss'"))
        assert api.delete("/api/v1/projects/flock/p/runs/other").status in (200, 204)
    server.call(server.store.flush())
    assert asyncio.run(curves_037.points(server.database_url, "r", "loss")) == before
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


def test_the_check_logs_its_progress_and_result(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = make_flock()
    with closing(old.client()) as api:
        for i in range(5):
            api.create_run("p", f"r{i}")
            api.stream("p", f"r{i}", [{"loss": i + j} for j in range(i + 1)])
    server = upgrade(make_flock, old)
    execute(
        server.database_url,
        "UPDATE metric_points SET value = value + 1 WHERE line = 0 AND series_id = "
        "(SELECT series_id FROM run_metrics WHERE run_pk = 2)",
    )
    monkeypatch.setattr(curve_migration, "PROGRESS_EVERY", 0.0)

    async def run() -> curve_migration.Checked:
        conn = await asyncpg.connect(server.database_url)
        try:
            return await curve_migration.check_all(conn, runs=2)
        finally:
            await conn.close()

    with caplog.at_level("INFO", logger=curve_migration.log.name):
        found = asyncio.run(run())
    assert found.differences == 1
    lines = [r for r in caplog.records if r.getMessage().startswith("checked ")]
    fields = []
    for record in lines:
        assert isinstance(record.args, dict)  # named fields, not positional ones
        fields.append({k: v for k, v in record.args.items() if k != "seconds"})
    assert fields == [
        {"runs": 2, "last_run": 2, "series": 2, "points": 3, "mismatches": 1},
        {"runs": 4, "last_run": 4, "series": 4, "points": 10, "mismatches": 1},
        {"runs": 5, "last_run": 5, "series": 5, "points": 15, "mismatches": 1},
        {"runs": 5, "series": 5, "points": 15, "mismatches": 1},
    ]
    assert lines[1].getMessage() == (
        "checked 4 runs (through run 4), 4 series, 10 points, 1 mismatches; resume with --after 4"
    )
    assert lines[-1].getMessage().startswith("checked 5 runs, 5 series and 15 points in ")
    assert lines[-1].getMessage().endswith(" s: 1 mismatches")


def test_an_unfinished_copy_ends_when_this_release_starts(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old, "copying")
    db = server.store.db
    assert state(server) == "packed"
    assert not server.store.mirror_points
    assert server.call(db.fetchval(TRIGGERS)) == TIMESCALE_TRIGGERS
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


def test_a_stale_older_replica_blocks_the_switch_until_ignored(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replica of a release before 0035 that missed its heartbeats may still serve
    `metric_points`: only an operator can tell a crashed one's row apart (D289)."""
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url
    replica = older_replica(url)
    execute(
        url, f"UPDATE flock_instances SET seen_at = now() - interval '1 day' WHERE id = '{replica}'"
    )
    assert command(monkeypatch, url, "switch") == 2
    assert state(server) == "active"
    with pytest.raises(SystemExit):
        command(monkeypatch, url, "check", "--ignore-instance", str(replica))
    assert command(monkeypatch, url, "switch", "--ignore-instance", str(replica)) == 0
    assert state(server) == "packed"


def test_the_switch_waits_for_no_table_lock(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writers hold their tables while the switch records `packed`: it changes `meta` alone,
    so neither waits for the other."""
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url

    async def run() -> int:
        writer = await asyncpg.connect(url)
        try:
            async with writer.transaction():
                await writer.execute(
                    "LOCK TABLE runs, run_metrics, series_chunks IN ROW EXCLUSIVE MODE"
                )
                monkeypatch.setenv("FLOCK_DATABASE_URL", url)
                return await curve_migration.main(["switch"])
        finally:
            await writer.close()

    started = time.monotonic()
    assert asyncio.run(run()) == 0
    assert time.monotonic() - started < 4  # under the switch's 5 s lock timeout
    assert state(server) == "packed"


def test_a_switch_that_cant_get_its_lock_says_so_after_the_check(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url
    monkeypatch.setattr(curve_migration, "LOCK_TIMEOUT", "100ms")
    monkeypatch.setattr(curve_migration, "ATTEMPTS", 2)
    monkeypatch.setattr(curve_migration, "RETRY_DELAY", 0.05)

    async def run() -> int:
        holder = await asyncpg.connect(url)
        try:
            await holder.execute("SELECT pg_advisory_lock($1)", curve_migration.LOCK)
            monkeypatch.setenv("FLOCK_DATABASE_URL", url)
            return await curve_migration.main(["switch"])
        finally:
            await holder.close()

    assert asyncio.run(run()) == 3
    assert state(server) == "active"
    assert command(monkeypatch, url, "switch") == 0


def test_a_check_must_cover_every_run(make_flock: Flocks, monkeypatch: pytest.MonkeyPatch) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url
    with pytest.raises(SystemExit):
        command(monkeypatch, url, "switch", "--runs", "0")

    async def run() -> tuple[int, int]:
        conn = await asyncpg.connect(url)
        try:
            with pytest.raises(ValueError, match="at least one run"):
                await anext(curve_migration.check(conn, runs=0))
            pks = [pk for (pk,) in await conn.fetch("SELECT pk FROM runs ORDER BY pk")]
            last = pks[-1]
            return (
                await curve_migration.unchecked(conn, last, pks),
                await curve_migration.unchecked(conn, last, pks[:1]),
            )
        finally:
            await conn.close()

    assert asyncio.run(run()) == (0, 1)
    assert state(server) == "active"


def test_mismatches_past_the_limit_are_only_counted(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url
    execute(url, "UPDATE metric_points SET value = value + 1 WHERE line = 0")

    async def run() -> curve_migration.Checked:
        conn = await asyncpg.connect(url)
        try:
            return await curve_migration.check_all(conn, runs=1, max_mismatches=2)
        finally:
            await conn.close()

    found = asyncio.run(run())
    assert len(found.mismatches) == 2 and all(m.line == 0 for m in found.mismatches)
    assert found.more > 0
    assert command(monkeypatch, url, "check", "--max-mismatches", "0") == 1
    assert command(monkeypatch, url, "switch") == 1


def test_a_purge_in_active_storage_keeps_parity(make_flock: Flocks) -> None:
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    with closing(server.client()) as api:
        assert api.delete("/api/v1/projects/flock/p/runs/other").status in (200, 204)
    server.call(server.store.flush())
    db = server.store.db
    assert server.call(db.fetchval("SELECT count(*) FROM runs WHERE name = 'other'")) == 0
    orphans = (
        "SELECT count(*) FROM metric_points p "
        "WHERE NOT EXISTS (SELECT FROM run_metrics m WHERE m.series_id = p.series_id)"
    )
    assert server.call(db.fetchval(orphans)) == 0
    assert mismatches(server.database_url) == []


def test_settle_keeps_a_state_the_switch_refused(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older replica's copy can publish `active` between settle's read and its switch."""
    old = make_flock()
    old.stop()
    asyncio.run(curves_037.install(old.database_url, "copying"))

    async def refused(conn: asyncpg.Connection, **_: Any) -> str:
        raise curve_migration.SwitchRefused("compare every series first", "active")

    monkeypatch.setattr(curve_migration, "switch", refused)

    async def run() -> str | None:
        pool = await asyncpg.create_pool(old.database_url, min_size=1, max_size=1)
        try:
            return await curve_migration.settle(pool)
        finally:
            await pool.close()

    assert asyncio.run(run()) == "active"


def test_the_previous_release_still_works_after_the_switch(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rollback after the switch: the release before reads chunks on `packed` and still
    writes points, which the journal lets through and nothing reads (D289)."""
    old = make_flock()
    log_runs(old)
    server = upgrade(make_flock, old)
    url = server.database_url
    assert curves_037.OldRelease.reads_points("active")
    assert command(monkeypatch, url, "switch") == 0
    assert not curves_037.OldRelease.reads_points(state(server))
    assert curves_037.OldRelease.mirrors(state(server))
    asyncio.run(curves_037.old_write(url, "r", "loss", 30, 7.5))
    assert asyncio.run(curves_037.points(url, "r", "loss"))[-1][0] == 30
    run = server.call(server.store.get_run("flock", "p", "r"))
    assert run is not None
    (hist,) = server.call(server.store.histories([run], ["loss"]))
    assert (int(hist.series["loss"].rows[-1]), float(hist.series["loss"].vals[-1])) == (30, 7.5)
