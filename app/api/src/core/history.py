from collections import OrderedDict
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple, Self

import numpy as np

from app.api.src.utils import flatten

if TYPE_CHECKING:
    import asyncpg


class Series:
    """Append-only (row, value) pairs for one metric, backed by doubling numpy buffers."""

    __slots__ = ("_rows", "_vals", "n")

    ROW_DTYPE = np.dtype("<i4")
    VALUE_DTYPE = np.dtype("<f8")

    def __init__(self, rows: np.ndarray | None = None, vals: np.ndarray | None = None) -> None:
        if rows is None or vals is None:
            self._rows = np.empty(16, dtype=self.ROW_DTYPE)
            self._vals = np.empty(16, dtype=self.VALUE_DTYPE)
            self.n = 0
        else:
            # May be read-only views over a compacted blob; ``extend`` copies before writing.
            self._rows = rows
            self._vals = vals
            self.n = len(rows)

    @property
    def rows(self) -> np.ndarray:
        return self._rows[: self.n]

    @property
    def vals(self) -> np.ndarray:
        return self._vals[: self.n]

    def extend(self, rows: list[int], vals: list[float]) -> None:
        need = self.n + len(rows)
        if need > len(self._rows) or not self._rows.flags.writeable:
            cap = max(16, need, 2 * len(self._rows))
            new_rows = np.empty(cap, dtype=self.ROW_DTYPE)
            new_vals = np.empty(cap, dtype=self.VALUE_DTYPE)
            new_rows[: self.n] = self._rows[: self.n]
            new_vals[: self.n] = self._vals[: self.n]
            self._rows, self._vals = new_rows, new_vals
        self._rows[self.n : need] = rows
        self._vals[self.n : need] = vals
        self.n = need

    def encode(self, first_line: int = 0) -> bytes:
        """``rows (int32[n]) || values (float64[n])``, little-endian.

        A series logged on every line from ``first_line`` on (rows ``first_line..+n-1``: a
        chunk's lines, see D78, or ``0..n-1`` for a whole series) omits its rows.
        """
        rows = self.rows
        # Rows strictly increase, so the ends tell whether every line in between is there.
        if self.n and rows[0] == first_line and rows[-1] == first_line + self.n - 1:
            return self.vals.tobytes()
        return rows.tobytes() + self.vals.tobytes()

    @classmethod
    def decode(cls, blob: bytes, n: int, first_line: int = 0) -> Self:
        if len(blob) == n * cls.VALUE_DTYPE.itemsize:  # dense: rows were omitted
            rows = np.arange(first_line, first_line + n, dtype=cls.ROW_DTYPE)
            return cls(rows, np.frombuffer(blob, dtype=cls.VALUE_DTYPE, count=n))
        rows = np.frombuffer(blob, dtype=cls.ROW_DTYPE, count=n)
        offset = n * cls.ROW_DTYPE.itemsize
        return cls(rows, np.frombuffer(blob, dtype=cls.VALUE_DTYPE, count=n, offset=offset))

    @classmethod
    def concat(cls, parts: list[Self]) -> Self:
        """One series of ``parts`` in line order (chunks of one metric, oldest first)."""
        if len(parts) == 1:
            return parts[0]
        return cls(np.concatenate([p.rows for p in parts]), np.concatenate([p.vals for p in parts]))


class Curve(NamedTuple):
    """A metric's points against an x axis. When sampled, ``lo`` and ``hi`` hold per point the
    least and greatest raw value it stands for (D248); None when every point is there."""

    x: np.ndarray
    y: np.ndarray
    lo: np.ndarray | None = None
    hi: np.ndarray | None = None


def bucket_starts(idx: np.ndarray) -> np.ndarray:
    """For sorted sampled raw indices, where each one's bucket starts: a sampled point stands
    for the raw points nearer to it than to its neighbors (D248)."""
    starts = np.empty(len(idx), dtype=np.int64)
    if len(idx):
        starts[0] = 0
        starts[1:] = (idx[:-1] + idx[1:] + 1) // 2
    return starts


