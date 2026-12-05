import asyncio
import logging
import re
import struct
import time
from collections.abc import AsyncIterator, Sequence
from typing import Annotated, Any, Literal, NamedTuple

import asyncpg
import numpy as np
import orjson
from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse

from app.api.src.api.deps import APIError, ReadableProjectDep, ReadableRunDep, StoreDep, ViewerDep
from app.api.src.api.runs import RunSelection, zoom_range
from app.api.src.core import metric_points, metric_rollups, query
from app.api.src.core.history import History, bucket_starts, in_range, sampled_envelope
from app.api.src.core.leaderboard import heldout
from app.api.src.core.live import Hub
from app.api.src.core.metric_defs import step_metrics
from app.api.src.core.store import Project, Run, Store

# The dashboard's reads answer outsiders too, on public projects (D112).
public = APIRouter(prefix="/api/v1", tags=["dashboard"])
log = logging.getLogger(__name__)


# A kept Piece (D246): n_raw, kind, base and dx, then x values (f32, u32 or f64 by kind, none
# for "even"), y values (f32), and with PIECE_ENV the envelope's lo and hi (f32, D248).
PIECE_KINDS = ("even", "sys", "step", "f64")
PIECE_X_DTYPES = {"sys": "<f4", "step": "<u4", "f64": "<f8"}
PIECE_HEAD = struct.Struct("<qBdd")
PIECE_ENV = 0x80  # set in the kind byte: lo and hi follow y


class Piece(NamedTuple):
    """One run's curve of one metric as a snapshot sends it: ``kind`` "even" (x values are
    ``base + i·dx``, none sent), "sys" (f32 offsets from ``base``), "step" (u32 offsets from
    ``base``) or "f64"."""

    n_raw: int
    kind: str
    base: float
    dx: float
    x: np.ndarray | None
    y: np.ndarray
    # A sampled curve's envelope: per point, the least and greatest value of the raw points it
    # stands for (D248). None when every point was sent.
    lo: np.ndarray | None = None
    hi: np.ndarray | None = None

    @classmethod
    def encode(cls, piece: Piece | None) -> bytes:
        """As kept in ``series_samples`` (D246); empty for a series with no plottable points."""
        if piece is None:
            return b""
        code = PIECE_KINDS.index(piece.kind)
        lo_hi = b""
        if piece.lo is not None and piece.hi is not None:
            code |= PIECE_ENV
            lo_hi = piece.lo.tobytes() + piece.hi.tobytes()
        head = PIECE_HEAD.pack(piece.n_raw, code, piece.base, piece.dx)
        x = piece.x.tobytes() if piece.x is not None else b""
        return head + x + piece.y.tobytes() + lo_hi

    @classmethod
    def decode(cls, data: bytes) -> Piece | None:
        if not data:
            return None
        n_raw, code, base, dx = PIECE_HEAD.unpack_from(data)
        kind, env = PIECE_KINDS[code & ~PIECE_ENV], bool(code & PIECE_ENV)
        body = memoryview(data)[PIECE_HEAD.size :]
        x_dtype = PIECE_X_DTYPES.get(kind)
        # y is f32, and so are lo and hi when there's an envelope
        per_point = (np.dtype(x_dtype).itemsize if x_dtype else 0) + (12 if env else 4)
        n = len(body) // per_point
        x = None
        if x_dtype:
            x = np.frombuffer(body, x_dtype, n)
            body = body[x.nbytes :]
        y = np.frombuffer(body, "<f4", n)
        if not env:
            return cls(n_raw, kind, base, dx, x, y)
        lo = np.frombuffer(body, "<f4", n, 4 * n)
        return cls(n_raw, kind, base, dx, x, y, lo, np.frombuffer(body, "<f4", n, 8 * n))

    @staticmethod
    def encode_knots(knots: tuple[np.ndarray, np.ndarray] | None) -> bytes:
        if knots is None:
            return b""
        return knots[0].astype("<f8").tobytes() + knots[1].astype("<f8").tobytes()

    @staticmethod
    def decode_knots(data: bytes) -> tuple[np.ndarray, np.ndarray] | None:
        if not data:
            return None
        n = len(data) // 16
        return np.frombuffer(data, "<f8", n), np.frombuffer(data, "<f8", n, n * 8)


WorkspaceLayout = Literal["table", "charts", "evals", "group"]
# Columns consumed by the Evals preset for rankings, task units and comparable settings.
EVAL_COLUMN = re.compile(
    r"^(?:summary\.suites/|summary\..*/(?:bpb|bits_per_byte|loss_per_token|perplexity|acc[^/]*)$"
    r"|config\.suite_(?:members|hashes)\.|config\.(?:dtype|attention|sdpa_backend|batch_tokens|add_bos|device|model)$)"
)


