"""Point-per-row metric history and its TimescaleDB schema."""

import asyncio
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, NamedTuple

import asyncpg
import numpy as np

from app.api.src.core.history import History, Series

if TYPE_CHECKING:
    from app.api.src.core.store import Run
    from app.api.src.db.database import Database


async def install(conn: asyncpg.Connection, *, hypertable: bool, rollups: bool = False) -> None:
    """Install the experimental layout in an empty, migrated benchmark database."""
    async with conn.transaction():
        await conn.execute("LOCK TABLE flock_instances, runs IN ACCESS EXCLUSIVE MODE")
        if await conn.fetchval(
            "SELECT EXISTS (SELECT FROM runs) OR EXISTS (SELECT FROM flock_instances)"
        ):
            raise ValueError("the point storage experiment needs a fresh, offline database")
        await create_schema(conn, hypertable=hypertable, rollups=rollups)
        await conn.execute(
            "INSERT INTO meta (key, value) VALUES ('experiment_metric_points', $1)",
            "timescale_native" if rollups else "timescale" if hypertable else "points",
        )


async def create_schema(conn: asyncpg.Connection, *, hypertable: bool, rollups: bool) -> None:
    if hypertable or rollups:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    await conn.execute("""
        ALTER TABLE run_metrics ADD COLUMN series_id bigint GENERATED ALWAYS AS IDENTITY UNIQUE;
        CREATE TABLE metric_points (
            series_id bigint NOT NULL,
            line int NOT NULL, value float8 NOT NULL, PRIMARY KEY (series_id, line)
        )
    """)
    if hypertable or rollups:
        await conn.execute(
            "SELECT create_hypertable('metric_points', by_range('line', 65536), "
            "create_default_indexes => false)"
        )
    # Creating a Timescale chunk with an outgoing FK takes a strong lock on its parent.
    # Concurrent first writers already hold row-exclusive locks on run_metrics, causing
    # a lock-upgrade deadlock. Writers resolve IDs inside the run transaction; remove
    # points here when the regular run FK cascades to its metric catalog.
    await conn.execute("""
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
            FOR EACH STATEMENT EXECUTE FUNCTION truncate_metric_points()
    """)
    if rollups:
        from app.api.src.core import metric_rollups

        await metric_rollups.install(conn)


async def layout(conn: asyncpg.Connection | asyncpg.Pool) -> str | None:
    return await conn.fetchval("SELECT value FROM meta WHERE key='experiment_metric_points'")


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


async def histories(
    db: Database, runs: Sequence[Run], keys: Iterable[str] | None, stream: str, from_line: int = 0
) -> list[History]:
    by_pk = {r.pk: History(r.lines(stream)) for r in runs}
    wanted = list(keys) if keys is not None else None
    if wanted == []:
        names = await db.fetch(
            "SELECT run_pk,key FROM run_metrics WHERE run_pk=ANY($1) AND stream=$2",
            list(by_pk),
            stream,
        )
        pending: dict[int, list[str]] = {}
        for pk, key in names:
            pending.setdefault(pk, []).append(key)
        return [History(r.lines(stream), pending.get(r.pk, ())) for r in runs]
    # Send packed network-order arrays. Decoding millions of asyncpg records or Python floats
    # on the API event loop would stall unrelated requests. A 1-D PG array header is 20 bytes.
    records = await db.fetch(
        """
        SELECT m.run_pk, m.key, s.lines, s.vals
        FROM unnest($1::bigint[], $5::int[]) AS r(pk,stop)
        JOIN run_metrics m ON m.run_pk=r.pk CROSS JOIN LATERAL (
            SELECT array_send(array_agg(line)) AS lines, array_send(array_agg(value)) AS vals
            FROM (SELECT line, value FROM metric_points WHERE series_id=m.series_id
                  AND line >= $4 AND line < r.stop ORDER BY line) p
        ) s
        WHERE m.stream=$2 AND ($3::text[] IS NULL OR m.key=ANY($3))
        """,
        list(by_pk),
        stream,
        wanted,
        from_line,
        [h.n_rows for h in by_pk.values()],
    )

    def unpack() -> list[History]:
        for pk, key, lines, vals in records:
            if lines is None:
                # A known axis with no samples produces an empty curve for its metrics.
                by_pk[pk].series[key] = Series()
                continue
            # array_send prefixes each non-null element with its four-byte length.
            rows = np.frombuffer(lines, dtype=[("size", ">i4"), ("v", ">i4")], offset=20)
            values = np.frombuffer(vals, dtype=[("size", ">i4"), ("v", ">f8")], offset=20)
            by_pk[pk].series[key] = Series(rows["v"].astype("<i4"), values["v"].astype("<f8"))
        return [by_pk[r.pk] for r in runs]

    return await asyncio.to_thread(unpack)


