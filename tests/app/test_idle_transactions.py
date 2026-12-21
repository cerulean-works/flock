"""No transaction stays open while Flock waits on file storage (045, D298, D299): PostgreSQL
ends a session idle in a transaction for 5 minutes. These flocks' databases end it after 1s."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest

from app.api.src.core.errors import NotFound
from app.api.src.core.store import ImportedRun, Store
from app.api.src.db.timeouts import lift_idle_timeout
from tests.app.conftest import HELD_TRANSACTIONS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tests.app.conftest import Flocks, FlockServer

IDLE = 1.0  # the databases' idle_in_transaction_session_timeout, in seconds
STALL = 2.5  # how long storage stalls: longer than IDLE
# Into a stall, no session has been idle in a transaction for HELD seconds: checked before
# IDLE, when PostgreSQL would have ended such a session.
CHECK, HELD = 0.6, 0.3


def short_idle_flock(make_flock: Flocks) -> FlockServer:
    return make_flock(
        database_url=make_flock.postgres.create(idle_in_transaction_session_timeout=f"{IDLE}s")
    )


async def held_transactions(store: Store) -> int:
    """Sessions of the flock's database holding a transaction open across a wait."""
    return await store.db.fetchval(HELD_TRANSACTIONS, HELD)


def stall_puts(
    store: Store, during: Callable[[int, str], Awaitable[None]] | None = None
) -> list[int]:
    """Makes each run file write wait ``STALL`` seconds before it lands, checking meanwhile
    that no transaction is open; returns the run pks written to."""
    put = store.files.put
    written: list[int] = []

    async def stalled(run_pk: int, name: str, data: bytes) -> None:
        written.append(run_pk)
        await asyncio.sleep(CHECK)
        assert await held_transactions(store) == 0
        await asyncio.sleep(STALL - CHECK)
        if during is not None:
            await during(run_pk, name)
        await put(run_pk, name, data)

    store.files.put = stalled  # ty: ignore[invalid-assignment]
    return written


def test_a_run_file_is_written_with_no_transaction_open(make_flock: Flocks) -> None:
    server = short_idle_flock(make_flock)
    store = server.store
    server.client().create_run("p", "r")
    run = server.call(store.get_run("flock", "p", "r"))
    stall_puts(store)

    server.call(store.save_file(run, "config.yaml", b"lr: 0.1\n"))
    server.call(
        store.save_file(run, "wandb-metadata.json", b'{"gpu": "NVIDIA H100", "gpu_count": 8}')
    )

    assert server.call(store.read_file(run, "config.yaml")) == b"lr: 0.1\n"
    names = server.call(
        store.db.fetch("SELECT name FROM run_files WHERE run_pk = $1 ORDER BY name", run.pk)
    )
    assert [r["name"] for r in names] == ["config.yaml", "wandb-metadata.json"]
    gpus = server.call(
        store.db.fetchrow("SELECT gpu_type, gpu_count FROM runs WHERE pk = $1", run.pk)
    )
    assert gpus["gpu_type"] is not None
    assert gpus["gpu_count"] == 8


def test_a_run_file_of_a_run_purged_meanwhile_is_removed(make_flock: Flocks) -> None:
    server = make_flock()
    store = server.store
    server.client().create_run("p", "r")
    run = server.call(store.get_run("flock", "p", "r"))
    server.call(store.save_file(run, "old.txt", b"old"))

    async def purge(run_pk: int, name: str) -> None:
        # The run's purge: its row goes, then its files, before this write lands.
        await store.db.execute("DELETE FROM runs WHERE pk = $1", run_pk)
        await store.files.delete_runs([run_pk])

    stall_puts(store, purge)
    with pytest.raises(NotFound):
        server.call(store.save_file(run, "new.txt", b"new"))
    assert run.pk not in server.call(store.files.runs())


def test_a_run_file_of_a_deleted_run_is_refused(make_flock: Flocks) -> None:
    server = make_flock()
    store = server.store
    server.client().create_run("p", "r")
    run = server.call(store.get_run("flock", "p", "r"))
    server.call(store.db.execute("UPDATE runs SET deleted_at = now() WHERE pk = $1", run.pk))
    written = stall_puts(store)
    with pytest.raises(NotFound):
        server.call(store.save_file(run, "config.yaml", b"x"))
    assert written == []  # refused before anything was written