def sampled_envelope(y: np.ndarray, idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per sampled raw index in ``idx``, the least and greatest of the raw values ``y`` it
    stands for (float64; D248). NaN ones are skipped, unless all are."""
    starts = bucket_starts(idx)
    with np.errstate(invalid="ignore"):
        return np.fmin.reduceat(y, starts), np.fmax.reduceat(y, starts)


def in_range(x: np.ndarray, x_range: tuple[float, float]) -> slice | np.ndarray | None:
    """Which of the points at ``x`` a chart zoomed into ``x_range`` draws: those within it,
    with the one before it and the one after where there are, so lines run to the range's
    edges (D264). Only those within when ``x`` isn't in order (a mask). None when no line is
    in the range: no point within it, and no line across it."""
    lo, hi = x_range
    if len(x) > 1 and np.any(x[1:] < x[:-1]):
        keep = (x >= lo) & (x <= hi)
        return keep if keep.any() else None
    first = int(np.searchsorted(x, lo, "left"))  # the first point at or after lo
    end = int(np.searchsorted(x, hi, "right"))  # the first point after hi
    if first == end and (first == 0 or end == len(x)):
        return None
    return slice(max(0, first - 1), min(len(x), end + 1))


class History:
    """All numeric history series of one run.

    Every metric's name is known, and the series of those ``Store.histories`` was asked for
    are loaded from the run's chunks (D78). Reading one that wasn't asked for is an error.
    """

    __slots__ = ("_pending", "n_rows", "series")

    def __init__(self, n_rows: int = 0, pending: Iterable[str] = ()) -> None:
        self.n_rows = n_rows
        self.series: dict[str, Series] = {}
        self._pending: set[str] = set(pending)

    @property
    def complete(self) -> bool:
        return not self._pending

    def keys(self) -> list[str]:
        return sorted(self.series.keys() | self._pending)

    def get(self, key: str) -> Series | None:
        if key in self._pending:
            raise LookupError(f"history series {key!r} has not been loaded")
        return self.series.get(key)

    def append_rows(self, start_row: int, rows: Iterable[dict]) -> None:
        """Append parsed history lines, the first of which is line ``start_row``."""
        if self._pending:
            raise LookupError("cannot append to a partially loaded history")
        pending: dict[str, tuple[list[int], list[float]]] = {}
        row = start_row
        for data in rows:
            for key, value in flatten(data).items():
                # Only plottable scalars (bools as 0/1) become series.
                if not isinstance(value, (int, float)):
                    continue
                bucket = pending.get(key)
                if bucket is None:
                    bucket = pending[key] = ([], [])
                bucket[0].append(row)
                bucket[1].append(float(value))
            row += 1
        for key, (idx, vals) in pending.items():
            series = self.series.get(key)
            if series is None:
                series = self.series[key] = Series()
            series.extend(idx, vals)
        self.n_rows = max(self.n_rows, row)

    def x_at(self, x_key: str, rows: np.ndarray) -> np.ndarray:
        """Values of ``x_key`` at history ``rows`` (NaN where it wasn't logged)."""
        xs = self.get(x_key)
        if xs is None or xs.n == 0 or len(rows) == 0:
            return np.full(len(rows), np.nan)
        if int(xs.rows[-1]) == xs.n - 1 and int(rows[-1]) < xs.n:
            return xs.vals[rows]  # dense x (``_step``, ``_runtime``, ...): row == position
        # A sparse axis, or one read only from a late chunk on (an SSE replay), is looked
        # up rather than spread over an array as long as the run.
        if xs.rows[0] > 0 or xs.n * 2 < self.n_rows:
            pos = np.searchsorted(xs.rows, rows)
            pos = np.minimum(pos, xs.n - 1)
            return np.where(xs.rows[pos] == rows, xs.vals[pos], np.nan)
        # Chunks can be newer than the run metadata read before them, and the axis may
        # extend past this metric's last row. Include both series when sizing the lookup.
        dense = np.full(max(self.n_rows, int(xs.rows[-1]) + 1, int(rows[-1]) + 1), np.nan)
        dense[xs.rows] = xs.vals
        return dense[rows]

    def curve(
        self, key: str, x_key: str = "_step", max_points: int = 0
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """``(x, y)`` arrays for metric ``key`` plotted against ``x_key``."""
        sampled = self.sample(key, x_key, max_points, envelope=False)
        return None if sampled is None else (sampled.x, sampled.y)

    def sample(
        self,
        key: str,
        x_key: str = "_step",
        max_points: int = 0,
        envelope: bool = True,
        x_range: tuple[float, float] | None = None,
    ) -> Curve | None:
        """Metric ``key`` against ``x_key``, at most ``max_points`` evenly spaced points (both
        ends kept), each with its envelope when some were left out (D248). With ``x_range``,
        only the points a chart zoomed into it draws (``in_range``), sampled alike (D268);
        None when it draws none."""
        ys = self.get(key)
        if ys is None or ys.n == 0 or self.get(x_key) is None:
            return None
        y = ys.vals
        x = self.x_at(x_key, ys.rows)
        keep = ~np.isnan(x)
        if not keep.all():
            x, y = x[keep], y[keep]
        if x_range is not None:
            part = in_range(x, x_range)
            if part is None:
                return None
            x, y = x[part], y[part]
        lo = hi = None
        if 0 < max_points < len(x):
            idx = np.unique(np.linspace(0, len(x) - 1, max_points).round().astype(np.int64))
            if envelope:
                lo, hi = sampled_envelope(y, idx)
            x, y = x[idx], y[idx]
        if x_key == "_step":
            x = x.astype(np.int64)
        return Curve(x, y, lo, hi)

    # wandb bookkeeping logged on every line, which dashboards can use as x axes.
    TIME_KEYS = ("_runtime", "_timestamp")

    def delta(
        self, from_row: int, x_key: str = "_step"
    ) -> dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """Points logged at or after line ``from_row``: ``{key: (rows, x, y)}`` per metric, and
        for ``TIME_KEYS`` other than ``x_key``.

        Used to stream new points to dashboards and to replay what a dashboard missed between
        rendering a snapshot (which records each run's line count) and subscribing.
        """
        out = {}
        for key in self.keys():
            # Other wandb bookkeeping (_step, _wandb.runtime, ...) is not a metric.
            if key.startswith("_") and (key not in self.TIME_KEYS or key == x_key):
                continue
            series = self.get(key)
            if series is None or series.n == 0:
                continue
            start = int(np.searchsorted(series.rows, from_row))
            if start >= series.n:
                continue
            rows = series.rows[start:]
            y = series.vals[start:]
            x = self.x_at(x_key, rows)
            keep = ~np.isnan(x)
            if not keep.all():
                rows, x, y = rows[keep], x[keep], y[keep]
            if len(rows):
                out[key] = (rows, x.astype(np.int64) if x_key == "_step" else x, y)
        return out


async def write_chunks(
    conn: asyncpg.Connection,
    run_pk: int,
    stream: str,
    first_line: int,
    series: dict[str, Series],
    replace: bool = False,
) -> None:
    """Insert one chunk per metric starting at ``first_line``, and note new metrics; with
    ``replace``, the stream's existing chunks go first."""
    if replace:
        await conn.execute(
            "DELETE FROM series_chunks WHERE run_pk = $1 AND stream = $2", run_pk, stream
        )
    if not series:
        return
    keys = list(series)
    await conn.execute(
        """
        WITH chunks AS (
            INSERT INTO series_chunks (run_pk, stream, key, first_line, n, data)
            SELECT $1, $2, key, $3, n, data
            FROM unnest($4::text[], $5::int[], $6::bytea[]) AS t(key, n, data)
        )
        INSERT INTO run_metrics (run_pk, stream, key)
        SELECT $1, $2, key FROM unnest($4::text[]) AS t(key)
        ON CONFLICT DO NOTHING
        """,
        run_pk,
        stream,
        first_line,
        keys,
        [series[key].n for key in keys],
        [series[key].encode(first_line) for key in keys],
    )


class SampledCache:
    """Finished runs' curves as snapshots send them, sampled, so a page shown again needn't
    read their series (D245).

    Keys name a run's stream at a line count, a series, its x axis and its point cap: series
    only grow (D78) and run pks aren't reused, so an entry never goes stale; a resumed run
    logs more lines and gets new ones. Least recently used entries go past ``max_bytes``.
    What other pages read of runs is kept here too, at the version of each run's row
    (``Store.versions``): table cells, the leaderboard's scores, groups' best runs. So are
    comparisons of two eval runs. An entry put with a ``version`` is found at that one only, and
    the next one replaces it, so a run being written leaves no entry behind at each write.
    """

    def __init__(self, max_bytes: int = 256 << 20) -> None:
        self.max_bytes = max_bytes
        self.bytes = 0
        self._entries: OrderedDict[tuple, tuple[Any, int, Any]] = OrderedDict()

    MISSING: ClassVar[object] = object()

    def get(self, key: tuple, version: Any = None) -> Any:
        """The value kept at ``key`` (None counts: a series with no plottable points), or
        ``MISSING``, also when it was kept at another ``version``."""
        entry = self._entries.get(key)
        if entry is None or entry[2] != version:
            return self.MISSING
        self._entries.move_to_end(key)
        return entry[0]

    def put(self, key: tuple, value: Any, size: int, version: Any = None) -> None:
        if size > self.max_bytes:
            return
        old = self._entries.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        self._entries[key] = (value, size, version)
        self.bytes += size
        while self.bytes > self.max_bytes:
            _, (_, gone, _) = self._entries.popitem(last=False)
            self.bytes -= gone

    def __len__(self) -> int:
        return len(self._entries)
