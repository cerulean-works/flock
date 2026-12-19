"""The contracts that drop 037's TimescaleDB curve storage once packed chunks are the only
curve store (design 044, D294): 0036 detaches it from the tables writes use, 0037 drops the
rest. On the TimescaleDB image the database starts as prod's: a hypertable with its
continuous aggregates."""

import asyncio
import math
from contextlib import closing
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from app.api.src.core.store import Store
from app.api.src.db.migrate import Migrations, SchemaError
from app.api.src.settings import Settings
from tests.app import curves_037
from tests.app.conftest import Flocks, FlockServer

CONTRACTS = ["0036_detach_timescale_curves.contract", "0037_drop_timescale_curves.contract"]
MIGRATIONS = Path(__file__).parents[2] / "app/api/src/db/migrations"
SWITCH_LOCK = 32776859903812980  # curve_migration.LOCK in the release before (D289)
TABLES = [
    "metric_points",
    "metric_blocks",
    "metric_overviews",
    "metric_rollup_progress",
    "metric_rollup_retired",
    "metric_zoom_axes",
    "curve_migration_pending",
]
FUNCTIONS = [
    "journal_curve_chunk",
    "delete_metric_points",
    "truncate_metric_points",
    "retire_metric_blocks",
    "forget_rewound_zoom_axis",
    "install_metric_overviews",
    "pack_metric_block",
    "metric_line_now",
]
# What 044's switch (D289) does to an `active` database, with the release before this one:
# it records `packed` and leaves the triggers to 0036.
SWITCH = "UPDATE meta SET value = 'packed' WHERE key = 'curve_storage'"
# What is left of TimescaleDB's own bookkeeping for hypertables and continuous aggregates.
TIMESCALE_CATALOG = {
    "hypertables": "SELECT count(*) FROM timescaledb_information.hypertables",
    "continuous aggregates": "SELECT count(*) FROM timescaledb_information.continuous_aggregates",
    "chunks": "SELECT count(*) FROM timescaledb_information.chunks",
    "hypertable invalidations":
        "SELECT count(*) FROM _timescaledb_catalog.continuous_aggs_hypertable_invalidation_log",
    "aggregate invalidations":
        "SELECT count(*) FROM _timescaledb_catalog.continuous_aggs_materialization_invalidation_log",
}  # fmt: skip


