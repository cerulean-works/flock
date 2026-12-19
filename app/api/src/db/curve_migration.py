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
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from dataclasses import dataclass, field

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
# How often the switch's last transaction is tried when it waits too long for a lock, so a
# busy moment doesn't throw away the check before it.
ATTEMPTS = 5
RETRY_DELAY = 3.0
LOCK_TIMEOUT = "5s"

PROGRESS_EVERY = 10.0  # seconds between the check's progress lines


class SwitchRefused(RuntimeError):
    def __init__(self, message: str, state: str | None = "active") -> None:
        super().__init__(message)
        self.state = state  # the curve storage the switch found


async def settle(pool: asyncpg.Pool) -> str | None:
    """The database's curve storage, after ending an unfinished copy (D289)."""
    state = await pool.fetchval(STATE)
    if state in ("copying", "paused"):
        try:
            async with pool.acquire() as conn:
                state = await switch(conn)
        except asyncpg.LockNotAvailableError:
            log.info("curve storage switch waits for a lock; trying again next round")
        except SwitchRefused as refused:
            # An older replica's copy published `active` meanwhile: mirror points from now on.
            log.warning("curve storage stays %s: %s", refused.state, refused)
            state = refused.state
    return state


async def older_replicas(
    conn: asyncpg.Connection | asyncpg.Pool, ignore: Collection[uuid.UUID] = ()
) -> list[asyncpg.Record]:
    """API replicas of a release before D289, which read points while `active`, however
    long ago they were last seen: such a replica read its state once, at startup, and may
    only have missed its heartbeats. A replica that stops cleanly deletes its row. ``ignore``
    names rows an operator knows to be left by crashed processes."""
    return await conn.fetch(
        "SELECT id, knows, started_at, seen_at FROM flock_instances WHERE service = 'api' "
        "AND knows::int < $1 AND id <> ALL($2::uuid[]) ORDER BY started_at",
        KNOWS,
        list(ignore),
    )


def describe(older: Sequence[asyncpg.Record]) -> str:
    rows = "; ".join(
        f"{row['id']} (knows {row['knows']}, started {row['started_at']:%Y-%m-%d %H:%M:%S}, "
        f"last seen {row['seen_at']:%Y-%m-%d %H:%M:%S})"
        for row in older
    )
    return (
        f"{len(older)} API replicas of a release before migration {KNOWS:04d} may still read "
        f"metric_points: {rows}. Stop them, or pass --ignore-instance with the id of a row "
        "that a crashed process left"
    )


async def switch(
    conn: asyncpg.Connection, *, checked: bool = False, ignore: Collection[uuid.UUID] = ()
) -> str | None:
    """Make packed chunks the only curve store by recording ``packed``, in one short
    transaction that locks no table: the journal of migration 0035 lets a `packed`
    database's chunk writes through, and contract 0036 drops the TimescaleDB triggers.
    ``active`` storage needs ``checked`` (every series compared, see ``check``) and no older
    API replica but those in ``ignore``; returns the new state."""
    async with conn.transaction():
        await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        await conn.execute("SELECT pg_advisory_xact_lock($1)", LOCK)
        # An older replica that registers now waits, and then reads `packed` at startup.
        await conn.execute("SELECT pg_advisory_xact_lock($1)", Migrations.INSTANCES_LOCK)
        state = await conn.fetchval(STATE + " FOR UPDATE")
        if state not in ("copying", "paused", "active"):
            return state
        if state == "active":
            if not checked:
                raise SwitchRefused("compare every series first (curve_migration switch)")
            if older := await older_replicas(conn, ignore):
                raise SwitchRefused(describe(older))
        await conn.execute("UPDATE meta SET value = 'packed' WHERE key = 'curve_storage'")
    log.info("curve storage was %s: packed chunks are now the only curve store", state)
    return "packed"


