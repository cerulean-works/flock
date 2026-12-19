"""The end of TimescaleDB curve storage (design 044): packed ``series_chunks`` are the only
curve store again.

A database records its curve storage in ``meta.curve_storage``:

- none: TimescaleDB curves were never installed.
- ``copying`` or ``paused``: design 037's copy never finished. Reads already came from the
  chunks, so ``settle`` ends it at once.
- ``active``: releases before 044 read ``metric_points`` and the rollups. Every replica writes
  points too, until ``switch`` compares each series and ends it (D289, D290).
- ``packed``: the end state. Nothing writes or reads the points.

Run ``python -m app.api.src.db.curve_migration check`` to compare the chunks with the points
without changing anything, and ``switch`` to end ``active`` storage.
"""

import argparse
import asyncio
import hashlib
import logging
import sys
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass

import asyncpg
import numpy as np

from app.api.src.core.history import Series
from app.api.src.db.migrate import Migrations

log = logging.getLogger(__name__)

# Serializes changes of curve storage (Migrations.LOCK + 2, as design 037's copier used).
LOCK = Migrations.LOCK + 2
STATE = "SELECT value FROM meta WHERE key='curve_storage'"
# What a transaction that wrote points tells the journal trigger of an `active` database.
MIRRORED = "SET LOCAL flock.mirrored_curves = 'on'"
# What a compaction tells it: the same points, repacked.
COMPACTING = "SET LOCAL flock.compacting_curves = 'on'"
# The migration that ships with D289: API replicas that don't know it may read the points.
KNOWS = 35

# The TimescaleDB triggers the switch drops, by table. The journal raises on a chunk write
# that didn't mirror points, and the others delete points and queue rollup cleanups on purge.
TRIGGERS = {
    "series_chunks": ("journal_curve_chunk",),
    "run_metrics": ("remove_points", "truncate_points", "retire_blocks", "clear_blocks"),
}


class SwitchRefused(RuntimeError):
    pass


async def settle(pool: asyncpg.Pool) -> str | None:
    """The database's curve storage, after ending an unfinished copy (D289)."""
    state = await pool.fetchval(STATE)
    if state in ("copying", "paused"):
        try:
            async with pool.acquire() as conn:
                state = await switch(conn)
        except asyncpg.LockNotAvailableError:
            log.info("curve storage switch waits for a lock; trying again next round")
    return state


async def older_replicas(conn: asyncpg.Connection | asyncpg.Pool) -> list[asyncpg.Record]:
    """Live API replicas of a release before D289, which read points while `active`."""
    return await conn.fetch(
        "SELECT id, knows, started_at FROM flock_instances WHERE service = 'api' "
        "AND knows::int < $1 AND seen_at >= now() - make_interval(secs => $2) ORDER BY started_at",
        KNOWS,
        Migrations.GONE,
    )


async def switch(conn: asyncpg.Connection, *, checked: bool = False) -> str | None:
    """Make packed chunks the only curve store: drop the TimescaleDB triggers and record
    ``packed``, in one short transaction. ``active`` storage needs ``checked`` (every series
    compared, see ``check``) and no older API replica; returns the new state."""
    async with conn.transaction():
        await conn.execute("SET LOCAL lock_timeout = '5s'")
        await conn.execute("SELECT pg_advisory_xact_lock($1)", LOCK)
        # An older replica that registers now waits, and then reads `packed` at startup.
        await conn.execute("SELECT pg_advisory_xact_lock($1)", Migrations.INSTANCES_LOCK)
        state = await conn.fetchval(STATE + " FOR UPDATE")
        if state not in ("copying", "paused", "active"):
            return state
        if state == "active":
            if not checked:
                raise SwitchRefused("compare every series first (curve_migration switch)")
            if older := await older_replicas(conn):
                raise SwitchRefused(
                    f"{len(older)} API replicas of a release before migration {KNOWS:04d} "
                    "still read metric_points"
                )
        for table, triggers in TRIGGERS.items():
            for trigger in triggers:
                await conn.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
        await conn.execute("UPDATE meta SET value = 'packed' WHERE key = 'curve_storage'")
    log.info("curve storage was %s: packed chunks are now the only curve store", state)
    return "packed"


# ---------------------------------------------------------------- parity (D290)


@dataclass(frozen=True)
class Mismatch:
    run_pk: int
    stream: str
    key: str
    packed: int  # points in series_chunks
    stored: int  # points in metric_points
    reason: str
    line: int | None = None  # the first line that differs, when known
    run: str = ""  # entity/project/name

    def __str__(self) -> str:
        where = f" at line {self.line}" if self.line is not None else ""
        return (
            f"run {self.run_pk} {self.run} {self.stream} {self.key!r}: {self.reason}{where} "
            f"({self.packed} packed points, {self.stored} in metric_points)"
        )


