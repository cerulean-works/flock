"""TimescaleDB continuous aggregates for exact dashboard reads, with a live raw tail."""

import asyncio
from collections.abc import Iterable, Sequence
from itertools import groupby
from typing import TYPE_CHECKING

import asyncpg
import numpy as np

from app.api.src.core.history import Curve, History, Series, bucket_starts

if TYPE_CHECKING:
    from app.api.src.core.store import Run
    from app.api.src.db.database import Database

WIDTH = 1024
REFRESH_LINES = 4096
# Every replica shares the same refresh and conversion work for this database.
LOCK = 648932190


async def install(conn: asyncpg.Connection) -> None:
    await conn.execute("""
        ALTER TABLE metric_points SET (timescaledb.enable_columnstore,
            timescaledb.segmentby='series_id', timescaledb.orderby='line');
        CREATE FUNCTION metric_line_now() RETURNS integer LANGUAGE sql STABLE AS $$
            SELECT coalesce(max(greatest(history_line_count, events_line_count)), 0)::int FROM runs
        $$;
        SELECT set_integer_now_func('metric_points', 'metric_line_now');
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
        DECLARE a float8 := v[1]; d float8; i int; z float8;
        BEGIN
            IF cardinality(v) >= 3 AND abs(a) < 'Infinity'::float8 THEN
                d := v[2] - a;
                IF abs(d) < 'Infinity'::float8 THEN
                    FOR i IN 1..cardinality(v) LOOP
                        z := a + (i-1)::float8*d;
                        IF z <> v[i] OR (z=0 AND float8send(z) <> float8send(v[i])) THEN
                            RETURN array_send(v);
                        END IF;
                    END LOOP;
                    RETURN float8send(a) || float8send(d);
                END IF;
            END IF;
            RETURN array_send(v);
        EXCEPTION WHEN numeric_value_out_of_range THEN RETURN array_send(v);
        END $$;
    """)
    await conn.execute(f"""
        CREATE MATERIALIZED VIEW metric_blocks WITH (
            timescaledb.continuous, timescaledb.materialized_only=true
        ) AS SELECT time_bucket({WIDTH}, line) AS bucket, series_id, min(line) AS first_line,
            count(*)::int AS n,
            CASE WHEN max(line)-min(line)+1 <> count(*)
                THEN array_send(array_agg(line ORDER BY line)) END AS locations,
            pack_metric_block(array_agg(value ORDER BY line)) AS samples,
            min(value) FILTER (WHERE value <> 'NaN'::float8) AS low,
            max(value) FILTER (WHERE value <> 'NaN'::float8) AS high
        FROM metric_points GROUP BY 1,2 WITH NO DATA
    """)
    await conn.execute("SELECT install_metric_overviews()")


