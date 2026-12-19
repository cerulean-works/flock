"""Writes to TimescaleDB's ``metric_points`` while a database is still in its ``active`` curve
storage (design 044, D289). Releases before 044 read curves from these points, so every
replica writes them until ``curve_migration.switch`` ends that storage. Nothing reads them.
"""

import asyncpg

from app.api.src.core.history import Series

# metric_rollups.WIDTH of the releases that read rollups: the lines one block covers.
ROLLUP_WIDTH = 1024


async def write(
    conn: asyncpg.Connection, run_pk: int, streams: dict[str, dict[str, Series]]
) -> None:
    """Append points under the caller's run lock, in the raw lines' transaction."""
    series = {
        (stream, key): values
        for stream, metrics in streams.items()
        for key, values in metrics.items()
    }
    if not series:
        return
    stream_names, keys = zip(*series, strict=True)
    # A run has one writer at a time. Avoid allocating new identity values for existing keys.
    catalog = await conn.fetch(
        """
        WITH wanted AS (SELECT * FROM unnest($2::text[],$3::text[]) k(stream,key)), existing AS (
            SELECT m.stream,m.key,m.series_id FROM run_metrics m
            JOIN wanted USING (stream,key) WHERE m.run_pk=$1
        ), added AS (
            INSERT INTO run_metrics (run_pk, stream, key)
            SELECT $1, w.stream, w.key FROM wanted w
            WHERE NOT EXISTS (SELECT FROM existing e WHERE e.stream=w.stream AND e.key=w.key)
            RETURNING stream,key,series_id
        )
        SELECT * FROM existing UNION ALL SELECT * FROM added
        """,
        run_pk,
        stream_names,
        keys,
    )
    await conn.copy_records_to_table(
        "metric_points",
        columns=("series_id", "line", "value"),
        records=(
            (series_id, int(line), float(value))
            for stream, key, series_id in catalog
            for line, value in zip(series[stream, key].rows, series[stream, key].vals, strict=True)
        ),
    )


async def drop_history(conn: asyncpg.Connection, run_pk: int, cut: int) -> None:
    """A rewind's delete of a run's history points from line ``cut`` on. Older replicas read
    materialized blocks below a run's rollup progress, so that goes back to the cut's block."""
    await conn.execute(
        "DELETE FROM metric_points p USING run_metrics m WHERE m.run_pk = $1 "
        "AND m.stream = 'history' AND p.series_id = m.series_id AND p.line >= $2",
        run_pk,
        cut,
    )
    await conn.execute(
        "UPDATE metric_rollup_progress SET stop = least(stop, $2) "
        "WHERE run_pk = $1 AND stream = 'history'",
        run_pk,
        cut // ROLLUP_WIDTH * ROLLUP_WIDTH,
    )