@dataclass
class Batch:
    last_run: int  # the highest run pk checked
    runs: int
    series: int
    points: int
    mismatches: list[Mismatch]


# Each series in metric_points: its point count and the SHA-256 of its points in line order,
# each as int4send(line) || float8send(value): big-endian, the value's exact bits.
STORED = """
    SELECT m.run_pk, m.stream, m.key, count(*)::bigint,
           sha256(string_agg(int4send(p.line) || float8send(p.value), ''::bytea ORDER BY p.line))
    FROM run_metrics m JOIN metric_points p ON p.series_id = m.series_id
    WHERE m.run_pk = ANY($1::bigint[])
    GROUP BY m.run_pk, m.stream, m.key
"""
PACKED = """
    SELECT run_pk, stream, key, first_line, n, data FROM series_chunks
    WHERE run_pk = ANY($1::bigint[]) ORDER BY run_pk, stream, key, first_line
"""
STORED_POINTS = """
    SELECT p.line, float8send(p.value) FROM run_metrics m
    JOIN metric_points p ON p.series_id = m.series_id
    WHERE m.run_pk = $1 AND m.stream = $2 AND m.key = $3 ORDER BY p.line
"""
WIRE = np.dtype([("line", ">i4"), ("bits", ">u8")])


def digest(rows: np.ndarray, vals: np.ndarray) -> bytes:
    """``STORED``'s checksum of a packed series."""
    wire = np.empty(len(rows), dtype=WIRE)
    wire["line"] = rows
    wire["bits"] = np.ascontiguousarray(vals).view("<u8")
    return hashlib.sha256(wire.tobytes()).digest()


def _decode(first: int, n: int, data: bytes) -> Series:
    """A chunk's points, refusing a blob whose size or line order is wrong."""
    if n < 0 or len(data) not in (8 * n, 12 * n):
        raise ValueError(f"a chunk at line {first} has {len(data)} bytes for {n} points")
    series = Series.decode(data, n, first)
    if n and (series.rows[0] < first or (np.diff(series.rows) <= 0).any()):
        raise ValueError(f"a chunk at line {first} has lines out of order")
    return series


async def _packed(
    conn: asyncpg.Connection, pks: list[int]
) -> AsyncIterator[tuple[int, str, str, Series | str]]:
    """Each series of the runs ``pks`` in their chunks, or why it can't be read."""
    current: tuple[int, str, str] | None = None
    parts: list[Series] = []
    broken: str | None = None

    def done() -> Series | str:
        if broken is not None:
            return broken
        series = Series.concat(parts) if parts else Series()
        if series.n > 1 and (np.diff(series.rows) <= 0).any():
            return "chunks overlap or are out of line order"
        return series

    async for run_pk, stream, key, first, n, data in conn.cursor(PACKED, pks, prefetch=64):
        if (run_pk, stream, key) != current:
            if current is not None:
                yield (*current, done())
            current, parts, broken = (run_pk, stream, key), [], None
        if broken is None:
            try:
                parts.append(_decode(first, n, data))
            except ValueError as error:
                broken = str(error)
    if current is not None:
        yield (*current, done())


async def _first_difference(
    conn: asyncpg.Connection, run_pk: int, stream: str, key: str, series: Series
) -> int | None:
    rows = await conn.fetch(STORED_POINTS, run_pk, stream, key)
    lines = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    bits = np.fromiter(
        (int.from_bytes(r[1], "big") for r in rows), dtype=np.uint64, count=len(rows)
    )
    packed_bits = np.ascontiguousarray(series.vals).view("<u8")
    common = min(len(lines), series.n)
    differs = np.flatnonzero(
        (lines[:common] != series.rows[:common]) | (bits[:common] != packed_bits[:common])
    )
    if len(differs):
        i = int(differs[0])
        return int(min(lines[i], series.rows[i]))
    if len(lines) != series.n:
        return int(lines[common]) if len(lines) > common else int(series.rows[common])
    return None


async def _compare(conn: asyncpg.Connection, pks: list[int]) -> tuple[int, int, list[Mismatch]]:
    """Compare every series of the runs ``pks``, in the caller's snapshot."""
    stored = {
        (run_pk, stream, key): (count, checksum)
        for run_pk, stream, key, count, checksum in await conn.fetch(STORED, pks)
    }
    series_count = points = 0
    mismatches = []
    async for run_pk, stream, key, packed in _packed(conn, pks):
        series_count += 1
        count, checksum = stored.pop((run_pk, stream, key), (0, None))
        if isinstance(packed, str):
            mismatches.append(Mismatch(run_pk, stream, key, -1, count, packed))
            continue
        points += packed.n
        if packed.n == count and (
            count == 0 or digest(packed.rows, packed.vals) == bytes(checksum)
        ):
            continue
        line = await _first_difference(conn, run_pk, stream, key, packed)
        reason = "different point counts" if packed.n != count else "different points"
        mismatches.append(Mismatch(run_pk, stream, key, packed.n, count, reason, line))
    for (run_pk, stream, key), (count, _) in stored.items():
        series_count += 1
        line = await _first_difference(conn, run_pk, stream, key, Series())
        mismatches.append(
            Mismatch(run_pk, stream, key, 0, count, "points with no packed chunk", line)
        )
    return series_count, points, mismatches


