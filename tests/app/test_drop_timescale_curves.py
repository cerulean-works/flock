"""The contract that drops 037's TimescaleDB curve storage once packed chunks are the only
curve store (design 044, D294). On the TimescaleDB image the database starts as prod's: a
hypertable with its continuous aggregates."""

import asyncio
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

CONTRACT = "0036_drop_timescale_curves.contract"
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
# What 044's switch (D289) did to an `active` database, before this release.
SWITCH = """
    DROP TRIGGER journal_curve_chunk ON series_chunks;
    DROP TRIGGER remove_points ON run_metrics;
    DROP TRIGGER truncate_points ON run_metrics;
    DROP TRIGGER retire_blocks ON run_metrics;
    DROP TRIGGER clear_blocks ON run_metrics;
    UPDATE meta SET value = 'packed' WHERE key = 'curve_storage';
"""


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
    assert contract(url)[-1] == CONTRACT
    assert left(url) == {
        "tables": [],
        "functions": [],
        "columns": [],
        "state": None,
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
    assert contract(url)[-1] == CONTRACT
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
    assert CONTRACT not in query(url, "SELECT array_agg(version) FROM schema_migrations")
    execute(url, SWITCH)
    assert contract(url)[-1] == CONTRACT
    server = make_flock(reuse=old)
    assert curve(server, "r") == [i / 3 for i in range(10)]


def test_timescaledb_can_go_with_the_api_stopped(make_flock: Flocks) -> None:
    """The contract leaves the extension (D295): dropping it would break the open sessions
    that loaded it. With the API stopped, nothing of Flock's needs it any more."""
    old, hyper = from_037(make_flock, "packed")
    if not hyper:
        pytest.skip("requires the TimescaleDB test image")
    url = old.database_url
    assert contract(url)[-1] == CONTRACT
    assert query(url, "SELECT count(*) FROM timescaledb_information.hypertables") == 0
    execute(url, "DROP EXTENSION timescaledb")
    server = make_flock(reuse=old)
    log(server, "r", range(10, 11))
    assert curve(server, "r") == [i / 3 for i in range(11)]
