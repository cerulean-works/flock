"""No transaction stays open while Flock waits on file storage (045, D298, D299): PostgreSQL
ends a session idle in a transaction for 5 minutes. These flocks' databases end it after 1s."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest

from app.api.src.core.errors import BadGateway, NotFound
from app.api.src.core.store import ImportedRun
from app.api.src.db.timeouts import lift_idle_timeout
from tests.app.conftest import HELD_TRANSACTIONS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from app.api.src.core.store import Org, Store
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

    async def stalled(org: Org, run_pk: int, name: str, data: bytes) -> None:
        written.append(run_pk)
        await asyncio.sleep(CHECK)
        assert await held_transactions(store) == 0
        await asyncio.sleep(STALL - CHECK)
        if during is not None:
            await during(run_pk, name)
        await put(org, run_pk, name, data)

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
        await store.files.delete(1, run_pk)

    stall_puts(store, purge)
    with pytest.raises(NotFound):
        server.call(store.save_file(run, "new.txt", b"new"))
    assert server.run_files(run.pk) == []


def test_a_run_file_landing_as_the_run_s_purge_ends_is_removed(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The purge has emptied the folder but not left the queue when the file lands and is
    queued itself: the purge must not take that off as done."""
    server = make_flock()
    store = server.store
    server.client().create_run("p", "r")
    run = server.call(store.get_run("flock", "p", "r"))
    org = server.call(store.org("flock"))
    delete = store.files.delete
    landed = []

    async def late(org_pk: int, run_pk: int) -> None:
        await delete(org_pk, run_pk)
        if not landed:
            landed.append(run_pk)
            await store.files.put(org, run_pk, "late.txt", b"late")
            monkeypatch.setattr(
                store.files, "delete", down
            )  # the upload's own removal fails, so only the queue is left
            await store._discard_files(org, run_pk)
            monkeypatch.setattr(store.files, "delete", late)

    async def down(org_pk: int, run_pk: int) -> None:
        raise BadGateway("down")

    monkeypatch.setattr(store.files, "delete", late)
    server.call(store.delete_runs(run.project, [run], force=True))
    server.call(store.work())
    assert landed == [run.pk]
    assert server.run_files(run.pk) == []


def test_a_run_whose_files_can_t_be_removed_holds_up_no_other(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = make_flock()
    store = server.store
    org = server.call(store.org("flock"))
    for pk in (101, 102, 103):
        server.call(store.files.put(org, pk, "a", b"a"))
        server.call(
            store.db.execute("INSERT INTO run_file_purges (run_pk, org_pk) VALUES ($1, 1)", pk)
        )
    delete = store.files.delete

    async def broken(org_pk: int, run_pk: int) -> None:
        if run_pk == 101:
            raise BadGateway("refused")
        await delete(org_pk, run_pk)

    monkeypatch.setattr(store.files, "delete", broken)
    server.call(store.work())
    server.call(store.work())
    assert [server.run_files(pk) for pk in (101, 102, 103)] == [["a"], [], []]
    left = server.call(store.db.fetch("SELECT run_pk FROM run_file_purges"))
    assert [row[0] for row in left] == [101]


def test_a_deleted_org_gets_no_bucket_back(
    make_flock: Flocks, wait_for: Callable[..., Any]
) -> None:
    """An upload that was under way when the org went finds no bucket, and must not make one:
    the org's row couldn't be deleted then."""
    server = make_flock()
    store = server.store
    api = server.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    org = server.call(store.org("lab"))
    server.call(store.delete_org(org, force=True))
    unpurged = "SELECT count(*) FROM s3_buckets WHERE deleted_at IS NOT NULL AND purged_at IS NULL"
    wait_for(lambda: server.call(store.db.fetchval(unpurged)) == 0)
    with pytest.raises(NotFound):
        server.call(store.files.put(org, 7, "a.txt", b"a"))
    assert server.run_files(7, org.pk) == []
    server.call(store.work())
    assert not server.call(store.db.fetch("SELECT * FROM orgs WHERE pk = $1", org.pk))


def test_a_run_file_the_s3_server_refuses_is_a_502(make_flock: Flocks) -> None:
    server = make_flock()
    store = server.store
    server.client().create_run("p", "r")
    run = server.call(store.get_run("flock", "p", "r"))
    server.s3.client().delete_bucket(Bucket=f"{server.bucket_prefix}00001-flock-runs")
    with pytest.raises(BadGateway):  # not NotFound: the client would give up on the run
        server.call(store.save_file(run, "a.txt", b"a"))
    assert not server.call(store.db.fetch("SELECT * FROM run_files WHERE run_pk = $1", run.pk))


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
    assert server.run_files(reserved) == []
    run = server.call(store.get_run("flock", "p", "r"))
    assert run.pk != reserved


def test_background_work_leaves_an_import_s_files_alone(make_flock: Flocks) -> None:
    """It runs while an import writes its files, under a pk with no run yet (D298)."""
    server = make_flock()
    store = server.store
    project = server.call(store.ensure_project("flock", "p"))

    async def work(run_pk: int, name: str) -> None:
        await store.work()

    stall_puts(store, work)
    files = {"a.txt": b"a", "b.txt": b"b"}
    run = server.call(store.import_run(project, imported("r", files=files)))
    assert run is not None
    for name, content in files.items():
        assert server.call(store.read_file(run, name)) == content
    assert server.call(store.db.fetch("SELECT * FROM run_pk_reservations")) == []


def test_files_of_an_import_that_died_are_removed(
    make_flock: Flocks, wait_for: Callable[..., Any]
) -> None:
    server = make_flock()
    store = server.store
    pk = server.call(
        store.db.fetchval(
            "INSERT INTO run_pk_reservations (pk, org_pk, reserved_at) VALUES "
            "(nextval(pg_get_serial_sequence('runs', 'pk')), 1, now() - interval '2 days') "
            "RETURNING pk"
        )
    )
    org = server.call(store.org("flock"))
    server.call(store.files.put(org, pk, "a.txt", b"a"))
    server.call(store.work())
    wait_for(lambda: not server.run_files(pk))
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