def query(url: str, sql: str, *args: Any) -> Any:
    async def run() -> Any:
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetchval(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def execute(url: str, sql: str) -> None:
    async def run() -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(run())


def contract(url: str) -> list[str]:
    """Apply the contracts due, 0024's included, without waiting."""
    return asyncio.run(Migrations().apply_contracts(url, 0, force=True))


def catalog(url: str) -> dict[str, int]:
    return {name: query(url, sql) for name, sql in TIMESCALE_CATALOG.items()}


def left(url: str) -> dict[str, Any]:
    """What is left of 037's curve storage."""
    return {
        "tables": [t for t in TABLES if query(url, "SELECT to_regclass($1) IS NOT NULL", t)],
        "functions": query(
            url,
            "SELECT coalesce(array_agg(DISTINCT proname::text ORDER BY proname::text), '{}') "
            "FROM pg_proc WHERE proname = ANY($1::text[])",
            FUNCTIONS,
        ),
        "columns": query(
            url,
            "SELECT coalesce(array_agg(column_name::text ORDER BY column_name::text), '{}') "
            "FROM information_schema.columns WHERE (table_name, column_name) IN "
            "(('run_metrics', 'series_id'), ('flock_instances', 'mirrors_curves'))",
        ),
        "state": query(url, "SELECT value FROM meta WHERE key = 'curve_storage'"),
        "timescaledb": query(url, "SELECT EXISTS (SELECT FROM pg_extension WHERE extname = 'timescaledb')"),
    }  # fmt: skip


def log(server: FlockServer, run: str, lines: range, **options: Any) -> None:
    with closing(server.client()) as api:
        if lines.start == 0:
            api.create_run("p", run)
        rows = [{"_step": i, "loss": i / 3} for i in lines]
        api.stream("p", run, rows, offset=lines.start, **options)


def curve(server: FlockServer, run: str) -> list[float]:
    with closing(server.client()) as api:
        return api.run_history("p", run, keys="loss", max_points=0)["loss"]["y"]


def from_037(make_flock: Flocks, state: str) -> tuple[FlockServer, bool]:
    """A database with logged runs that an earlier release left in 037's ``state``, and
    whether it has TimescaleDB."""
    old = make_flock()
    log(old, "r", range(10))
    log(old, "done", range(5), complete=0)
    old.stop()
    hyper = asyncio.run(
        curves_037.install(old.database_url, "copying" if state == "copying" else "active")
    )
    if state == "packed":
        execute(old.database_url, SWITCH)
    return old, hyper  # fmt: skip


@pytest.mark.parametrize("state", ["packed", "copying"])
def test_contract_drops_037_curve_storage(make_flock: Flocks, state: str) -> None:
    old, hyper = from_037(make_flock, state)
    url = old.database_url
    if hyper:
        hypertables = query(url, "SELECT count(*) FROM timescaledb_information.hypertables")
        aggregates = query(
            url, "SELECT count(*) FROM timescaledb_information.continuous_aggregates"
        )
        assert (hypertables, aggregates) == (1, 2)  # fmt: skip
    # This release serves such a database before its contract runs.
    server = make_flock(reuse=old)
    log(server, "r", range(10, 12))
    assert left(url)["tables"] == (TABLES if hyper else [TABLES[0], *TABLES[3:]])
    assert contract(url)[-2:] == CONTRACTS
    assert left(url) == {
        "tables": [],
        "functions": [],
        "columns": [],
        "state": "dropped",
        "timescaledb": hyper,  # it stays (D295)
    }
    # The server's open connections keep working, curves stay and runs keep logging.
    assert curve(server, "r") == [i / 3 for i in range(12)]
    assert curve(server, "done") == [i / 3 for i in range(5)]
    log(server, "r", range(12, 14))
    server.call(server.store.flush())
    server.stop()
    restarted = make_flock(reuse=server)
    assert curve(restarted, "r") == [i / 3 for i in range(14)]


def test_contract_on_a_database_without_timescale_curves(make_flock: Flocks) -> None:
    server = make_flock()
    log(server, "r", range(4))
    url = server.database_url
    assert left(url)["tables"] == ["metric_zoom_axes", "curve_migration_pending"]
    assert contract(url)[-2:] == CONTRACTS
    assert {k: v for k, v in left(url).items() if k != "timescaledb"} == {
        "tables": [],
        "functions": [],
        "columns": [],
        "state": None,
    }
    log(server, "r", range(4, 6))
    assert curve(server, "r") == [i / 3 for i in range(6)]


def test_active_storage_refuses_this_release_and_the_contract(
    make_flock: Flocks, tmp_path: Path
) -> None:
    """In `active`, earlier releases' writers mirror points and this one doesn't: it won't
    start, and the contract won't run, until the switch ended it."""
    old, _ = from_037(make_flock, "active")
    url = old.database_url
    store = Store(Settings(database_url=url, files_dir=tmp_path / "files"))
    with pytest.raises(SchemaError, match="curve storage is still active"):
        asyncio.run(store.open())
    with pytest.raises(asyncpg.RaiseError, match="curve storage is still active"):
        contract(url)
    assert "metric_points" in left(url)["tables"]
    versions = query(url, "SELECT array_agg(version) FROM schema_migrations")
    assert not set(CONTRACTS) & set(versions)
    execute(url, SWITCH)
    assert contract(url)[-2:] == CONTRACTS
    server = make_flock(reuse=old)
    assert curve(server, "r") == [i / 3 for i in range(10)]


def test_timescaledb_can_go_with_the_api_stopped(make_flock: Flocks) -> None:
    """The contract leaves the extension (D295): dropping it would break the open sessions
    that loaded it. With the API stopped, nothing of Flock's needs it any more."""
    old, hyper = from_037(make_flock, "packed")
    if not hyper:
        pytest.skip("requires the TimescaleDB test image")
    url = old.database_url
    assert contract(url)[-2:] == CONTRACTS
    assert query(url, "SELECT count(*) FROM timescaledb_information.hypertables") == 0
    execute(url, "DROP EXTENSION timescaledb")
    server = make_flock(reuse=old)
    log(server, "r", range(10, 11))
    assert curve(server, "r") == [i / 3 for i in range(11)]


def test_a_prod_shaped_timescale_database(make_flock: Flocks) -> None:
    """As prod's, and more: points past the first 65,536-line hypertable chunk, both
    aggregates materialized, one chunk in the columnstore, and points written after the last
    refresh, so both invalidation logs hold rows. The contracts leave nothing of them."""
    old = make_flock()
    log(old, "r", range(10))
    with closing(old.client()) as api:
        api.create_run("p", "long")
        for first in range(0, 70_000, 10_000):
            rows = [{"_step": i, "loss": i / 3} for i in range(first, first + 10_000)]
            api.stream("p", "long", rows, offset=first, complete=0 if first == 60_000 else None)
    old.stop()
    url = old.database_url
    if not asyncio.run(curves_037.install(url, "active")):
        pytest.skip("requires the TimescaleDB test image")

    async def shape() -> None:
        conn = await asyncpg.connect(url)
        try:
            # Refreshes can't run in a transaction block: each runs on its own.
            for view in ("metric_blocks", "metric_overviews"):
                await conn.execute(f"CALL refresh_continuous_aggregate('{view}', NULL, NULL)")
            await conn.execute(
                "SELECT compress_chunk(c) FROM show_chunks('metric_points') c "
                "ORDER BY c::text LIMIT 1"
            )
            # A write mirrored after the refresh, as an earlier release's writer made one.
            await conn.execute(
                "INSERT INTO metric_points SELECT series_id, 69990 + i, -1 FROM run_metrics, "
                "generate_series(0, 9) i WHERE key = 'loss' AND run_pk = "
                "(SELECT pk FROM runs WHERE name = 'r')"
            )
        finally:
            await conn.close()

    asyncio.run(shape())
    before = catalog(url)
    assert before["hypertables"] == 1 and before["continuous aggregates"] == 2
    assert before["chunks"] >= 2
    assert query(url, "SELECT count(*) FROM metric_blocks") > 0
    assert query(url, "SELECT count(*) FROM metric_overviews") > 0
    assert (
        query(
            url,
            "SELECT count(*) FROM timescaledb_information.chunks "
            "WHERE hypertable_name = 'metric_points' AND is_compressed",
        )
        == 1
    )
    assert before["hypertable invalidations"] + before["aggregate invalidations"] > 0
    execute(url, SWITCH)
    server = make_flock(reuse=old)
    assert contract(url)[-2:] == CONTRACTS
    assert catalog(url) == dict.fromkeys(TIMESCALE_CATALOG, 0)
    assert left(url)["tables"] == []
    loss = curve(server, "long")
    assert len(loss) == 70_000 and math.isclose(loss[-1], 69_999 / 3)
    assert curve(server, "r") == [i / 3 for i in range(10)]


def test_the_contract_waits_for_a_switch_in_progress(make_flock: Flocks) -> None:
    """The switch records `packed` holding its lock: 0036 waits for it and reads the state it
    left, rather than refusing the `active` it read before."""
    old, _ = from_037(make_flock, "active")
    url = old.database_url

    async def scenario() -> list[str]:
        switch = await asyncpg.connect(url)
        try:
            async with switch.transaction():
                await switch.execute("SELECT pg_advisory_xact_lock($1)", SWITCH_LOCK)
                applying = asyncio.create_task(Migrations().apply_contracts(url, 0, force=True))
                await asyncio.sleep(1)
                assert not applying.done()
                await switch.execute(SWITCH)
            return await applying
        finally:
            await switch.close()

    assert asyncio.run(scenario())[-2:] == CONTRACTS
    assert left(url)["state"] == "dropped"


def test_dropping_the_points_takes_no_lock_writes_use(make_flock: Flocks) -> None:
    """0036 is the short part that locks the tables writes use. 0037, which drops the
    hypertable and its aggregates, goes through while a write holds them."""
    old, _ = from_037(make_flock, "packed")
    url = old.database_url
    execute(url, (MIGRATIONS / f"{CONTRACTS[0]}.sql").read_text())

    async def scenario() -> None:
        writer = await asyncpg.connect(url)
        dropper = await asyncpg.connect(url)
        try:
            async with writer.transaction():
                await writer.execute(
                    "LOCK TABLE runs, run_metrics, series_chunks, flock_instances, meta "
                    "IN ROW EXCLUSIVE MODE"
                )
                async with dropper.transaction():
                    await dropper.execute("SET LOCAL lock_timeout = '1s'")
                    await dropper.execute((MIGRATIONS / f"{CONTRACTS[1]}.sql").read_text())
        finally:
            await writer.close()
            await dropper.close()

    asyncio.run(scenario())
    assert left(url)["tables"] == []
    assert left(url)["state"] == "dropped"


@pytest.mark.parametrize(
    ("state", "refusal"),
    [
        ("active", "curve storage is still active"),
        ("packed", "0036_detach_timescale_curves has not run"),
    ],
)
def test_0037_alone_refuses_before_dropping_anything(
    make_flock: Flocks, state: str, refusal: str
) -> None:
    """Applied by hand without 0036, 0037 refuses first: on `active`, where writers still
    mirror points, and on `packed`, where 0036's triggers still use them."""
    old, _ = from_037(make_flock, state)
    url = old.database_url
    points = query(url, "SELECT count(*) FROM metric_points")
    assert points > 0
    before = left(url)
    with pytest.raises(asyncpg.RaiseError, match=refusal):
        execute(url, (MIGRATIONS / f"{CONTRACTS[1]}.sql").read_text())
    assert query(url, "SELECT count(*) FROM metric_points") == points
    assert left(url) == before