async def maintain(pool: asyncpg.Pool, *, wait: bool = False, merge_refresh: bool = False) -> None:
    """Publish a per-run frontier only after the corresponding committed rows are refreshed."""
    async with pool.acquire() as conn:
        if wait:
            await conn.execute("SELECT pg_advisory_lock($1::bigint)", LOCK)
        elif not await conn.fetchval("SELECT pg_try_advisory_lock($1::bigint)", LOCK):
            return
        try:
            # An older API can finish installing metric_blocks after the expand migration.
            if not await conn.fetchval("SELECT to_regclass('metric_overviews') IS NOT NULL"):
                await conn.execute("SELECT install_metric_overviews()")
            if merge_refresh:
                # asyncpg resets session GUCs when this worker returns its connection.
                await conn.execute("SET timescaledb.enable_merge_on_cagg_refresh = on")
            rows = await conn.fetch(
                """
                SELECT r.pk,s.stream,coalesce(p.stop,0) AS lo,s.lines/$1*$1 AS hi
                FROM runs r CROSS JOIN LATERAL (VALUES
                    ('history',r.history_line_count),('system',r.events_line_count)
                ) s(stream,lines)
                LEFT JOIN metric_rollup_progress p ON p.run_pk=r.pk AND p.stream=s.stream
                WHERE s.lines/$1*$1-coalesce(p.stop,0) >=
                    CASE WHEN r.state IN ('running','preempting') THEN $2 ELSE $1 END
                UNION ALL
                SELECT d.ticket,NULL,b.lo,b.hi FROM metric_rollup_retired d CROSS JOIN LATERAL (
                    SELECT min(bucket) AS lo, max(bucket)::bigint+$1 AS hi FROM metric_blocks
                    WHERE d.series_id IS NULL OR series_id=d.series_id
                ) b
                ORDER BY lo
                """,
                WIDTH,
                REFRESH_LINES,
            )
            # Merge overlapping windows. Runs can start at line zero after other runs
            # have been materialized. A global Timescale watermark would miss their data.
            ranges: list[tuple[int, int]] = []
            for _, _, lo, hi in rows:
                if lo is None:  # this retired series had no materialized blocks
                    continue
                if ranges and lo <= ranges[-1][1]:
                    ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
                else:
                    ranges.append((lo, hi))
            for lo, hi in ranges:
                await conn.execute(
                    "CALL refresh_continuous_aggregate('metric_blocks', $1::int, $2::int, "
                    "options => '{\"buckets_per_batch\":0}'::jsonb)",
                    lo,
                    hi if hi <= 2**31 - 1 else None,
                )
            # Timescale tracks changes to the lower aggregate, including work by old replicas.
            # A full refresh window also catches deletes beyond the longest remaining run.
            await conn.execute(
                "CALL refresh_continuous_aggregate('metric_overviews', NULL::int, NULL::int)"
            )
            if rows:
                await conn.executemany(
                    "INSERT INTO metric_rollup_progress SELECT pk,$2,$3 FROM runs WHERE pk=$1 "
                    "ON CONFLICT (run_pk,stream) DO UPDATE SET stop=excluded.stop",
                    [(pk, stream, hi) for pk, stream, _, hi in rows if stream is not None],
                )
                tickets = [pk for pk, stream, _, _ in rows if stream is None]
                if tickets:
                    await conn.execute(
                        "DELETE FROM metric_rollup_retired WHERE ticket=ANY($1)", tickets
                    )
            # Keep the open line partition writable. Older chunks segment by series,
            # including for late runs that subsequently insert into a compressed range.
            for (chunk,) in await conn.fetch("""
                SELECT format('%I.%I',chunk_schema,chunk_name)
                FROM timescaledb_information.chunks
                WHERE hypertable_name='metric_points' AND NOT is_compressed
                  AND range_end_integer <= metric_line_now()-4096
                ORDER BY range_start_integer
            """):
                await conn.execute("CALL convert_to_columnstore($1::text::regclass)", chunk)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1::bigint)", LOCK)


# Use one MVCC snapshot for the published frontier, historical blocks and live suffix.
# A caller can hold older run metadata while an ingest or refresh commits.
_WANTED = """
    WITH wanted AS MATERIALIZED (
        SELECT m.run_pk,m.key,m.series_id,r.stop,
               least(r.stop/$5*$5,coalesce(p.stop,0)) AS cut
        FROM unnest($1::bigint[],$2::int[]) r(pk,stop)
        JOIN run_metrics m ON m.run_pk=r.pk AND m.stream=$3
        LEFT JOIN metric_rollup_progress p ON p.run_pk=r.pk AND p.stream=m.stream
        WHERE ($4::text[] IS NULL OR m.key=ANY($4))
    )
"""
_BLOCKS = """
    SELECT w.run_pk,w.key,b.first_line,b.n,b.locations,b.samples,b.low,b.high
    FROM wanted w JOIN metric_blocks b ON b.series_id=w.series_id AND b.bucket<w.cut
"""
_TAIL = """
    UNION ALL
    SELECT w.run_pk,w.key,t.first_line,t.n,t.locations,t.samples,t.low,t.high
    FROM wanted w CROSS JOIN LATERAL (
        SELECT min(line) AS first_line,count(*)::int AS n,
               CASE WHEN max(line)-min(line)+1 <> count(*)
                    THEN array_send(array_agg(line ORDER BY line)) END AS locations,
               array_send(array_agg(value ORDER BY line)) AS samples,
               min(value) FILTER (WHERE value <> 'NaN'::float8) AS low,
               max(value) FILTER (WHERE value <> 'NaN'::float8) AS high
        FROM metric_points WHERE series_id=w.series_id AND line>=w.cut AND line<w.stop
    ) t
    ORDER BY 1,2,3
"""