class Snapshot:
    """A page of the runs table with every column and every metric's curve, as one binary blob.

    See Flock docs for the wire format.
    """

    MAGIC = b"FLK2"
    # Total points per snapshot; per-series resolution shrinks as runs × metrics grows.
    POINT_BUDGET = 2_000_000
    MIN_POINTS = 32
    # Most points per system metric's series: noisy monitoring, read at a glance (D242).
    SYSTEM_POINTS = 150
    # Most knots an x-axis mapping of a step metric keeps; they rarely need many (see _knots).
    AXIS_POINTS = 2048
    # Run attributes shown before config.* and summary.*; display_name is the row label.
    INFO_COLUMNS = (
        "state",
        "name",
        "created_at",
        "updated_at",
        "owner",
        "tags",
        "group",
        "job_type",
        "notes",
        "host",
        "program",
        "commit",
        "sweep",
        "exitcode",
    )
    TIME_COLUMNS = frozenset({"created_at", "updated_at", "heartbeat_at", "summary._timestamp"})
    DURATION_COLUMNS = frozenset({"summary._runtime"})

    @classmethod
    async def build(
        cls,
        store: Store,
        project: Project,
        selection: RunSelection | Run,
        offset: int,
        limit: int,
        max_points: int,
        system: bool = False,
        inline: int | None = None,
        *,
        points: int | None = None,
        table: bool = True,
        history: bool = True,
        system_curves: bool = True,
        layout: WorkspaceLayout | None = None,
        metric_keys: Sequence[str] | None = None,
        mappings: bool = True,
        extra_axes: Sequence[str] = (),
        system_cap: int | None = None,
        x_range: tuple[float, float] | None = None,
    ) -> bytes:
        """``inline`` set: curves only for the first ``inline`` runs and the active ones, the
        others listed as ``pending`` (D238). ``points`` fixes the logged metrics' per-series
        cap, so curves read later match a snapshot's (D239). ``table`` off: no columns.
        ``history`` off: no logged metrics. ``system_curves`` off: system metrics are named
        but their curves left out, for the page to read later (D241). ``x_range``: only the
        part of each curve within it, on the curve's own x (``_step``, or ``_runtime`` for
        system metrics), sampled at the same caps, and no mappings: a zoomed chart (D264)."""
        if isinstance(selection, Run):
            # A single-run chart has its own cursor. Opening or zooming it needs no project scan.
            runs, total = [selection], 1
            ordinals, runs_total, active = [0], 1, int(selection.active)
        else:
            runs, total = await selection.select(store, project, offset, limit)
            ordinals = await store.ordinals(project, runs)
            runs_total, active = await store.run_counts(project)
        if table:
            found = {c.name: c for c in await query.columns(store.db.pool, project.pk)}
        else:
            found = {}
        names = list(found)  # sorted
        columns = [
            *(c for c in cls.INFO_COLUMNS if c in found),
            *(c for c in names if c.startswith("config.")),
            *(c for c in names if c.startswith("summary.")),
        ]
        projected = columns
        if layout:
            # A laptop viewport plus the table's overscan. Keep the full schema for scrolling.
            wanted = set(columns[:15])
            if layout in ("evals", "group"):
                wanted.update(key for key in columns if EVAL_COLUMN.match(key))
            projected = [key for key in columns if key in wanted]
        if projected:
            values = await query.cells(
                store.db.pool, project.pk, [run.pk for run in runs], projected
            )
        else:
            values = {}
        # Held-out suites start hidden on the page (040): their scores, hashes and members, and
        # the metrics and hashes of every task the page's runs list under them. Suites are named
        # from the project's columns, so one no run of the page logged is marked too. Each run's
        # own members are walked, so no path one run never logged hides a task; they are read
        # here, only when a held-out suite is named and the page doesn't send them.
        named = []
        for key in columns:
            if key.startswith(("config.suite_members.", "config.suite_hashes.")):
                named.append(key.split(".", 2)[2])
            elif key.startswith("summary.suites/"):
                named.append(key.removeprefix("summary.suites/"))
        held_out = heldout(named, {})
        member_keys = [key for key in columns if key.startswith("config.suite_members.")]
        unsent = [key for key in member_keys if key not in values] if held_out else []
        read = await query.cells(store.db.pool, project.pk, [run.pk for run in runs], unsent)
        for r in range(len(runs) if held_out else 0):
            members = {}
            for key in member_keys:
                names = (values[key] if key in values else read[key])[r]
                if isinstance(names, list):
                    suite = key.removeprefix("config.suite_members.")
                    members[suite] = [name for name in names if isinstance(name, str)]
            held_out |= heldout(named, members)
        held_columns = set()
        for key in columns:
            if key.startswith(
                ("config.suite_members.", "config.suite_hashes.", "config.task_hashes.")
            ):
                name = key.split(".", 2)[2]
            elif key.startswith("summary.") and "/" in key:  # a suite's score or a task's metric
                name = key.removeprefix("summary.").removeprefix("suites/").partition("/")[0]
            else:
                continue
            if name in held_out:
                held_columns.add(key)
        if layout:
            charts = layout == "charts" or (
                layout == "group"
                and not any(
                    any(type(v) in (float, int) for v in cells)
                    for key, cells in values.items()
                    if key.startswith("summary.suites/")
                )
            )
            if layout == "group":
                layout = "charts" if charts else "evals"
            history = system = charts
        keep = [
            not layout and (inline is None or r < inline or run.active)
            for r, run in enumerate(runs)
        ]
        # The metrics the page's runs logged: they are all a dashboard can plot. The project's
        # other runs (other pages, or filtered out) may log metrics none of these do, which
        # would otherwise make empty charts.
        keys = (
            sorted(set().union(*await store.run_keys(runs, "history", metric_keys)))
            if history
            else []
        )
        system_keys = (
            sorted(set().union(*await store.run_keys(runs, "system", metric_keys)))
            if system
            else []
        )
        send_system = system and system_curves and not layout
        # Series slots per run: logged metrics, then system metrics when their curves are sent.
        n_runs, n_keys = len(runs), len(keys) + (len(system_keys) if send_system else 0)

        # ---- table cells: numeric columns as one f64 block, the rest as JSON
        numeric: list[int] = []
        num_blocks: list[np.ndarray] = []
        text: dict[int, list[Any]] = {}
        kinds: list[str] = []
        for i, name in enumerate(columns):
            column = found.get(name)
            if name in values and column is not None and column.objs == 0:
                numeric.append(i)
                num_blocks.append(
                    np.array([np.nan if v is None else v for v in values[name]], dtype=np.float64)
                )
            elif name in values:
                text[i] = values[name]
            # Display type: state, time, duration, user, num, str, bool or json.
            if name == "state":
                kinds.append("state")
            elif name == "owner":
                kinds.append("user")
            elif name in cls.TIME_COLUMNS:
                kinds.append("time")
            elif name in cls.DURATION_COLUMNS:
                kinds.append("duration")
            elif column is None or column.objs == 0:
                kinds.append("num")
            else:
                kinds.append({"string": "str", "bool": "bool"}.get(column.kind, "json"))
        num = np.concatenate(num_blocks) if num_blocks else np.empty(0)

        steps = (
            sorted(
                set(extra_axes).union(*(step_metrics(run.metric_defs) for run in runs))
                - set(History.TIME_KEYS)
            )
            if history
            else []
        )
        # A range read draws over the page's curves, on the page's own mappings (D264).
        axes = [*History.TIME_KEYS, *steps] if history and mappings and x_range is None else []
        system_axes = ["_timestamp"] if send_system and mappings and x_range is None else []
        n_axes = len(axes) + len(system_axes)
        logged_wanted = [*keys, "_step", *axes]
        system_wanted = [*system_keys, "_runtime", *system_axes]

        # Which series each run has, from the chunks' row counts alone (D244): the budget and
        # metric_runs count every run on the page, and their data is only read for the runs
        # whose curves are sent and aren't cached.
        nobody: list[frozenset[str]] = [frozenset()] * n_runs
        has = await cls._presence(store, runs, "history") if history else nobody
        sys_has = (
            await cls._presence(store, runs, "system")
            if send_system or (layout and system)
            else nobody
        )

        # Per run: (stream, key, x_key) of every curve slot, then of every mapping slot.
        curve_slots = [
            *(("history", key, "_step") for key in keys),
            *(("system", key, "_runtime") for key in (system_keys if send_system else ())),
        ]
        mapping_slots = [
            *(("history", key, "_step") for key in axes),
            *(("system", key, "_runtime") for key in system_axes),
        ]

        def present(r: int, stream: str, key: str, x_key: str) -> bool:
            found = has[r] if stream == "history" else sys_has[r]
            return key in found and x_key in found

        # Logged and system metrics have budgets of their own: system curves are noisy
        # monitoring, kept to SYSTEM_POINTS, and read apart from the others (D241, D242).
        slots = (*curve_slots, *mapping_slots)
        logged = sum(
            1 for r in range(n_runs) for st, k, _ in slots if st == "history" and k in has[r]
        )
        sys_present = sum(
            1 for r in range(n_runs) for st, k, _ in slots if st == "system" and k in sys_has[r]
        )
        if points is None:
            points = cls._step_down(cls.POINT_BUDGET // max(1, logged), max_points)
        system_points = system_cap or cls._step_down(
            cls.POINT_BUDGET // max(1, sys_present), min(max_points, cls.SYSTEM_POINTS)
        )
        if layout and system:
            budget_keys = {*system_keys, "_timestamp"}
            count = sum(len(p & budget_keys) for p in sys_has)
            system_points = cls._step_down(
                cls.POINT_BUDGET // max(1, count), min(max_points, cls.SYSTEM_POINTS)
            )
        # Per logged metric, the page's runs with points of it, counted for every run: the
        # page hides a metric none has and orders panels by them, curves sent or not.
        metric_runs = [
            sum(1 for r in range(n_runs) if present(r, "history", key, "_step")) for key in keys
        ]

        if layout:
            # A catalogue has names, presence counts and sampling caps, with no curve slots on wire.
            n_keys = n_axes = 0
            system_axes = ["_timestamp"] if system else []

        def curve_cap(stream: str) -> int:
            return system_points if stream == "system" else points

        def mapping_cap(stream: str, key: str) -> int:
            own = curve_cap(stream)
            return own if key in History.TIME_KEYS else max(own, cls.AXIS_POINTS)

        # The sent runs' sampled curves and mappings. Finished runs': from this replica's
        # memory (D245), else from the samples kept in PostgreSQL (D246), else read, sampled
        # and kept in both. Active runs' are read every time.
        cache = store.sampled
        loaded: dict[tuple, Any] = {}  # samples read from PostgreSQL by this build
        pieces: list[list[Any]] = [[] for _ in runs]
        knots: list[list[Any]] = [[] for _ in runs]

        # A range's samples are kept in memory only, under names of their own (D265).
        ranged = () if x_range is None else ("r", *x_range)

        def slot_keys(r: int) -> tuple[list[tuple | None], list[tuple | None]]:
            run = runs[r]
            curves = [
                ("c", run.pk, stream, run.lines(stream), key, curve_cap(stream), *ranged)
                if present(r, stream, key, x_key)
                else None
                for stream, key, x_key in curve_slots
            ]
            maps = [
                ("m", run.pk, stream, run.lines(stream), key, mapping_cap(stream, key))
                if present(r, stream, key, x_key)
                else None
                for stream, key, x_key in mapping_slots
            ]
            return curves, maps

        def lookup(name: tuple | None) -> Any:
            if name is None:
                return None
            value = loaded.get(name, cache.MISSING)
            return cache.get(name) if value is cache.MISSING else value

        def complete(r: int) -> bool:
            curves, maps = slot_keys(r)
            pieces[r] = [lookup(name) for name in curves]
            knots[r] = [lookup(name) for name in maps]
            return not any(v is cache.MISSING for v in (*pieces[r], *knots[r]))

        sent = [r for r in range(n_runs) if keep[r]]
        unread = [r for r in sent if runs[r].active]
        missing = [r for r in sent if not runs[r].active and not complete(r)]
        if missing and x_range is not None:
            unread += missing
        elif missing:
            caps = {curve_cap(stream) for stream, _, _ in curve_slots}
            caps |= {mapping_cap(stream, key) for stream, key, _ in mapping_slots}
            streams = sorted({stream for stream, _, _ in (*curve_slots, *mapping_slots)})
            by_pk = {runs[r].pk: runs[r] for r in missing}
            kept_rows = await store.samples(
                list(by_pk.values()),
                streams,
                caps,
                keys=sorted({key for _, key, _ in slots}) if metric_keys is not None else None,
            )
            for i, (run_pk, stream, kind, key, cap, lines, data) in enumerate(kept_rows):
                if i % 256 == 255:
                    await asyncio.sleep(0)  # a page holds thousands of series: let others in
                if lines != by_pk[run_pk].lines(stream):
                    continue  # sampled before the run logged more
                name = (kind, run_pk, stream, lines, key, cap)
                value = Piece.decode(data) if kind == "c" else Piece.decode_knots(data)
                loaded[name] = value
                cache.put(name, value, 64 + len(data))
            unread += [r for r in missing if not complete(r)]

        if unread:
            read_runs = [runs[r] for r in unread]
            nothing: list[History | None] = [None] * len(read_runs)
            if store.point_storage and not store.rollup_storage and x_range is None:
                # Curves are sampled in SQL. Only the mapping axes need full arrays for knots.
                logged_wanted = ["_step", *axes] if axes else []
                system_wanted = list(History.TIME_KEYS) if system_axes else []
            hists = (
                await store.histories(read_runs, logged_wanted, x_range=x_range)
                if history
                else nothing
            )
            if send_system:
                syss: list[History | None] = list(
                    await store.histories(
                        read_runs, system_wanted, "system", x_range=x_range, axis="_runtime"
                    )
                )
            else:
                syss = nothing
            keep_rows: list[tuple[int, str, str, str, int, int, bytes]] = []
            for r, hist, sys in zip(unread, hists, syss, strict=True):
                # Let other requests (and /healthz) run between runs: sampling one run's
                # curves is short, a page's can take a second when several viewers miss at once.
                await asyncio.sleep(0)
                run = runs[r]
                streams = {"history": hist, "system": sys}
                curves, maps = slot_keys(r)
                pieces[r], knots[r] = [None] * len(curve_slots), [None] * len(mapping_slots)
                kept = not run.active
                for m, (stream, key, x_key) in enumerate(curve_slots):
                    h = streams[stream]
                    name = curves[m]
                    if x_range is not None:
                        xy = h.curve(key, x_key) if h and key in h.series else None
                        within = cls._within(xy, x_range)
                        piece = cls._piece(within, curve_cap(stream), stream == "system")
                    elif store.rollup_storage:
                        piece = await asyncio.to_thread(
                            cls._rollup_piece, h, key, x_key, curve_cap(stream), stream == "system"
                        )
                    elif store.point_storage and name is not None:
                        piece = await cls._point_piece(store, run, stream, key, x_key, name[5])
                    else:
                        xy = h.curve(key, x_key) if h and key in h.series else None
                        piece = cls._piece(xy, curve_cap(stream), stream == "system")
                    pieces[r][m] = piece
                    if kept and name is not None and lookup(name) is cache.MISSING:
                        data = Piece.encode(piece)
                        cache.put(name, piece, 64 + len(data))
                        if x_range is None:
                            keep_rows.append((run.pk, stream, "c", key, name[5], name[3], data))
                for a, (stream, key, x_key) in enumerate(mapping_slots):
                    h = streams[stream]
                    name = maps[a]
                    cap = mapping_cap(stream, key)
                    if store.point_storage:
                        knot = await asyncio.to_thread(cls._mapping, h, key, x_key, cap)
                    else:
                        knot = cls._mapping(h, key, x_key, cap)
                    knots[r][a] = knot
                    if kept and name is not None and lookup(name) is cache.MISSING:
                        data = Piece.encode_knots(knot)
                        cache.put(name, knot, 64 + len(data))
                        keep_rows.append((run.pk, stream, "m", key, cap, name[3], data))
            store.keep_samples_later(keep_rows)

        # ---- curves: per run, every history metric against _step, then (if requested) every
        # system metric against _runtime
        meta = np.zeros((n_runs * n_keys, 6), dtype="<f8")
        meta[:, 5] = -1
        xs: list[np.ndarray] = []
        ys: list[np.ndarray] = []
        sys_xs: list[np.ndarray] = []
        step_xs: list[np.ndarray] = []
        x_len = y_len = sys_x_len = step_x_len = 0
        # Envelopes of sampled curves (D248): per slot, where its lo and hi start (-1: none).
        env_meta = np.full(n_runs * n_keys, -1, dtype="<f8")
        los: list[np.ndarray] = []
        his: list[np.ndarray] = []
        env_len = 0
        for r in range(n_runs):
            if not keep[r]:
                continue
            for m, piece in enumerate(pieces[r]):
                if piece is None:
                    continue
                slot = meta[r * n_keys + m]
                slot[0], slot[1], slot[2] = y_len, len(piece.y), piece.n_raw
                slot[3], slot[4] = piece.base, piece.dx
                if piece.kind == "sys":
                    slot[5] = sys_x_len
                    sys_xs.append(piece.x)
                    sys_x_len += len(piece.x)
                elif piece.kind == "step":
                    slot[5] = step_x_len
                    step_xs.append(piece.x)
                    step_x_len += len(piece.x)
                elif piece.kind == "f64":
                    slot[5] = x_len
                    xs.append(piece.x)
                    x_len += len(piece.x)
                ys.append(piece.y)
                y_len += len(piece.y)
                if piece.lo is not None and piece.hi is not None:
                    env_meta[r * n_keys + m] = env_len
                    los.append(piece.lo)
                    his.append(piece.hi)
                    env_len += len(piece.lo)

        # ---- x-axis mappings: per run, wandb's times and every step metric its metric
        # definitions name, against _step (system metrics: wall time against _runtime). They
        # keep float64 values (wall times) and their own x values, as knots.
        axis_meta = np.zeros((n_runs * n_axes, 2), dtype="<f8")
        axis_values: list[np.ndarray] = []
        axes_len = 0
        for r in range(n_runs):
            if not keep[r]:
                continue
            for a, knot in enumerate(knots[r]):
                if knot is None:
                    continue
                x, y = knot
                axis_meta[r * n_axes + a] = axes_len, len(x)
                axis_values += [x, y]
                axes_len += 2 * len(x)

        header = orjson.dumps(
            {
                "entity": project.entity,
                "project": project.name,
                "now": time.time(),
                "total": total,
                "runs_total": runs_total,
                "active": active,
                "offset": offset,
                "runs": [
                    {
                        "id": run.name,
                        "name": run.display_name or run.name,
                        "state": run.state,
                        "ordinal": ordinal,
                        **(
                            {"instance": f"{run.pk}:{run.created_at}"}
                            if layout == "charts" or not table
                            else {}
                        ),
                        "lines": run.history_line_count,
                        "system_lines": run.events_line_count,
                        "metric_defs": run.metric_defs if not layout or history or system else [],
                    }
                    for run, ordinal in zip(runs, ordinals, strict=True)
                ],
                "columns": [
                    {"key": n, "kind": k, **({"heldout": True} if n in held_columns else {})}
                    for n, k in zip(columns, kinds, strict=True)
                ],
                **({"layout": layout} if layout else {}),
                "metrics": keys,
                "metric_runs": metric_runs,
                "system_metrics": system_keys,
                **(
                    {"pending": [run.name for run, k in zip(runs, keep, strict=True) if not k]}
                    if not layout and not all(keep)
                    else {}
                ),
                "numeric": numeric,
                "text": {str(i): values for i, values in text.items()},
                "points": points,
                "system_points": system_points,
                "system_curves": send_system,
                "x_len": x_len,
                "y_len": y_len,
                "sys_x_len": sys_x_len,
                "step_x_len": step_x_len,
                "axes": axes,
                "system_axes": system_axes,
                "axes_len": axes_len,
                "env_len": env_len,
            },
            option=orjson.OPT_SERIALIZE_NUMPY,
        )
        pad = (-(8 + len(header))) % 8
        return b"".join(
            [
                cls.MAGIC,
                np.uint32(len(header)).tobytes(),
                header,
                b"\0" * pad,
                num.astype("<f8").tobytes(),
                meta.tobytes(),
                *(x.astype("<f8").tobytes() for x in xs),
                *(x.tobytes() for x in step_xs),
                *(y.tobytes() for y in ys),
                *(x.tobytes() for x in sys_xs),
                # back to 8-byte alignment
                b"\0" * ((step_x_len + y_len + sys_x_len) % 2 * 4),
                axis_meta.tobytes(),
                *(v.astype("<f8").tobytes() for v in axis_values),
                # Last, so decoders from before D248 read the rest as before.
                env_meta.tobytes(),
                *(v.tobytes() for v in los),
                *(v.tobytes() for v in his),
            ]
        )

    @staticmethod
    async def _presence(store: Store, runs: Sequence[Run], stream: str) -> list[frozenset[str]]:
        """The series each run has points of in ``stream``. A finished run's never change:
        they're kept with its samples (D246), as kind "p", so its chunks are read for them
        once."""
        cache = store.sampled
        # Finished runs' cache keys, by position on the page.
        names = {
            r: ("p", run.pk, stream, run.lines(stream), "", 0)
            for r, run in enumerate(runs)
            if not run.active
        }
        found: list[Any] = [
            cache.get(names[r]) if r in names else cache.MISSING for r in range(len(runs))
        ]
        missing = {runs[r].pk: r for r in names if found[r] is cache.MISSING}
        if missing:
            for run_pk, _, _, _, _, lines, data in await store.samples(
                [runs[r] for r in missing.values()], [stream], [0], kinds=["p"]
            ):
                r = missing[run_pk]
                if lines == runs[r].lines(stream):
                    found[r] = frozenset(orjson.loads(data))
                    cache.put(names[r], found[r], 64 + len(data))
        unread = [r for r, v in enumerate(found) if v is cache.MISSING]
        if unread:
            keep_rows = []
            read = await store.series_present([runs[r] for r in unread], None, stream)
            for r, keys in zip(unread, read, strict=True):
                found[r] = frozenset(keys)
                if r in names:
                    data = orjson.dumps(sorted(keys))
                    cache.put(names[r], found[r], 64 + len(data))
                    keep_rows.append((runs[r].pk, stream, "p", "", 0, runs[r].lines(stream), data))
            store.keep_samples_later(keep_rows)
        return found

    # The caps a budget rounds down to, about 19% apart (2^(1/4)): a page whose run count
    # moves a little keeps its caps, and so its samples (D246).
    LADDER = tuple(sorted({round(32 * 2 ** (i / 4)) for i in range(36)}))  # from MIN_POINTS

    @classmethod
    def _step_down(cls, budget: int, top: int) -> int:
        """Points per series for a share of the budget: ``top`` if it allows that many, else
        the largest step of ``LADDER`` it allows (at least ``MIN_POINTS``)."""
        if budget >= top:
            return top
        return max([cls.MIN_POINTS, *(n for n in cls.LADDER if n <= budget)])

    @classmethod
    def _mapping(
        cls, hist: History | None, key: str, axis: str, cap: int
    ) -> tuple[np.ndarray, np.ndarray] | None:
        if isinstance(hist, metric_rollups.RollupHistory):
            x, y = hist.series.get(axis), hist.series.get(key)
            if (
                isinstance(x, metric_rollups.BlockSeries)
                and isinstance(y, metric_rollups.BlockSeries)
                and x.n == y.n
                and x.uniform_grid(axis)
                and y.uniform_grid(key)
            ):
                ends = np.array([0, x.n - 1])
                return x.values_at(ends), y.values_at(ends)
        xy = hist.curve(key, axis) if hist and key in hist.series else None
        return cls._knots(xy[0].astype(np.float64), xy[1], cap) if xy else None

    @classmethod
    async def _point_piece(
        cls, store: Store, run: Run, stream: str, key: str, axis: str, cap: int
    ) -> Piece | None:
        try:
            sample = await metric_points.sample(
                store.db, run.pk, stream, key, axis, cap, run.lines(stream)
            )
        except asyncpg.NumericValueOutOfRangeError:
            # PostgreSQL raises when a float subtraction overflows. NumPy's wire semantics
            # allow infinities, so handle these exceptional axes with the reference sampler.
            (hist,) = await store.histories([run], [key, axis], stream)
            return await asyncio.to_thread(
                lambda: cls._piece(hist.curve(key, axis), cap, stream == "system")
            )
        if sample is None:  # both keys exist, but no line has a usable x
            return cls._piece((np.empty(0), np.empty(0)), cap, stream == "system")
        return cls._pack_piece(*sample, is_system=stream == "system")

    @classmethod
    def _rollup_piece(
        cls, hist: History | None, key: str, axis: str, cap: int, system: bool
    ) -> Piece | None:
        if hist is None or key not in hist.series:
            return None
        series = hist.series[key]
        if isinstance(hist, metric_rollups.RollupHistory) and isinstance(
            series, metric_rollups.BlockSeries
        ):
            grid = hist.axis_for(series, axis)
            if grid:
                a, d = grid
                idx = cls._indices(series.n, cap)
                x = a + d * series.rows_at(idx).astype(np.float64)
                dx = d if series.dense_rows and series.n > 1 else 0.0
                if not series.dense_rows and series.n > 1:
                    jumps = np.diff(series.rows)
                    if np.all(jumps == jumps[0]):
                        dx = float(jumps[0]) * d
                with np.errstate(over="ignore"):
                    ys = series.values_at(idx).astype("<f4")
                lo, hi = (
                    series.envelope(bucket_starts(idx)) if len(idx) < series.n else (None, None)
                )
                return cls._pack_piece(series.n, dx, x, ys, lo, hi, system)
        xy = hist.curve(key, axis)
        blocks = (
            series
            if isinstance(series, metric_rollups.BlockSeries)
            and xy is not None
            and len(xy[0]) == series.n
            else None
        )
        return cls._piece(xy, cap, system, blocks)

    @classmethod
    def _piece(
        cls,
        xy: tuple[np.ndarray, np.ndarray] | None,
        cap: int,
        is_system: bool,
        blocks: metric_rollups.BlockSeries | None = None,
    ) -> Piece | None:
        """A curve sampled to at most ``cap`` points, its x values in the smallest exact form."""
        if xy is None:
            return None
        x, y = xy
        n_raw = len(x)
        idx = cls._indices(n_raw, cap)
        # Float32 overflow becomes signed infinity, which the chart skips.
        with np.errstate(over="ignore"):
            ys = y[idx].astype("<f4")
            lo, hi = sampled_envelope(y, idx, blocks) if len(idx) < n_raw else (None, None)
        x = x.astype(np.float64)
        dx = x[1] - x[0] if n_raw > 1 else 0.0
        even_dx = dx if n_raw > 1 and dx > 0 and np.all(np.diff(x) == dx) else 0.0
        return cls._pack_piece(n_raw, even_dx, x[idx], ys, lo, hi, is_system)

    @staticmethod
    def _within(
        xy: tuple[np.ndarray, np.ndarray] | None, x_range: tuple[float, float]
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """The points of ``xy`` a chart zoomed into ``x_range`` draws (``in_range``, D264)."""
        if xy is None:
            return None
        x, y = xy
        part = in_range(x, x_range)
        return None if part is None else (x[part], y[part])

    @staticmethod
    def _indices(n_raw: int, cap: int) -> np.ndarray:
        n = min(n_raw, cap)
        if n >= n_raw:
            return np.arange(n_raw, dtype=np.int64)
        if n <= 1:
            return np.zeros(n, dtype=np.int64)
        return (np.arange(n, dtype=np.int64) * (n_raw - 1) + (n - 1) // 2) // (n - 1)

    @staticmethod
    def _pack_piece(
        n_raw: int,
        dx: float,
        sampled: np.ndarray,
        ys: np.ndarray,
        lo: np.ndarray | None,
        hi: np.ndarray | None,
        is_system: bool,
    ) -> Piece:
        if lo is not None and hi is not None:  # f32 on the wire, like y (D248)
            with np.errstate(over="ignore"):
                lo, hi = lo.astype("<f4", copy=False), hi.astype("<f4", copy=False)
        if dx > 0:
            return Piece(n_raw, "even", float(sampled[0]), float(dx), None, ys, lo, hi)
        base = float(sampled[0]) if len(sampled) else 0.0
        if is_system:
            # Seconds of runtime, as f32 offsets from the first: half the bytes, and still
            # sub-second over weeks (D242).
            return Piece(n_raw, "sys", base, 0.0, (sampled - base).astype("<f4"), ys, lo, hi)
        span = sampled - base
        if np.all(span == np.floor(span)) and (not len(span) or span[-1] < 2**32):
            # Whole steps, as u32 offsets from the first: half the bytes of f64, and exact
            # (D243). `dx` = 1 says so; 0 (f64 x values) otherwise.
            return Piece(n_raw, "step", base, 1.0, span.astype("<u4"), ys, lo, hi)
        return Piece(n_raw, "f64", 0.0, 0.0, sampled.astype("<f8"), ys, lo, hi)

    @staticmethod
    def _knots(x: np.ndarray, y: np.ndarray, cap: int) -> tuple[np.ndarray, np.ndarray]:
        """The points of a mapping curve that interpolating between them needs, at most ``cap``.

        Points in line with both neighbors are dropped: interpolating over them is exact, so
        a step metric logged at a fixed stride (``train/global_step`` = 16·``_step``) shrinks
        to its ends and the steps where its stride changes. If more than ``cap`` remain, they
        are sampled like curves are.
        """
        n = len(x)
        if n > 2:
            dx, dy = np.diff(x), np.diff(y)
            bend = dy[:-1] * dx[1:] != dy[1:] * dx[:-1]
            keep = np.concatenate(([True], bend, [True]))
            x, y = x[keep], y[keep]
            n = len(x)
        if n > cap > 1:
            idx = (np.arange(cap, dtype=np.int64) * (n - 1) + (cap - 1) // 2) // (cap - 1)
            x, y = x[idx], y[idx]
        return x, y


@public.get("/projects/{entity}/{project}/workspace")
async def get_workspace(
    project: ReadableProjectDep,
    store: StoreDep,
    sort: Annotated[str | None, Query(description="e.g. -created_at or summary.loss")] = None,
    filter: Annotated[str | None, Query(description="Mongo-style filter as JSON")] = None,
    running: Annotated[bool, Query(description="only runs that are currently running")] = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=0, le=500)] = 100,
    max_points: Annotated[int, Query(ge=Snapshot.MIN_POINTS, le=10_000)] = 500,
    system: Annotated[bool, Query(description="also include system metric curves")] = False,
    inline: Annotated[
        int | None, Query(ge=0, description="curves only for this many runs and running ones")
    ] = None,
    layout: WorkspaceLayout | None = None,
    system_curves: Annotated[
        bool, Query(description="with system, also send their curves (else names only)")
    ] = True,
) -> Response:
    """A page of runs with every table column and every metric's curve, as one binary blob.

    ``filter`` and ``running`` select runs as in ``GET /runs``; ``total`` counts the matches.
    With ``inline``, the other runs' curves are left out and listed as ``pending`` (D238)."""
    selection = RunSelection(sort=sort or "-created_at", filter=filter, running=running)
    body = await Snapshot.build(
        store,
        project,
        selection,
        offset,
        limit,
        max_points,
        system,
        inline,
        system_curves=system_curves,
        layout=layout,
    )
    return Response(body, media_type="application/octet-stream")


@public.get("/projects/{entity}/{project}/runs/{run}/curves")
async def get_run_curves(
    run: ReadableRunDep,
    store: StoreDep,
    stream: Literal["history", "system"] = "history",
    keys: Annotated[list[str] | None, Query(description="metric keys to include")] = None,
    max_points: Annotated[int, Query(ge=Snapshot.MIN_POINTS, le=10_000)] = 2000,
    mappings: bool = True,
    finished_only: bool = False,
    axis: Annotated[
        list[str] | None, Query(description="additional step metrics for comparison")
    ] = None,
    x_min: float | None = None,
    x_max: float | None = None,
) -> Response:
    """Return one run's chart curves in the FLK2 workspace format, without table columns."""
    bounds = zoom_range(x_min, x_max)
    if finished_only and run.active:
        return Response(status_code=204)
    body = await Snapshot.build(
        store,
        run.project,
        run,
        0,
        1,
        max_points,
        points=max_points,
        system_cap=max_points,
        table=False,
        history=stream == "history",
        system=stream == "system",
        metric_keys=keys,
        mappings=mappings,
        extra_axes=axis or (),
        x_range=bounds,
    )
    return Response(body, media_type="application/octet-stream")


@public.get("/projects/{entity}/{project}/workspace/curves")
async def get_workspace_curves(
    project: ReadableProjectDep,
    store: StoreDep,
    runs: Annotated[str, Query(description="comma separated run IDs")],
    points: Annotated[
        int | None,
        Query(ge=Snapshot.MIN_POINTS, le=10_000, description="logged metrics' cap per series"),
    ] = None,
    system: Annotated[bool, Query(description="also include system metric curves")] = False,
    keys: Annotated[list[str] | None, Query(description="metric keys to include")] = None,
    system_points: Annotated[
        int | None, Query(ge=Snapshot.MIN_POINTS, le=Snapshot.SYSTEM_POINTS)
    ] = None,
    history: Annotated[bool, Query(description="include logged metrics' curves")] = True,
    x_min: Annotated[
        float | None, Query(description="only the part of each curve from this x on")
    ] = None,
    x_max: Annotated[float | None, Query(description="only the part up to this x")] = None,
) -> Response:
    """The curves and x-axis mappings of some runs, as a snapshot without table columns: the
    ``pending`` runs of a snapshot read with ``inline``, sampled at its ``points`` (D239), or
    with ``history=false&system=true`` the system curves a snapshot left out (D241).

    ``x_min`` and ``x_max`` read the part of the curves a zoomed chart shows, on their own x
    (``_step``, or ``_runtime`` for system metrics), at the same caps and without mappings
    (D264)."""
    ids = list(dict.fromkeys(i for i in (s.strip() for s in runs.split(",")) if i))[:500]
    x_range = zoom_range(x_min, x_max)
    selection = RunSelection(filter={"name": {"$in": ids}})
    body = await Snapshot.build(
        store,
        project,
        selection,
        0,
        len(ids),
        points or 500,
        system,
        points=points,
        table=False,
        history=history,
        metric_keys=keys,
        system_cap=system_points,
        x_range=x_range,
    )
    return Response(body, media_type="application/octet-stream")


@public.get("/projects/{entity}/{project}/stream")
async def stream(
    project: ReadableProjectDep,
    request: Request,
    store: StoreDep,
    viewer: ViewerDep,
    runs: Annotated[str, Query(description="runs to watch: id:lines[:system_lines],...")] = "",
    system: Annotated[bool, Query(description="also stream system metric samples")] = False,
    history: Annotated[bool, Query(description="stream training metric samples")] = True,
    ping_seconds: Annotated[
        float, Query(ge=1, le=300, description="keep-alive interval for idle streams")
    ] = 15.0,
) -> StreamingResponse:
    """Server-Sent Events for the given runs.

    Events: ``hello`` (current state of every watched run), ``history`` (new points:
    ``series[key] = {rows, x, y}``), ``system`` (new system metric samples, x is ``_runtime``;
    only with ``system=true``), ``run`` (state, line count and changed ``summary.*`` columns) and
    ``created`` (a new run in the project). Comment lines keep idle connections open, every
    ``ping_seconds``.

    ``project`` events say the project was renamed (``renamed_to``) or its ``visibility``
    changed; outsiders' streams end once it's private (D110).
    """
    # "id:lines:system_lines,id,..." -> {id: (lines, system_lines)}; a missing count means the
    # stream is watched without replay.
    cursors: dict[str, tuple[int | None, int | None]] = {}
    for part in runs.split(","):
        name, *counts = part.strip().split(":")
        counts = [int(c) if c.isdigit() else None for c in counts[:2]] + [None, None]
        if name:
            cursors[name] = (counts[0], counts[1])
    # Subscribe before computing the replay: anything published from now on is queued, so the
    # replay and the stream overlap rather than leave a gap. Clients drop points they already
    # have by line number.
    outsider = store.accounts.access(viewer, project) == "public"
    sub = store.live.subscribe(project.pk, cursors, system, outsider, history)
    # A membership or visibility change before subscribing reached no subscriber. Recheck
    # both now; later changes close this subscription through the live event bus.
    current_viewer = await store.accounts.user(viewer.pk) if viewer is not None else None
    now = await store.project(project.entity, project.name)
    access = store.accounts.access(current_viewer, now) if now is not None else None
    if access is None:
        store.live.unsubscribe(project.pk, sub)
        raise APIError(404, f"project {project.entity}/{project.name} not found")
    sub.outsider = access == "public"

    async def events() -> AsyncIterator[bytes]:
        try:
            found = await store.project_runs(project, cursors)
            watched = [found[n] for n in cursors if n in found]
            total, active = await store.run_counts(project)
            if sub.closed:
                return
            yield Hub.event(
                "hello",
                {
                    "active": active,
                    "total": total,
                    "runs": {
                        run.name: {
                            "state": run.state,
                            "lines": run.history_line_count,
                            **({"system_lines": run.events_line_count} if system else {}),
                        }
                        for run in watched
                    },
                },
            )
            for run in watched:
                replays = [("history", "_step", cursors[run.name][0])] if history else []
                if system:
                    replays.append(("system", "_runtime", cursors[run.name][1]))
                for series_stream, x_key, since in replays:
                    if since is None or since >= run.lines(series_stream):
                        continue
                    if store.point_storage:
                        (hist,) = await metric_points.histories(
                            store.db, [run], None, series_stream, since
                        )
                    else:
                        (hist,) = await store.histories([run], None, series_stream)
                    if sub.closed:
                        return
                    points = hist.delta(since, x_key)
                    if points:
                        yield Hub.points_event(
                            series_stream, run.name, run.lines(series_stream), points
                        )
            while True:
                try:
                    event = await asyncio.wait_for(sub.queue.get(), ping_seconds)
                except TimeoutError:
                    if await request.is_disconnected():
                        return
                    yield b": ping\n\n"
                    continue
                if event is None:
                    return
                yield event
        finally:
            store.live.unsubscribe(project.pk, sub)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )
