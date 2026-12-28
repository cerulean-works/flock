import contextlib
import time
from collections.abc import AsyncGenerator
from typing import Any

import asyncpg
from asyncpg.pool import PoolAcquireContext

from app.api.src import metrics, telemetry
from app.api.src.db import backfill
from app.api.src.db.migrate import Migrations, SchemaError


class PoolTimeout(Exception):
    """No connection came free within the pool's acquire timeout."""


class TimedPool(asyncpg.Pool):
    """A pool whose every acquire, the ones ``fetch`` and ``execute`` make included, waits at
    most ``acquire_timeout`` seconds for a connection: a request that can't get one
    fails instead of joining a queue with no end."""

    acquire_timeout: float | None = None

    def acquire(self, *, timeout: float | None = None) -> PoolAcquireContext:
        return super().acquire(timeout=self.acquire_timeout if timeout is None else timeout)

    async def _acquire(self, timeout: float | None) -> Any:
        since = time.time()
        try:
            conn = await super()._acquire(timeout)
            telemetry.waited_for_connection(since)
            return conn
        except TimeoutError:
            metrics.CONNECTION_TIMEOUTS.add(1)
            raise PoolTimeout(f"no database connection came free in {timeout:g}s") from None
        finally:
            metrics.CONNECTION_WAIT.record(max(0.0, time.time() - since))


class Database:
    """The connection pool. Any number of servers share a database (D83): nothing is held in
    memory, so there is no server lock."""

    def __init__(
        self,
        dsn: str,
        min_size: int = 2,
        max_size: int = 16,
        migrations: Migrations | None = None,
        acquire_timeout: float | None = None,
        statement_timeout: float | None = None,
    ) -> None:
        """``acquire_timeout``: seconds a query waits for a pool connection. ``statement_timeout``:
        seconds a statement on a pool connection may run; migrations and backfills use
        connections of their own, and background work lifts it with ``SET LOCAL``."""
        self.dsn = dsn
        self.acquire_timeout = acquire_timeout
        self.statement_timeout = statement_timeout
        self.migrations = migrations or Migrations()
        self.min_size = min_size
        self.max_size = max_size
        self._pool: asyncpg.Pool | None = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("database is not open")
        return self._pool

    async def open(self, migrate: bool = True) -> None:
        """Connect; ``migrate`` applies pending expand migrations (and their backfill) first.
        Contract migrations wait for every server to know them (D147)."""
        conn = await asyncpg.connect(self.dsn)
        try:
            # Before applying anything: this release may be older than the database (D148).
            await self.migrations.check(conn)
            if migrate:
                await self.migrations.apply(self.dsn)
                await backfill.backfill(self.dsn)
            pending = await self.migrations.pending(conn)
            if pending:
                raise SchemaError(
                    f"database has unapplied migrations ({', '.join(pending)}) and "
                    "FLOCK_MIGRATE_ON_STARTUP is off"
                )
            if await backfill.pending(conn):
                raise SchemaError(
                    "database migrations wait for their backfill and FLOCK_MIGRATE_ON_STARTUP "
                    "is off: run python -m app.api.src.db.migrate"
                )
        finally:
            await conn.close()
        server_settings = {}
        if self.statement_timeout:
            server_settings["statement_timeout"] = f"{round(self.statement_timeout * 1000)}ms"
        pool = TimedPool(
            self.dsn,
            min_size=self.min_size,
            max_size=self.max_size,
            max_queries=50000,
            max_inactive_connection_lifetime=300.0,
            loop=None,
            connection_class=telemetry.TracedConnection,
            record_class=asyncpg.Record,
            server_settings=server_settings,
        )
        pool.acquire_timeout = self.acquire_timeout or None
        self._pool = await pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def fetch(self, query: str, *args: Any) -> list[asyncpg.Record]:
        return await self.pool.fetch(query, *args)

    async def fetchrow(self, query: str, *args: Any) -> asyncpg.Record | None:
        return await self.pool.fetchrow(query, *args)

    async def fetchval(self, query: str, *args: Any) -> Any:
        return await self.pool.fetchval(query, *args)

    async def execute(self, query: str, *args: Any) -> str:
        return await self.pool.execute(query, *args)

    @contextlib.asynccontextmanager
    async def untimed(self) -> AsyncGenerator[asyncpg.Connection]:
        """A transaction without the statement timeout, for background work and startup."""
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL statement_timeout = 0")
            yield conn