class Sample(NamedTuple):
    n_raw: int
    dx: float
    x: np.ndarray
    y: np.ndarray
    lo: np.ndarray | None
    hi: np.ndarray | None


# Each displayed point owns raw indices from the rounded midpoint with its left neighbour to
# the midpoint with its right. Compute the two neighbouring sample indices by integer division,
# so each joined point is visited once and the same spike belongs to the same slot as in FLK2.
SAMPLE = """
    -- Keep each index-ordered series scan independent. Flattening these subqueries allowed
    -- a nested loop to probe every time partition for each of a million matching lines.
    WITH y AS (
        SELECT line, value FROM metric_points
        WHERE series_id=(SELECT series_id FROM run_metrics WHERE run_pk=$1 AND stream=$2 AND key=$3)
          AND line < $6 ORDER BY line OFFSET 0
    ), x AS (
        SELECT line, value FROM metric_points
        WHERE series_id=(SELECT series_id FROM run_metrics WHERE run_pk=$1 AND stream=$2 AND key=$4)
          AND line < $6 AND value <> 'NaN'::float8 ORDER BY line OFFSET 0
    ), aligned AS (
        SELECT y.line, y.value AS y, CASE WHEN $4 <> '_step' THEN x.value
            WHEN x.value >= 9223372036854775808::float8 OR x.value < -9223372036854775808::float8
                THEN -9223372036854775808::float8 ELSE trunc(x.value) END AS x
        FROM y JOIN x USING (line)
    ), ranked AS (
        SELECT row_number() OVER w - 1 AS i, count(*) OVER () AS n,
               x - lag(x) OVER w AS dx, x, y FROM aligned WINDOW w AS (ORDER BY line)
    ), pairs AS (
        SELECT *, least($5::int,n)-1 AS k,
               coalesce(i * (least($5::int,n)-1) / nullif(n-1,0),0) AS left_slot
        FROM ranked
    ), slots AS (
        SELECT *, CASE WHEN k=0 THEN 0 WHEN left_slot=k THEN k
            WHEN i >= (((left_slot*(n-1)+k/2)/k) + (((left_slot+1)*(n-1)+k/2)/k) + 1)/2
            THEN left_slot+1 ELSE left_slot END AS slot FROM pairs
    ), marked AS (
        SELECT *, i=coalesce((slot*(n-1)+k/2)/nullif(k,0),0) AS chosen FROM slots
    )
    SELECT max(n), max(x) FILTER (WHERE chosen), max(y) FILTER (WHERE chosen),
           min(y) FILTER (WHERE y <> 'NaN'::float8), max(y) FILTER (WHERE y <> 'NaN'::float8),
           min(CASE WHEN dx='NaN'::float8 THEN 0 ELSE dx END), max(dx)
    FROM marked GROUP BY slot ORDER BY slot
"""


async def sample(
    db: Database, run_pk: int, stream: str, key: str, axis: str, cap: int, stop: int
) -> Sample | None:
    records = await db.fetch(SAMPLE, run_pk, stream, key, axis, cap, stop)
    if not records:
        return None
    n = records[0][0]
    columns = np.asarray([r[1:] for r in records], dtype=np.float64).T
    x, y, lo, hi, mins, maxes = columns
    dx = 0.0
    if n > 1:
        smallest = np.nanmin(mins) if not np.isnan(mins).all() else np.nan
        if smallest > 0 and smallest == np.nanmax(maxes):
            dx = float(smallest)
    with np.errstate(over="ignore"):
        return Sample(
            n,
            dx,
            x,
            y.astype("<f4"),
            lo.astype("<f4") if n > cap else None,
            hi.astype("<f4") if n > cap else None,
        )
