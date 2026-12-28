"""Design 037's curve storage, as releases before 044 installed it, for tests of the contract
that drops it (design 044, D294). The SQL is frozen from those releases' ``metric_points``,
``metric_rollups`` and ``curve_migration`` modules. ``metric_points`` is an ordinary table here,
without its hypertable and continuous aggregates: nothing runs TimescaleDB any more (048)."""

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


async def install(url: str, state: str = "active") -> None:
    """Install 037's curve storage on the migrated database ``url`` in ``state``: ``active``
    with every packed point copied to ``metric_points``, or ``copying`` with nothing copied.
    Then apply migration 0035 again, as an upgrade from 0034 would after it."""
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            await conn.execute(POINTS)
            await conn.execute(POINT_TRIGGERS)
            await conn.execute(ROLLUP_TABLES)
            await conn.execute("INSERT INTO meta (key, value) VALUES ('curve_storage', 'copying')")
            await conn.execute(JOURNAL)
            if state == "active":
                await copy(conn)
                await conn.execute("DELETE FROM curve_migration_pending")
                await conn.execute("UPDATE meta SET value = 'active' WHERE key = 'curve_storage'")
            await conn.execute((MIGRATIONS / "0035_packed_curves.sql").read_text())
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
