"""What keeps one busy part of the API from taking the database from every other (036)."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING

import asyncpg

from tests.app.utils import history_rows

if TYPE_CHECKING:
    from tests.app.conftest import Flocks


def test_writes_beyond_the_cap_wait_while_reads_go_through(make_flock: Flocks) -> None:
    flock = make_flock(write_connections=2)
    api = flock.client()
    api.create_run("p", "r")
    writers = flock.store._writers

    async def take_every_slot() -> None:
        for _ in range(2):
            await writers.acquire()

    flock.call(take_every_slot())  # two runs' writes in progress
    done = threading.Event()

    def write() -> None:
        writer = flock.client()
        try:
            writer.stream("p", "r", history_rows(5, loss=float))
        finally:
            writer.close()
            done.set()

    thread = threading.Thread(target=write)
    thread.start()
    try:
        time.sleep(0.3)
        assert not done.is_set()  # a third write waits for a slot
        assert api.runs("p")["total"] == 1  # reads don't
        assert len(api.run_history("p", "r")) == 0
    finally:

        async def release() -> None:
            writers.release()
            writers.release()

        flock.call(release())
        thread.join(10)
    assert done.is_set()
    assert api.run_history("p", "r")["loss"]["y"] == [0.0, 1.0, 2.0, 3.0, 4.0]


def test_a_request_without_a_free_connection_is_answered_503(make_flock: Flocks) -> None:
    flock = make_flock(pool_size=2, pool_acquire_timeout=0.3)
    api = flock.client()
    api.create_run("p", "r")
    pool = flock.store.db.pool

    async def take(n: int) -> list:
        return [await pool.acquire(timeout=5) for _ in range(n)]

    held = flock.call(take(2))  # every connection busy
    try:
        start = time.monotonic()
        resp = api.post("/api/v1/projects/flock/p/runs/query", {})
        assert resp.status == 503, resp.body
        assert time.monotonic() - start < 5
        assert api.get("/healthz").status == 200  # the process itself is fine
    finally:

        async def release() -> None:
            for conn in held:
                await pool.release(conn)

        flock.call(release())
    assert api.runs("p")["total"] == 1


def test_starting_isn_t_held_to_the_statement_limit(make_flock: Flocks) -> None:
    """What Flock awaits before it serves may wait longer than a request's statement, on a busy
    database say, rather than end the process."""
    url = make_flock.postgres.create()
    locked = threading.Event()

    async def hold() -> None:
        conn = await asyncpg.connect(url)
        try:
            async with conn.transaction():
                await conn.execute("LOCK TABLE org_imports, hf_imports, dataset_jobs")
                locked.set()
                await asyncio.sleep(1)
        finally:
            await conn.close()

    holder = threading.Thread(target=lambda: asyncio.run(hold()))
    holder.start()
    try:
        assert locked.wait(10)
        flock = make_flock(database_url=url, statement_timeout=0.3)
    finally:
        holder.join(10)
    assert flock.client().get("/api/v1/me").status == 200


def test_a_statement_over_the_limit_is_cancelled(make_flock: Flocks) -> None:
    flock = make_flock(statement_timeout=0.3)
    api = flock.client()
    api.create_run("p", "r")
    locked = asyncio.Event()

    async def lock_runs(release: threading.Event) -> None:
        # Another client (a migration, say) holds a lock every read of runs waits for.
        conn = await asyncpg.connect(flock.database_url)
        try:
            async with conn.transaction():
                await conn.execute("LOCK TABLE runs IN ACCESS EXCLUSIVE MODE")
                locked.set()
                while not release.is_set():
                    await asyncio.sleep(0.02)
        finally:
            await conn.close()

    release = threading.Event()
    holder = asyncio.run_coroutine_threadsafe(lock_runs(release), flock.loop)
    try:
        while not locked.is_set():
            time.sleep(0.01)
        start = time.monotonic()
        resp = api.post("/api/v1/projects/flock/p/runs/query", {})
        assert resp.status == 503, resp.body
        assert time.monotonic() - start < 5
    finally:
        release.set()
        holder.result(10)
    assert api.runs("p")["total"] == 1

    # Background work isn't held to the requests' limit.
    async def slow_purge_statement() -> int:
        async with flock.store.db.pool.acquire() as conn, conn.transaction():
            await conn.execute(flock.store.NO_STATEMENT_TIMEOUT)
            return await conn.fetchval("SELECT 1 FROM pg_sleep(0.5)")

    assert flock.call(slow_purge_statement()) == 1