READ = _WANTED + _BLOCKS + _TAIL

# Probe each series' nearest populated blocks outside the axis window. A sparse
# metric's neighbour can be several thousand lines from the closest dense point.
# Include the axis block for each such neighbour and the unverified axis suffix.
RANGE_READ = (
    _WANTED
    + """
    , bounds AS MATERIALIZED (
        SELECT a.run_pk, coalesce(min(b.bucket) FILTER (WHERE b.high >= $7), a.cut) AS lo,
               coalesce(max(b.bucket) FILTER (WHERE b.low <= $8), -$5) AS hi
        FROM wanted a LEFT JOIN metric_blocks b ON b.series_id=a.series_id AND b.bucket<a.cut
        WHERE a.key=$6 GROUP BY a.run_pk,a.cut
    ), windows AS (
        SELECT w.*, coalesce((
                   SELECT max(bucket) FROM metric_blocks WHERE series_id=w.series_id AND bucket<r.lo
               ),r.lo) AS lo, coalesce((
                   SELECT min(bucket) FROM metric_blocks WHERE series_id=w.series_id
                   AND bucket>r.hi AND bucket<w.cut
               ),r.hi) AS hi
        FROM wanted w JOIN bounds r USING (run_pk)
    ), neighbours AS (
        SELECT run_pk,array_agg(DISTINCT lo) || array_agg(DISTINCT hi) AS buckets
        FROM windows GROUP BY run_pk
    ), ranges AS (
        SELECT w.*, v.stop AS verified, n.buckets
        FROM windows w JOIN unnest($1::bigint[],$9::int[]) v(pk,stop) ON v.pk=w.run_pk
        LEFT JOIN neighbours n ON n.run_pk=w.run_pk AND w.key=$6
    )
    SELECT w.run_pk,w.key,b.first_line,b.n,b.locations,b.samples,b.low,b.high
    FROM ranges w CROSS JOIN LATERAL (
        SELECT first_line,n,locations,samples,low,high FROM metric_blocks
        WHERE series_id=w.series_id AND bucket<w.cut AND bucket BETWEEN w.lo AND w.hi
        UNION ALL
        SELECT first_line,n,locations,samples,low,high FROM metric_blocks
        WHERE w.key=$6 AND series_id=w.series_id AND bucket<w.cut
          AND bucket NOT BETWEEN w.lo AND w.hi
          AND (bucket>=w.verified/$5*$5 OR bucket=ANY(w.buckets))
    ) b
"""
    + _TAIL
)

# Publish only evidence from a still-current run cursor. A writer that holds
# the run lock wins; a subsequent zoom can remember the prefix instead.
KEEP_AXIS = """
    WITH current_runs AS MATERIALIZED (
        SELECT r.pk,v.stop,v.last_value
        FROM unnest($1::bigint[],$2::int[],$3::float8[]) v(pk,stop,last_value)
        JOIN runs r ON r.pk=v.pk
        WHERE v.stop=CASE WHEN $4='history' THEN r.history_line_count ELSE r.events_line_count END
        ORDER BY r.pk FOR SHARE OF r SKIP LOCKED
    )
    INSERT INTO metric_zoom_axes SELECT pk,$4,stop,last_value FROM current_runs
    ON CONFLICT (run_pk,stream) DO UPDATE SET stop=excluded.stop,last_value=excluded.last_value
    WHERE metric_zoom_axes.stop<excluded.stop
"""