def imported(name: str, **fields: Any) -> ImportedRun:
    now = time.time()
    return ImportedRun(
        name=name,
        display_name=name,
        state="finished",
        created_at=now - 60,
        heartbeat_at=now,
        history=['{"_step": 0, "loss": 1.0}'],
        **fields,
    )


def test_an_imported_run_s_files_are_written_with_no_transaction_open(
    make_flock: Flocks,
) -> None:
    server = short_idle_flock(make_flock)
    store = server.store
    project = server.call(store.ensure_project("flock", "p"))
    written = stall_puts(store)

    run = server.call(store.import_run(project, imported("r", files={"config.yaml": b"a: 1\n"})))
    assert run is not None
    assert written == [run.pk]
    assert server.call(store.read_file(run, "config.yaml")) == b"a: 1\n"
    # Imported again (an import resuming): nothing is written.
    assert server.call(store.import_run(project, imported("r", files={"x": b"x"}))) is None
    assert written == [run.pk]


def test_an_imported_run_that_lost_its_name_leaves_no_files(make_flock: Flocks) -> None:
    server = make_flock()
    store = server.store
    project = server.call(store.ensure_project("flock", "p"))

    async def taken(run_pk: int, name: str) -> None:
        # Another import of the same run gets in first, while the files are written.
        assert await store.import_run(project, imported("r")) is not None

    written = stall_puts(store, taken)
    assert server.call(store.import_run(project, imported("r", files={"a.txt": b"a"}))) is None
    (reserved,) = written
    assert reserved not in server.call(store.files.runs())
    run = server.call(store.get_run("flock", "p", "r"))
    assert run.pk != reserved


def test_the_file_sweep_leaves_an_import_s_files_alone(make_flock: Flocks) -> None:
    """The sweep for files of runs that don't exist runs while an import writes its files,
    under a pk with no run yet (D298)."""
    server = make_flock()
    store = server.store
    project = server.call(store.ensure_project("flock", "p"))
    swept: list[int] = []

    async def sweep(run_pk: int, name: str) -> None:
        swept.append(await store._sweep_files())

    stall_puts(store, sweep)
    files = {"a.txt": b"a", "b.txt": b"b"}
    run = server.call(store.import_run(project, imported("r", files=files)))
    assert run is not None
    assert swept == [0, 0]
    for name, content in files.items():
        assert server.call(store.read_file(run, name)) == content
    assert server.call(store.db.fetch("SELECT * FROM run_pk_reservations")) == []


def test_the_file_sweep_removes_files_of_an_import_that_died(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def wait(store: Store) -> None:
        await asyncio.Event().wait()

    # No background rounds: the server's first one sweeps too, and may get there first.
    monkeypatch.setattr(Store, "_work_loop", wait)
    server = make_flock()
    store = server.store
    pk = server.call(
        store.db.fetchval(
            "INSERT INTO run_pk_reservations (pk, reserved_at) VALUES "
            "(nextval(pg_get_serial_sequence('runs', 'pk')), now() - interval '2 days') "
            "RETURNING pk"
        )
    )
    server.call(store.files.put(pk, "a.txt", b"a"))
    assert server.call(store._sweep_files()) == 1
    assert pk not in server.call(store.files.runs())
    assert server.call(store.db.fetch("SELECT * FROM run_pk_reservations")) == []


def test_lifting_the_idle_timeout_keeps_a_transaction_alive(make_flock: Flocks) -> None:
    """What dataset and model moves rely on (D299)."""
    server = short_idle_flock(make_flock)
    pool = server.store.db.pool

    async def idle(lift: bool) -> int:
        async with pool.acquire() as conn, conn.transaction():
            if lift:
                await lift_idle_timeout(conn)
            await asyncio.sleep(STALL)
            return await conn.fetchval("SELECT 1")

    assert server.call(idle(lift=True)) == 1
    with pytest.raises((asyncpg.PostgresError, asyncpg.InterfaceError, ConnectionError)):
        server.call(idle(lift=False))
    # The setting went with the transaction: the pool's connections time out again.
    with pytest.raises((asyncpg.PostgresError, asyncpg.InterfaceError, ConnectionError)):
        server.call(idle(lift=False))
