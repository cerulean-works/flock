"""Online conversion of immutable plotted values from packed chunks to TimescaleDB."""

import logging

import asyncpg

from app.api.src.core import metric_points
from app.api.src.core.history import Series
from app.api.src.db.migrate import Migrations, SchemaError

log = logging.getLogger(__name__)
LOCK = Migrations.LOCK + 2
STATE = "SELECT value FROM meta WHERE key='curve_storage'"
BATCH_LINES = 65_536
MIRRORED = "SET LOCAL flock.mirrored_curves = 'on'"


async def install(conn: asyncpg.Connection) -> str:
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", LOCK)
        if state := await conn.fetchval(STATE):
            return state
        if await metric_points.layout(conn):
            raise SchemaError("TimescaleDB migration requires the production packed-chunk layout")
        await conn.execute("SET LOCAL lock_timeout='5s'")
        # Exclude old writers while installing the journal and taking its initial inventory.
        await conn.execute("LOCK TABLE series_chunks, run_metrics IN SHARE ROW EXCLUSIVE MODE")
        await metric_points.create_schema(conn, hypertable=True, rollups=True)
        await conn.execute("""
            INSERT INTO meta (key,value) VALUES ('curve_storage','copying');
            INSERT INTO curve_migration_pending
            SELECT run_pk,stream,key FROM run_metrics UNION SELECT run_pk,stream,key FROM series_chunks;
            CREATE FUNCTION journal_curve_chunk() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE s record;
            BEGIN
                IF current_setting('flock.compacting_curves', true) = 'on' THEN
                    RETURN NULL; -- compaction only repacks the same (line,value) pairs
                END IF;
                IF TG_OP='DELETE' THEN s := OLD; ELSE s := NEW; END IF;
                IF TG_OP='DELETE' AND NOT EXISTS (SELECT FROM runs WHERE pk=s.run_pk) THEN
                    RETURN NULL; -- run purge also cascades to the native catalog and queue
                END IF;
                IF (SELECT value FROM meta WHERE key='curve_storage') = 'active' THEN
                    IF current_setting('flock.mirrored_curves', true) IS DISTINCT FROM 'on' THEN
                        RAISE EXCEPTION 'TimescaleDB is active: use a migration-aware Flock writer';
                    END IF;
                ELSE
                    INSERT INTO curve_migration_pending VALUES (s.run_pk,s.stream,s.key,s.first_line)
                    ON CONFLICT (run_pk,stream,key) DO UPDATE SET next_line=excluded.next_line
                        WHERE curve_migration_pending.next_line > excluded.next_line;
                    IF TG_OP='UPDATE' THEN
                        INSERT INTO curve_migration_pending VALUES (OLD.run_pk,OLD.stream,OLD.key,OLD.first_line)
                        ON CONFLICT (run_pk,stream,key) DO UPDATE SET next_line=excluded.next_line
                            WHERE curve_migration_pending.next_line > excluded.next_line;
                    END IF;
                END IF;
                RETURN NULL;
            END $$;
            CREATE TRIGGER journal_curve_chunk AFTER INSERT OR UPDATE OR DELETE ON series_chunks
                FOR EACH ROW EXECUTE FUNCTION journal_curve_chunk()
        """)
    return "copying"