async def switch_checked(
    conn: asyncpg.Connection, ignore: Collection[uuid.UUID] = ()
) -> str | None:
    """``switch`` after a clean check, trying again while it waits too long for a lock."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return await switch(conn, checked=True, ignore=ignore)
        except asyncpg.LockNotAvailableError:
            if attempt == ATTEMPTS:
                raise
            log.warning(
                "the switch waited too long for a lock (attempt %d of %d), trying again",
                attempt,
                ATTEMPTS,
            )
            await asyncio.sleep(RETRY_DELAY)
    raise AssertionError("unreachable")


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
    mismatches: list[Mismatch]  # described in full, up to the check's max_mismatches
    more: int = 0  # mismatches past max_mismatches, only counted
    pks: list[int] = field(default_factory=list)  # the runs checked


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


async def _compare(
    conn: asyncpg.Connection, pks: list[int], detail: int
) -> tuple[int, int, list[Mismatch], int]:
    """Compare every series of the runs ``pks``, in the caller's snapshot. Only the first
    ``detail`` mismatches are described, with their first differing line, which reads the
    series' points again; the rest are counted."""
    stored = {
        (run_pk, stream, key): (count, checksum)
        for run_pk, stream, key, count, checksum in await conn.fetch(STORED, pks)
    }
    series_count = points = more = 0
    mismatches: list[Mismatch] = []

    async def differs(
        run_pk: int, stream: str, key: str, packed: Series | str, count: int, reason: str
    ) -> None:
        nonlocal more
        if len(mismatches) >= detail:
            more += 1
        elif isinstance(packed, str):
            mismatches.append(Mismatch(run_pk, stream, key, -1, count, packed))
        else:
            line = await _first_difference(conn, run_pk, stream, key, packed)
            mismatches.append(Mismatch(run_pk, stream, key, packed.n, count, reason, line))

    async for run_pk, stream, key, packed in _packed(conn, pks):
        series_count += 1
        count, checksum = stored.pop((run_pk, stream, key), (0, None))
        if isinstance(packed, str):
            await differs(run_pk, stream, key, packed, count, packed)
            continue
        points += packed.n
        if packed.n == count and (
            count == 0 or digest(packed.rows, packed.vals) == bytes(checksum)
        ):
            continue
        reason = "different point counts" if packed.n != count else "different points"
        await differs(run_pk, stream, key, packed, count, reason)
    for (run_pk, stream, key), (count, _) in stored.items():
        series_count += 1
        await differs(run_pk, stream, key, Series(), count, "points with no packed chunk")
    return series_count, points, mismatches, more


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
    conn: asyncpg.Connection,
    *,
    after: int = 0,
    runs: int = 50,
    pause: float = 0.0,
    max_mismatches: int = 100,
) -> AsyncIterator[Batch]:
    """Compare every series in ``series_chunks`` with ``metric_points``, ``runs`` runs at a
    time from the run pk after ``after``: point counts and a SHA-256 of their exact line
    numbers and float64 bits (D290). Each batch is one read-only, repeatable-read
    transaction, so both tables are read in one snapshot: a writer adds a request's points to
    both in one transaction. Nothing is written. The first ``max_mismatches`` differences
    are described; later ones are only counted."""
    if runs < 1:
        raise ValueError("check at least one run per transaction")
    detail = max_mismatches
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
            series, points, mismatches, more = await _compare(conn, pks, detail)
            if mismatches:
                mismatches = await _name(conn, mismatches)
        detail -= len(mismatches)
        after = pks[-1]
        yield Batch(after, len(pks), series, points, mismatches, more, pks)
        if pause:
            await asyncio.sleep(pause)


@dataclass
class Checked:
    mismatches: list[Mismatch]  # described
    more: int  # counted only
    pks: list[int]  # every run checked

    @property
    def differences(self) -> int:
        return len(self.mismatches) + self.more