class BlockSeries(Series):
    """Original values plus exact extrema for each materialized block and the live tail."""

    def __init__(self, blocks: list[asyncpg.Record]) -> None:
        counts = np.fromiter((b["n"] for b in blocks), dtype=np.int64)
        self.n = int(counts.sum())
        self.starts = np.cumsum(counts) - counts
        self.first = np.fromiter((b["first_line"] for b in blocks), dtype=np.int64)
        self.sparse = np.array([b["locations"] is not None for b in blocks])
        self.affine = np.array([len(b["samples"]) == 16 for b in blocks])
        self.lows = np.asarray([b["low"] for b in blocks], dtype=np.float64)
        self.highs = np.asarray([b["high"] for b in blocks], dtype=np.float64)
        self._rows = np.empty(0, dtype="<i4")
        self._vals = np.empty(0, dtype="<f8")
        self.counts = counts
        self.dense_rows = not self.sparse.any() and np.array_equal(
            self.first - self.first[0], self.starts
        )
        self.row_offsets = np.cumsum(counts * self.sparse) - counts * self.sparse
        self.raw_offsets = np.cumsum(counts * ~self.affine) - counts * ~self.affine
        self.packed_rows = self._elements(blocks, "locations", self.sparse, ">i4")
        self.packed_values = self._elements(blocks, "samples", ~self.affine, ">f8")
        self.heads = np.zeros(len(blocks))
        self.deltas = np.zeros(len(blocks))
        pairs = b"".join(
            b["samples"] for b, affine in zip(blocks, self.affine, strict=True) if affine
        )
        params = np.frombuffer(pairs, dtype=">f8").reshape(-1, 2)
        self.heads[self.affine], self.deltas[self.affine] = params.T
        self.grid_checked = False
        self.grid: tuple[float, float] | None = None

    @staticmethod
    def _elements(
        blocks: list[asyncpg.Record], key: str, keep: np.ndarray, dtype: str
    ) -> np.ndarray:
        # The network-order array format prefixes each non-null element with its byte length.
        data = b"".join(memoryview(b[key])[20:] for b, use in zip(blocks, keep, strict=True) if use)
        return np.frombuffer(data, dtype=[("size", ">i4"), ("v", dtype)])["v"]

    def rows_at(self, indices: np.ndarray) -> np.ndarray:
        if self.dense_rows:
            return (self.first[0] + indices).astype("<i4")
        block = np.searchsorted(self.starts, indices, side="right") - 1
        offset = indices - self.starts[block]
        result = self.first[block] + offset
        sparse = self.sparse[block]
        result[sparse] = self.packed_rows[self.row_offsets[block[sparse]] + offset[sparse]]
        return result.astype("<i4")

    def values_at(self, indices: np.ndarray) -> np.ndarray:
        block = np.searchsorted(self.starts, indices, side="right") - 1
        offset = indices - self.starts[block]
        result = self.heads[block] + self.deltas[block] * offset
        raw = ~self.affine[block]
        result[raw] = self.packed_values[self.raw_offsets[block[raw]] + offset[raw]]
        return result

    @property
    def rows(self) -> np.ndarray:
        if not len(self._rows):
            if self.dense_rows:
                self._rows = np.arange(self.first[0], self.first[0] + self.n, dtype="<i4")
            else:
                self._rows = (
                    np.arange(self.n) + np.repeat(self.first - self.starts, self.counts)
                ).astype("<i4")
                self._rows[np.repeat(self.sparse, self.counts)] = self.packed_rows
        return self._rows

    @property
    def vals(self) -> np.ndarray:
        if not len(self._vals):
            if not np.any(self.affine):
                self._vals = self.packed_values.astype("<f8")
            else:
                mask = np.repeat(self.affine, self.counts)
                counts = self.counts[self.affine]
                offsets = np.flatnonzero(mask) - np.repeat(self.starts[self.affine], counts)
                self._vals = np.empty(self.n)
                self._vals[mask] = (
                    np.repeat(self.heads[self.affine], counts)
                    + np.repeat(self.deltas[self.affine], counts) * offsets
                )
                self._vals[~mask] = self.packed_values
        return self._vals

    def uniform_grid(self, key: str) -> tuple[float, float] | None:
        if not self.grid_checked:
            self.grid = self._uniform_grid()
            self.grid_checked = True
        if self.grid and key == "_step" and not all(n.is_integer() for n in self.grid):
            return None
        return self.grid

    def _uniform_grid(self) -> tuple[float, float] | None:
        if not self.dense_rows or self.first[0] != 0 or self.n < 2:
            return None
        a, b = self.values_at(np.array([0, 1]))
        with np.errstate(over="ignore", invalid="ignore"):
            d = float(b - a)
        if not np.isfinite(a) or not np.isfinite(d) or d <= 0:
            return None
        # Restrict the shortcut to grids whose every multiply and addition is exact in
        # float64, even across block boundaries. Other axes use the reference knot finder.
        p, q = float(a).as_integer_ratio()
        u, v = d.as_integer_ratio()
        scale = max(q, v)
        if abs(p) * (scale // q) + abs(u) * (scale // v) * self.n >= 2**52:
            return None
        if not np.all(self.deltas[self.affine] == d) or not np.array_equal(
            self.heads[self.affine], a + d * self.starts[self.affine]
        ):
            return None
        for start, n, offset in zip(
            self.starts[~self.affine],
            self.counts[~self.affine],
            self.raw_offsets[~self.affine],
            strict=True,
        ):
            if not np.array_equal(
                self.packed_values[offset : offset + n], a + d * np.arange(start, start + n)
            ):
                return None
        return float(a), d

    def envelope(self, starts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Least and greatest value (float64) from each of ``starts`` to the next (D248)."""
        # Whole materialized blocks contribute just extrema. Read individual values only
        # from blocks split by an output boundary, including the last, live block.
        boundary = np.zeros(len(self.starts), dtype=bool)
        i = np.searchsorted(self.starts, starts, side="right") - 1
        boundary[i[self.starts[i] != starts]] = True
        if np.all(boundary):
            with np.errstate(invalid="ignore"):
                return np.fmin.reduceat(self.vals, starts), np.fmax.reduceat(self.vals, starts)
        keep = np.repeat(boundary, self.counts)
        whole = self.starts[~boundary]
        keep[whole] = True
        indices = np.flatnonzero(keep)
        full = np.searchsorted(indices, whole)
        individual = np.ones(len(indices), dtype=bool)
        individual[full] = False
        lo = np.empty(len(indices))
        lo[individual] = self.values_at(indices[individual])
        hi = lo.copy()
        lo[full], hi[full] = self.lows[~boundary], self.highs[~boundary]
        buckets = np.searchsorted(indices, starts)
        with np.errstate(invalid="ignore"):
            return np.fmin.reduceat(lo, buckets), np.fmax.reduceat(hi, buckets)


class RollupHistory(History):
    def axis_for(self, series: BlockSeries, key: str) -> tuple[float, float] | None:
        axis = self.series.get(key)
        if isinstance(axis, BlockSeries) and series.rows_at(np.array([series.n - 1]))[0] < axis.n:
            return axis.uniform_grid(key)
        return None

    def sample(
        self,
        key: str,
        x_key: str = "_step",
        max_points: int = 0,
        envelope: bool = True,
        x_range: tuple[float, float] | None = None,
    ) -> Curve | None:
        ys = self.series.get(key)
        # A range (D268) reads its part of the values, as any history does.
        if not isinstance(ys, BlockSeries) or x_range is not None:
            return super().sample(key, x_key, max_points, envelope, x_range)
        grid = self.axis_for(ys, x_key)
        if not grid:
            return super().sample(key, x_key, max_points, envelope)
        lo = hi = None
        if 0 < max_points < ys.n:
            idx = np.linspace(0, ys.n - 1, max_points).round().astype(np.int64)
            rows, values = ys.rows_at(idx), ys.values_at(idx)
            if envelope:
                lo, hi = ys.envelope(bucket_starts(idx))
        else:
            rows, values = ys.rows, ys.vals
        x = grid[0] + grid[1] * rows.astype(np.float64)
        return Curve(x.astype(np.int64) if x_key == "_step" else x, values, lo, hi)


def _unpack(records: list[asyncpg.Record], runs: Sequence[Run], stream: str) -> list[History]:
    out = {r.pk: RollupHistory(r.lines(stream)) for r in runs}
    for (pk, key), group in groupby(records, key=lambda r: (r["run_pk"], r["key"])):
        blocks = [r for r in group if r["n"]]
        out[pk].series[key] = BlockSeries(blocks) if blocks else Series()
    return [out[r.pk] for r in runs]


def _verify_axis(
    hist: History, key: str, prefix: tuple[int, float] | None
) -> tuple[bool, float | None]:
    """Check the suffix after the verified prefix. Missing x values require a full read
    to find a metric's valid neighbours. An unordered axis uses a mask without neighbours."""
    start, last = prefix or (0, -np.inf)
    if start >= hist.n_rows:
        return True, None
    axis = hist.series.get(key)
    if not isinstance(axis, BlockSeries):
        return False, None
    offset = int(np.searchsorted(axis.rows, start))
    rows, values = axis.rows[offset:], axis.vals[offset:]
    if len(rows) != hist.n_rows - start or rows[0] != start or rows[-1] != hist.n_rows - 1:
        return False, None
    # Rows are strictly increasing. Matching endpoints and count prove this suffix is dense.
    # Keep the one-unit widening for fractional dashboard steps exact in float64.
    ordered = (
        values[0] >= last
        and np.isfinite(values).all()
        and (key != "_step" or (np.abs(values) < 2**52).all())
        and (values[1:] >= values[:-1]).all()
    )
    return bool(ordered), float(values[-1]) if ordered else None


async def histories(
    db: Database,
    runs: Sequence[Run],
    keys: Iterable[str] | None,
    stream: str,
    *,
    x_range: tuple[float, float] | None = None,
    axis: str = "_step",
) -> list[History]:
    ids = [r.pk for r in runs]
    stops = [r.lines(stream) for r in runs]
    wanted = list(keys) if keys is not None else None
    if x_range is None or not runs:
        records = await db.fetch(READ, ids, stops, stream, wanted, WIDTH)
        return await asyncio.to_thread(_unpack, records, runs, stream)

    lo, hi = x_range
    if axis == "_step":
        # Include fractional raw steps that the dashboard truncates into the window.
        lo, hi = lo - 1, hi + 1
    remember = axis == ("_step" if stream == "history" else "_runtime")
    prefixes: dict[int, tuple[int, float]] = {}
    async with (
        db.pool.acquire() as conn,
        conn.transaction(isolation="repeatable_read", readonly=True),
    ):
        if remember:
            prefixes = {
                pk: (stop, value)
                for pk, stop, value in await conn.fetch(
                    "SELECT run_pk,stop,last_value FROM metric_zoom_axes WHERE run_pk=ANY($1) AND stream=$2",
                    ids,
                    stream,
                )
            }
        records = await conn.fetch(
            RANGE_READ,
            ids,
            stops,
            stream,
            wanted,
            WIDTH,
            axis,
            lo,
            hi,
            [prefixes[pk][0] if pk in prefixes else 0 for pk in ids],
        )

        def unpack_range() -> tuple[list[History], list[int], list[tuple[int, int, float]]]:
            hists = _unpack(records, runs, stream)
            fallback, verified = [], []
            for i, hist in enumerate(hists):
                prefix = prefixes.get(ids[i])
                ordered, last = _verify_axis(hist, axis, prefix)
                if not ordered:
                    fallback.append(i)
                elif (
                    remember
                    and last is not None
                    and hist.n_rows - (prefix[0] if prefix else 0) >= WIDTH
                ):
                    verified.append((ids[i], hist.n_rows, last))
            return hists, fallback, verified

        result, fallback, verified = await asyncio.to_thread(unpack_range)
        if fallback:
            retry = [runs[i] for i in fallback]
            records = await conn.fetch(
                READ, [r.pk for r in retry], [r.lines(stream) for r in retry], stream, wanted, WIDTH
            )
            for i, hist in zip(
                fallback, await asyncio.to_thread(_unpack, records, retry, stream), strict=True
            ):
                result[i] = hist
    if verified:
        pks, lines, last_values = zip(*verified, strict=True)
        await db.execute(KEEP_AXIS, pks, lines, last_values, stream)
    return result