async def _name(conn: asyncpg.Connection, mismatches: Sequence[Mismatch]) -> list[Mismatch]:
    names = {
        pk: f"{entity}/{project}/{name}"
        for pk, entity, project, name in await conn.fetch(
            "SELECT r.pk, o.name, p.name, r.name FROM runs r "
            "JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk "
            "WHERE r.pk = ANY($1::bigint[])",
            list({m.run_pk for m in mismatches}),
        )
    }
    return [
        Mismatch(m.run_pk, m.stream, m.key, m.packed, m.stored, m.reason, m.line, names[m.run_pk])
        for m in mismatches
    ]


async def check(
    conn: asyncpg.Connection, *, after: int = 0, runs: int = 50, pause: float = 0.0
) -> AsyncIterator[Batch]:
    """Compare every series in ``series_chunks`` with ``metric_points``, ``runs`` runs at a
    time from the run pk after ``after``: point counts and a SHA-256 of their exact line
    numbers and float64 bits (D290). Each batch is one read-only, repeatable-read
    transaction, so both tables are read in one snapshot: a writer adds a request's points to
    both in one transaction. Nothing is written."""
    while True:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            pks = [
                pk
                for (pk,) in await conn.fetch(
                    "SELECT pk FROM runs WHERE pk > $1 ORDER BY pk LIMIT $2", after, runs
                )
            ]
            if not pks:
                return
            series, points, mismatches = await _compare(conn, pks)
            if mismatches:
                mismatches = await _name(conn, mismatches)
        after = pks[-1]
        yield Batch(after, len(pks), series, points, mismatches)
        if pause:
            await asyncio.sleep(pause)


async def check_all(
    conn: asyncpg.Connection, *, after: int = 0, runs: int = 50, pause: float = 0.0
) -> list[Mismatch]:
    """``check`` every run, logging progress and each mismatch; returns the mismatches."""
    found: list[Mismatch] = []
    totals = [0, 0, 0]
    started = last_log = time.monotonic()
    async for batch in check(conn, after=after, runs=runs, pause=pause):
        totals[0] += batch.runs
        totals[1] += batch.series
        totals[2] += batch.points
        for mismatch in batch.mismatches:
            log.error("curve parity: %s", mismatch)
        found += batch.mismatches
        if time.monotonic() - last_log >= 10:
            last_log = time.monotonic()
            log.info(
                "checked %d runs (through run %d), %d series, %d points, %d mismatches; "
                "resume with --after %d",
                *totals,
                len(found),
                batch.last_run,
                batch.last_run,
            )
    log.info(
        "checked %d runs, %d series and %d points in %.0f s: %d mismatches",
        *totals,
        time.monotonic() - started,
        len(found),
    )
    return found


async def main(argv: list[str] | None = None) -> int:
    from app.api.src.settings import Settings

    parser = argparse.ArgumentParser(
        prog="python -m app.api.src.db.curve_migration",
        description="End TimescaleDB curve storage: packed chunks become the only curve store.",
    )
    parser.add_argument(
        "command",
        choices=("check", "switch"),
        help="check: compare every series in series_chunks with metric_points, read-only. "
        "switch: check, then stop writing metric_points if nothing differs",
    )
    parser.add_argument("--runs", type=int, default=50, help="runs per read-only transaction")
    parser.add_argument(
        "--pause", type=float, default=0.0, help="seconds to wait between transactions"
    )
    parser.add_argument(
        "--after", type=int, default=0, help="check: start after this run pk (to resume)"
    )
    args = parser.parse_args(argv)
    if args.after and args.command == "switch":
        parser.error("switch checks every run: --after only goes with check")
    settings = Settings.load()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    conn = await asyncpg.connect(settings.database_url)
    try:
        state = await conn.fetchval(STATE)
        if state != "active":
            if args.command == "switch" and state in ("copying", "paused"):
                await switch(conn)
                return 0
            log.info("curve storage is %s: there are no TimescaleDB curves to compare", state)
            return 0
        if args.command == "switch" and (older := await older_replicas(conn)):
            log.error(
                "%d API replicas of a release before migration %04d still read metric_points: "
                "deploy this release everywhere first",
                len(older),
                KNOWS,
            )
            return 2
        mismatches = await check_all(conn, after=args.after, runs=args.runs, pause=args.pause)
        if mismatches:
            log.error("%d series differ: curve storage stays active", len(mismatches))
            return 1
        if args.command == "check":
            return 0
        try:
            await switch(conn, checked=True)
        except SwitchRefused as error:
            log.error("%s", error)
            return 2
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