async def check_all(
    conn: asyncpg.Connection,
    *,
    after: int = 0,
    runs: int = 50,
    pause: float = 0.0,
    max_mismatches: int = 100,
) -> Checked:
    """``check`` every run, logging progress and each described mismatch."""
    found = Checked([], 0, [])
    totals = [0, 0, 0]
    started = last_log = time.monotonic()
    batches = check(conn, after=after, runs=runs, pause=pause, max_mismatches=max_mismatches)
    async for batch in batches:
        totals[0] += batch.runs
        totals[1] += batch.series
        totals[2] += batch.points
        for mismatch in batch.mismatches:
            log.error("curve parity: %s", mismatch)
        found.mismatches += batch.mismatches
        found.more += batch.more
        found.pks += batch.pks
        if time.monotonic() - last_log >= PROGRESS_EVERY:
            last_log = time.monotonic()
            # Named fields: positional ones were once passed in the wrong order, which
            # logged the run pk as the mismatch count and the point count as series.
            log.info(
                "checked %(runs)d runs (through run %(last_run)d), %(series)d series, "
                "%(points)d points, %(mismatches)d mismatches; resume with --after %(last_run)d",
                {
                    "runs": totals[0],
                    "last_run": batch.last_run,
                    "series": totals[1],
                    "points": totals[2],
                    "mismatches": found.differences,
                },
            )
    if found.more:
        log.error(
            "curve parity: %d more series differ (past --max-mismatches %d)",
            found.more,
            max_mismatches,
        )
    log.info(
        "checked %(runs)d runs, %(series)d series and %(points)d points in %(seconds).0f s: "
        "%(mismatches)d mismatches",
        {
            "runs": totals[0],
            "series": totals[1],
            "points": totals[2],
            "seconds": time.monotonic() - started,
            "mismatches": found.differences,
        },
    )
    return found


async def unchecked(conn: asyncpg.Connection, last: int, checked: list[int]) -> int:
    """Runs up to pk ``last`` that still exist but that a check didn't cover."""
    return await conn.fetchval(
        "SELECT count(*) FROM runs WHERE pk <= $1 AND pk <> ALL($2::bigint[])", last, checked
    )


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
    parser.add_argument(
        "--max-mismatches",
        type=int,
        default=100,
        help="describe at most this many differing series, with their first differing line; "
        "count the rest",
    )
    parser.add_argument(
        "--ignore-instance",
        type=uuid.UUID,
        action="append",
        default=[],
        metavar="ID",
        help="switch: a flock_instances row of an older release that a crashed process left; "
        "may be given more than once",
    )
    args = parser.parse_args(argv)
    if args.after and args.command == "switch":
        parser.error("switch checks every run: --after only goes with check")
    if args.ignore_instance and args.command != "switch":
        parser.error("--ignore-instance only goes with switch")
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.max_mismatches < 0:
        parser.error("--max-mismatches can't be negative")
    settings = Settings.load()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    conn = await asyncpg.connect(settings.database_url)
    try:
        return await _command(conn, args)
    except (asyncpg.PostgresError, OSError) as error:
        log.error(
            "%s failed: %s: %s. Nothing was switched; run the command again",
            args.command,
            type(error).__name__,
            error,
        )
        return 3
    finally:
        await conn.close()


async def _command(conn: asyncpg.Connection, args: argparse.Namespace) -> int:
    state = await conn.fetchval(STATE)
    if state != "active":
        if args.command == "switch" and state in ("copying", "paused"):
            await switch(conn)
            return 0
        log.info("curve storage is %s: there are no TimescaleDB curves to compare", state)
        return 0
    ignore = args.ignore_instance
    if args.command == "switch" and (older := await older_replicas(conn, ignore)):
        log.error("%s", describe(older))
        return 2
    last = await conn.fetchval("SELECT coalesce(max(pk), 0) FROM runs")
    found = await check_all(
        conn,
        after=args.after,
        runs=args.runs,
        pause=args.pause,
        max_mismatches=args.max_mismatches,
    )
    if found.differences:
        log.error("%d series differ: curve storage stays active", found.differences)
        return 1
    if args.command == "check":
        return 0
    if missed := await unchecked(conn, last, found.pks):
        log.error("the check missed %d runs: curve storage stays active", missed)
        return 2
    try:
        await switch_checked(conn, ignore)
    except SwitchRefused as error:
        log.error("%s", error)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