async def copy_series(
    conn: asyncpg.Connection, run_pk: int, stream: str, key: str, start: int
) -> None:
    """Stage one line window under the run lock. Fill missing rows and check their exact bits."""
    series_id = await conn.fetchval(
        "SELECT series_id FROM run_metrics WHERE run_pk=$1 AND stream=$2 AND key=$3",
        run_pk,
        stream,
        key,
    )
    if series_id is None:
        series_id = await conn.fetchval(
            "INSERT INTO run_metrics (run_pk,stream,key) VALUES ($1,$2,$3) RETURNING series_id",
            run_pk,
            stream,
            key,
        )
    await conn.execute(
        "CREATE TEMP TABLE expected_curve(line int PRIMARY KEY,value float8 NOT NULL) ON COMMIT DROP"
    )
    stop = start + BATCH_LINES
    next_line = await conn.fetchval(
        "SELECT min(first_line) FROM series_chunks WHERE run_pk=$1 AND stream=$2 AND key=$3 "
        "AND first_line >= $4::bigint",
        run_pk,
        stream,
        key,
        stop,
    )
    chunks = conn.cursor(
        "SELECT first_line,n,data FROM series_chunks WHERE run_pk=$1 AND stream=$2 AND key=$3 "
        "AND first_line >= coalesce((SELECT max(first_line) FROM series_chunks "
        "WHERE run_pk=$1 AND stream=$2 AND key=$3 AND first_line <= $4::bigint),$4) "
        "AND first_line < $5::bigint ORDER BY first_line",
        run_pk,
        stream,
        key,
        start,
        stop,
        prefetch=1,
    )
    async for first, n, data in chunks:
        if n < 0 or len(data) not in (8 * n, 12 * n):
            raise ValueError(
                f"invalid packed curve for run {run_pk}, {stream}/{key}, chunk {first}"
            )
        series = Series.decode(data, n, first)
        if n and (
            series.rows[0] < first
            or (len(data) == 12 * n and (series.rows[1:] <= series.rows[:-1]).any())
        ):
            raise ValueError(
                f"invalid packed lines for run {run_pk}, {stream}/{key}, chunk {first}"
            )
        lo, hi = series.rows.searchsorted([start, stop])
        if hi < n:
            following = int(series.rows[hi])
            next_line = following if next_line is None else min(next_line, following)
        await conn.copy_records_to_table(
            "expected_curve",
            schema_name="pg_temp",
            columns=("line", "value"),
            records=(
                (int(line), float(v))
                for line, v in zip(series.rows[lo:hi], series.vals[lo:hi], strict=True)
            ),
        )
    await conn.execute(
        "INSERT INTO metric_points SELECT $1,line,value FROM expected_curve ORDER BY line "
        "ON CONFLICT (series_id,line) DO NOTHING",
        series_id,
    )
    mismatch = await conn.fetchval(
        """
        SELECT coalesce(e.line,p.line) FROM expected_curve e FULL JOIN
            (SELECT line,value FROM metric_points WHERE series_id=$1
             AND line >= $2::bigint AND line < $3::bigint) p USING (line)
        WHERE float8send(e.value) IS DISTINCT FROM float8send(p.value) LIMIT 1
        """,
        series_id,
        start,
        stop,
    )
    if mismatch is not None:
        raise ValueError(f"curve parity failed for run {run_pk}, {stream}/{key}, line {mismatch}")
    native_next = await conn.fetchval(
        "SELECT min(line) FROM metric_points WHERE series_id=$1 AND line >= $2::bigint",
        series_id,
        stop,
    )
    if native_next is not None:
        next_line = native_next if next_line is None else min(next_line, native_next)
    if next_line is not None:
        await conn.execute(
            "UPDATE curve_migration_pending SET next_line=$4 WHERE run_pk=$1 AND stream=$2 AND key=$3",
            run_pk,
            stream,
            key,
            next_line,
        )
        return
    await conn.execute(
        "DELETE FROM curve_migration_pending WHERE run_pk=$1 AND stream=$2 AND key=$3",
        run_pk,
        stream,
        key,
    )


async def advance(pool: asyncpg.Pool) -> str:
    """Commit one batch, or atomically publish the verified database. Safe across replicas."""
    async with pool.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock($1)", LOCK):
            return "waiting"
        state = await conn.fetchval(STATE)
        if state != "copying":
            return state
        item = await conn.fetchrow("""
            SELECT q.run_pk,q.stream,q.key,q.next_line FROM curve_migration_pending q JOIN runs r ON r.pk=q.run_pk
            ORDER BY q.run_pk,q.stream,q.key LIMIT 1 FOR UPDATE OF r SKIP LOCKED
        """)
        if item:
            await copy_series(conn, *item)
            return "progress"
        if await conn.fetchval(
            "SELECT EXISTS (SELECT FROM flock_instances WHERE service='api' AND NOT mirrors_curves "
            "AND seen_at >= now()-make_interval(secs => $1))",
            Migrations.GONE,
        ):
            return "waiting"
        # A writer that hasn't committed its queue entry also holds ROW EXCLUSIVE here.
        # NOWAIT keeps the final barrier out of the ingestion lock queue.
        try:
            async with conn.transaction():
                await conn.execute("LOCK TABLE series_chunks IN SHARE MODE NOWAIT")
        except asyncpg.LockNotAvailableError:
            return "waiting"
        if await conn.fetchval("SELECT EXISTS (SELECT FROM curve_migration_pending)"):
            return "waiting"
        await conn.execute("UPDATE meta SET value='active' WHERE key='curve_storage'")
    log.info("verified all packed curve series and activated TimescaleDB")
    return "active"
