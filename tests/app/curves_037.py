"""Design 037's TimescaleDB curve storage, as releases before 044 installed it, for tests of
the upgrade from it (design 044). The SQL is frozen from those releases' ``metric_points``,
``metric_rollups`` and ``curve_migration`` modules.

Without the TimescaleDB extension, ``install`` makes ``metric_points`` an ordinary table and
leaves out the hypertable settings and continuous aggregates, so the parity check and the
switch also run on CI's stock PostgreSQL."""

import struct
from pathlib import Path

import asyncpg

from app.api.src.core.history import Series

MIGRATIONS = Path(__file__).parents[2] / "app/api/src/db/migrations"

POINTS = """
    ALTER TABLE run_metrics ADD COLUMN series_id bigint GENERATED ALWAYS AS IDENTITY UNIQUE;
    CREATE TABLE metric_points (
        series_id bigint NOT NULL,
        line int NOT NULL, value float8 NOT NULL, PRIMARY KEY (series_id, line)
    );
"""
HYPERTABLE = """
    SELECT create_hypertable('metric_points', by_range('line', 65536),
        create_default_indexes => false);
"""
POINT_TRIGGERS = """
    CREATE FUNCTION delete_metric_points() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        DELETE FROM metric_points p USING removed m WHERE p.series_id=m.series_id;
        RETURN NULL;
    END $$;
    CREATE TRIGGER remove_points AFTER DELETE ON run_metrics
        REFERENCING OLD TABLE AS removed FOR EACH STATEMENT
        EXECUTE FUNCTION delete_metric_points();
    CREATE FUNCTION truncate_metric_points() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        TRUNCATE metric_points;
        RETURN NULL;
    END $$;
    CREATE TRIGGER truncate_points AFTER TRUNCATE ON run_metrics
        FOR EACH STATEMENT EXECUTE FUNCTION truncate_metric_points();
"""
COLUMNSTORE = """
    ALTER TABLE metric_points SET (timescaledb.enable_columnstore,
        timescaledb.segmentby='series_id', timescaledb.orderby='line');
    CREATE FUNCTION metric_line_now() RETURNS integer LANGUAGE sql STABLE AS $$
        SELECT coalesce(max(greatest(history_line_count, events_line_count)), 0)::int FROM runs
    $$;
    SELECT set_integer_now_func('metric_points', 'metric_line_now');
"""
ROLLUP_TABLES = """
    CREATE TABLE metric_rollup_progress (
        run_pk bigint REFERENCES runs(pk) ON DELETE CASCADE, stream text NOT NULL,
        stop int NOT NULL, PRIMARY KEY (run_pk,stream)
    );
    CREATE TABLE metric_rollup_retired (
        ticket bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, series_id bigint
    );
    CREATE OR REPLACE FUNCTION delete_metric_points() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE id bigint;
    BEGIN
        FOR id IN SELECT series_id FROM removed LOOP
            DELETE FROM metric_points WHERE series_id=id;
        END LOOP;
        RETURN NULL;
    END $$;
    CREATE FUNCTION retire_metric_blocks() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP='TRUNCATE' THEN
            INSERT INTO metric_rollup_retired (series_id) VALUES (NULL);
        ELSE
            INSERT INTO metric_rollup_retired (series_id) SELECT series_id FROM removed;
        END IF;
        RETURN NULL;
    END $$;
    CREATE TRIGGER retire_blocks AFTER DELETE ON run_metrics
        REFERENCING OLD TABLE AS removed FOR EACH STATEMENT EXECUTE FUNCTION retire_metric_blocks();
    CREATE TRIGGER clear_blocks AFTER TRUNCATE ON run_metrics
        FOR EACH STATEMENT EXECUTE FUNCTION retire_metric_blocks();
    CREATE FUNCTION pack_metric_block(v float8[]) RETURNS bytea
        LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
    BEGIN
        RETURN array_send(v);
    END $$;
"""
BLOCKS = """
    CREATE MATERIALIZED VIEW metric_blocks WITH (
        timescaledb.continuous, timescaledb.materialized_only=true
    ) AS SELECT time_bucket(1024, line) AS bucket, series_id, min(line) AS first_line,
        count(*)::int AS n,
        CASE WHEN max(line)-min(line)+1 <> count(*)
            THEN array_send(array_agg(line ORDER BY line)) END AS locations,
        pack_metric_block(array_agg(value ORDER BY line)) AS samples,
        min(value) FILTER (WHERE value <> 'NaN'::float8) AS low,
        max(value) FILTER (WHERE value <> 'NaN'::float8) AS high
    FROM metric_points GROUP BY 1,2 WITH NO DATA;
    SELECT install_metric_overviews();
"""
JOURNAL = """
    INSERT INTO curve_migration_pending
    SELECT run_pk,stream,key FROM run_metrics UNION SELECT run_pk,stream,key FROM series_chunks;
    CREATE FUNCTION journal_curve_chunk() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE s record;
    BEGIN
        IF current_setting('flock.compacting_curves', true) = 'on' THEN
            RETURN NULL;
        END IF;
        IF TG_OP='DELETE' THEN s := OLD; ELSE s := NEW; END IF;
        IF TG_OP='DELETE' AND NOT EXISTS (SELECT FROM runs WHERE pk=s.run_pk) THEN
            RETURN NULL;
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
        FOR EACH ROW EXECUTE FUNCTION journal_curve_chunk();
"""


async def timescale(conn: asyncpg.Connection) -> bool:
    return await conn.fetchval(
        "SELECT EXISTS (SELECT FROM pg_available_extensions WHERE name = 'timescaledb')"
    )


async def install(url: str, state: str = "active", *, upgrade: bool = True) -> bool:
    """Install 037's curve storage on the migrated database ``url`` in ``state``: ``active``
    with every packed point copied to ``metric_points``, or ``copying`` with nothing copied.
    With ``upgrade``, apply migration 0035 again, as an upgrade from 0034 would after it.
    Returns whether TimescaleDB is installed."""
    conn = await asyncpg.connect(url)
    try:
        hyper = await timescale(conn)
        async with conn.transaction():
            if hyper:
                await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
            await conn.execute(POINTS)
            if hyper:
                await conn.execute(HYPERTABLE)
            await conn.execute(POINT_TRIGGERS)
            if hyper:
                await conn.execute(COLUMNSTORE)
            await conn.execute(ROLLUP_TABLES)
            if hyper:
                await conn.execute(BLOCKS)
            await conn.execute("INSERT INTO meta (key, value) VALUES ('curve_storage', 'copying')")
            await conn.execute(JOURNAL)
            if state == "active":
                await copy(conn)
                await conn.execute("DELETE FROM curve_migration_pending")
                await conn.execute("UPDATE meta SET value = 'active' WHERE key = 'curve_storage'")
            if upgrade:
                await conn.execute((MIGRATIONS / "0035_packed_curves.sql").read_text())
        return hyper
    finally:
        await conn.close()


async def copy(conn: asyncpg.Connection) -> None:
    """037's copy: every packed point into ``metric_points``, under its series id."""
    ids = {
        (run_pk, stream, key): series_id
        for run_pk, stream, key, series_id in await conn.fetch(
            "SELECT run_pk, stream, key, series_id FROM run_metrics"
        )
    }
    records = []
    for run_pk, stream, key, first, n, data in await conn.fetch(
        "SELECT run_pk, stream, key, first_line, n, data FROM series_chunks"
    ):
        series = Series.decode(data, n, first)
        series_id = ids[run_pk, stream, key]
        records += [
            (series_id, int(line), float(value))
            for line, value in zip(series.rows, series.vals, strict=True)
        ]
    await conn.copy_records_to_table(
        "metric_points", records=records, columns=("series_id", "line", "value")
    )


async def points(url: str, run: str, key: str, stream: str = "history") -> list[tuple[int, bytes]]:
    """A series' points in ``metric_points``: line and the value's exact bits."""
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(
            "SELECT p.line, float8send(p.value) FROM metric_points p "
            "JOIN run_metrics m ON m.series_id = p.series_id JOIN runs r ON r.pk = m.run_pk "
            "WHERE r.name = $1 AND m.key = $2 AND m.stream = $3 ORDER BY p.line",
            run,
            key,
            stream,
        )
        return [(line, bytes(bits)) for line, bits in rows]
    finally:
        await conn.close()


class OldRelease:
    """What releases before 044 decided from ``meta.curve_storage``, frozen from their store
    (``open`` and the background round): they mirrored points in any state that has a row,
    and read points, rollups included, only in ``active``. Their copier only moved a
    ``copying`` database on, so it leaves ``packed`` alone."""

    @staticmethod
    def mirrors(state: str | None) -> bool:
        return state is not None

    @staticmethod
    def reads_points(state: str | None) -> bool:
        return state == "active"


async def old_write(url: str, run: str, key: str, line: int, value: float) -> None:
    """An older release's write of one history point at ``line``: its chunk and, since it
    mirrors in every state with a row, its point too, in one transaction."""
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            state = await conn.fetchval("SELECT value FROM meta WHERE key = 'curve_storage'")
            pk = await conn.fetchval("SELECT pk FROM runs WHERE name = $1", run)
            await conn.execute(
                "INSERT INTO series_chunks (run_pk, stream, key, first_line, n, data) "
                "VALUES ($1, 'history', $2, $3, 1, $4)",
                pk,
                key,
                line,
                struct.pack("<d", value),  # a dense chunk: the value alone, little-endian
            )
            if OldRelease.mirrors(state):
                await conn.execute("SET LOCAL flock.mirrored_curves = 'on'")
                await conn.execute(
                    "INSERT INTO run_metrics (run_pk, stream, key) VALUES ($1, 'history', $2) "
                    "ON CONFLICT DO NOTHING",
                    pk,
                    key,
                )
                await conn.execute(
                    "INSERT INTO metric_points SELECT series_id, $3, $4 FROM run_metrics "
                    "WHERE run_pk = $1 AND stream = 'history' AND key = $2",
                    pk,
                    key,
                    line,
                    value,
                )
    finally:
        await conn.close()
