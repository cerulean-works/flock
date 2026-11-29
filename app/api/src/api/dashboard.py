import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

import numpy as np
import orjson
from fastapi import APIRouter, Query, Request
from fastapi.responses import Response, StreamingResponse

from app.api.src.api.deps import APIError, ReadableProjectDep, StoreDep, ViewerDep
from app.api.src.api.runs import RunSelection
from app.api.src.core import query
from app.api.src.core.history import History
from app.api.src.core.live import Hub
from app.api.src.core.metric_defs import step_metrics
from app.api.src.core.store import Project, Store

# The dashboard's reads answer outsiders too, on public projects (D112).
public = APIRouter(prefix="/api/v1", tags=["dashboard"])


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
        selection: RunSelection,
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
    ) -> bytes:
        """``inline`` set: curves only for the first ``inline`` runs and the active ones, the
        others listed as ``pending`` (D238). ``points`` fixes the logged metrics' per-series
        cap, so curves read later match a snapshot's (D239). ``table`` off: no columns.
        ``history`` off: no logged metrics. ``system_curves`` off: system metrics are named
        but their curves left out, for the page to read later (D241)."""
        runs, total = await selection.select(store, project, offset, limit)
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
        if columns:
            values = await query.cells(store.db.pool, project.pk, [run.pk for run in runs], columns)
        else:
            values = {}
        keep = [inline is None or r < inline or run.active for r, run in enumerate(runs)]
        # The metrics the page's runs logged: they are all a dashboard can plot. The project's
        # other runs (other pages, or filtered out) may log metrics none of these do, which
        # would otherwise make empty charts.
        keys = sorted(set().union(*await store.run_keys(runs))) if history else []
        system_keys = sorted(set().union(*await store.run_keys(runs, "system"))) if system else []
        ordinals = await store.ordinals(project, runs)
        runs_total, active = await store.run_counts(project)
        send_system = system and system_curves
        # Series slots per run: logged metrics, then system metrics when their curves are sent.
        n_runs, n_keys = len(runs), len(keys) + (len(system_keys) if send_system else 0)

        # ---- table cells: numeric columns as one f64 block, the rest as JSON
        numeric: list[int] = []
        num_blocks: list[np.ndarray] = []
        text: dict[int, list[Any]] = {}
        kinds: list[str] = []
        for i, name in enumerate(columns):
            column = found.get(name)
            if column is not None and column.objs == 0:
                numeric.append(i)
                num_blocks.append(
                    np.array([np.nan if v is None else v for v in values[name]], dtype=np.float64)
                )
            else:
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

        # ---- curves: per run, every history metric against _step, then (if requested) every
        # system metric against _runtime
        # ---- x-axis mappings: per run, wandb's times and every step metric its metric
        # definitions name, against _step (system metrics: wall time against _runtime)
        steps = sorted(set().union(*(step_metrics(run.metric_defs) for run in runs)))
        axes = [*History.TIME_KEYS, *steps] if history else []
        system_axes = ["_timestamp"] if send_system else []
        nothing: list[History | None] = [None] * n_runs
        histories = await store.histories(runs, [*keys, "_step", *axes]) if history else nothing
        if send_system:
            systems = await store.histories(runs, [*system_keys, *History.TIME_KEYS], "system")
        else:
            systems = nothing
        curves = [
            [
                *((hist, key, "_step") for key in keys),
                *((sys, key, "_runtime") for key in (system_keys if send_system else ())),
            ]
            for hist, sys in zip(histories, systems, strict=True)
        ]
        mappings = [
            [
                *((hist, key, "_step") for key in axes),
                *((sys, key, "_runtime") for key in system_axes),
            ]
            for hist, sys in zip(histories, systems, strict=True)
        ]

        def present(pairs: Any) -> int:
            return sum(1 for h, k, _ in pairs if h and h.series.get(k) is not None)

        # Logged and system metrics have budgets of their own: system curves are noisy
        # monitoring, kept to SYSTEM_POINTS, and read apart from the others (D241, D242).
        n_logged, n_axes_logged = len(keys), len(axes)
        logged = sum(
            present(c[:n_logged]) + present(m[:n_axes_logged])
            for c, m in zip(curves, mappings, strict=True)
        )
        sys_present = sum(
            present(c[n_logged:]) + present(m[n_axes_logged:])
            for c, m in zip(curves, mappings, strict=True)
        )
        if points is None:
            points = min(max_points, max(cls.MIN_POINTS, cls.POINT_BUDGET // max(1, logged)))
        system_points = min(
            max_points,
            cls.SYSTEM_POINTS,
            max(cls.MIN_POINTS, cls.POINT_BUDGET // max(1, sys_present)),
        )
        meta = np.zeros((n_runs * n_keys, 6), dtype="<f8")
        meta[:, 5] = -1
        xs: list[np.ndarray] = []
        ys: list[np.ndarray] = []
        sys_xs: list[np.ndarray] = []
        step_xs: list[np.ndarray] = []
        x_len = y_len = sys_x_len = step_x_len = 0
        # Per logged metric, the page's runs with points of it, counted for every run: the
        # page hides a metric none has and orders panels by them, curves sent or not.
        metric_runs = [0] * len(keys)
        for r, run_curves in enumerate(curves):
            for m, (hist, key, x_key) in enumerate(run_curves):
                xy = hist.curve(key, x_key) if hist and key in hist.series else None
                if xy is None:
                    continue
                x, y = xy
                n_raw = len(x)
                is_system = m >= n_logged
                if not is_system and n_raw:
                    metric_runs[m] += 1
                if not keep[r]:
                    continue
                n = min(n_raw, system_points if is_system else points)
                # Sample raw indices k_i = (i·(N-1) + (n-1)//2) // (n-1): integer-only, so
                # clients recompute the same x values for evenly spaced steps.
                if n >= n_raw:
                    idx = np.arange(n_raw, dtype=np.int64)
                elif n <= 1:
                    idx = np.zeros(n, dtype=np.int64)
                else:
                    idx = (np.arange(n, dtype=np.int64) * (n_raw - 1) + (n - 1) // 2) // (n - 1)
                slot = meta[r * n_keys + m]
                slot[0], slot[1], slot[2] = y_len, len(idx), n_raw
                x = x.astype(np.float64)
                dx = x[1] - x[0] if n_raw > 1 else 0.0
                if n_raw > 1 and dx > 0 and np.all(np.diff(x) == dx):
                    slot[3], slot[4] = x[0], dx
                elif is_system:
                    # Seconds of runtime, as f32 offsets from the first: half the bytes, and
                    # still sub-second over weeks (D242).
                    sampled = x[idx]
                    base = sampled[0] if len(sampled) else 0.0
                    slot[3], slot[5] = base, sys_x_len
                    sys_xs.append((sampled - base).astype("<f4"))
                    sys_x_len += len(idx)
                else:
                    sampled = x[idx]
                    base = sampled[0] if len(sampled) else 0.0
                    span = sampled - base
                    if np.all(span == np.floor(span)) and (not len(span) or span[-1] < 2**32):
                        # Whole steps, as u32 offsets from the first: half the bytes of f64,
                        # and exact (D243). `dx` = 1 says so; 0 (f64 x values) otherwise.
                        slot[3], slot[4], slot[5] = base, 1, step_x_len
                        step_xs.append(span.astype("<u4"))
                        step_x_len += len(idx)
                    else:
                        slot[5] = x_len
                        xs.append(sampled)
                        x_len += len(idx)
                # Float32 overflow becomes signed infinity, which the chart skips.
                with np.errstate(over="ignore"):
                    ys.append(y[idx].astype("<f4"))
                y_len += len(idx)

        # Mappings keep float64 values (wall times) and their own x values, as knots.
        n_axes = len(axes) + len(system_axes)
        axis_meta = np.zeros((n_runs * n_axes, 2), dtype="<f8")
        axis_values: list[np.ndarray] = []
        axes_len = 0
        for r, run_mappings in enumerate(mappings):
            if not keep[r]:
                continue
            for a, (hist, key, x_key) in enumerate(run_mappings):
                xy = hist.curve(key, x_key) if hist and key in hist.series else None
                if xy is None:
                    continue
                own = system_points if a >= n_axes_logged else points
                cap = own if key in History.TIME_KEYS else max(own, cls.AXIS_POINTS)
                x, y = cls._knots(xy[0].astype(np.float64), xy[1], cap)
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
                        "lines": run.history_line_count,
                        "system_lines": run.events_line_count,
                        "metric_defs": run.metric_defs,
                    }
                    for run, ordinal in zip(runs, ordinals, strict=True)
                ],
                "columns": [{"key": n, "kind": k} for n, k in zip(columns, kinds, strict=True)],
                "metrics": keys,
                "metric_runs": metric_runs,
                "system_metrics": system_keys,
                **(
                    {"pending": [run.name for run, k in zip(runs, keep, strict=True) if not k]}
                    if not all(keep)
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
            ]
        )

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
    history: Annotated[bool, Query(description="include logged metrics' curves")] = True,
) -> Response:
    """The curves and x-axis mappings of some runs, as a snapshot without table columns: the
    ``pending`` runs of a snapshot read with ``inline``, sampled at its ``points`` (D239), or
    with ``history=false&system=true`` the system curves a snapshot left out (D241)."""
    ids = list(dict.fromkeys(i for i in (s.strip() for s in runs.split(",")) if i))[:500]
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
    sub = store.live.subscribe(project.pk, cursors, system, outsider)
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
                replays = [("history", "_step", cursors[run.name][0])]
                if system:
                    replays.append(("system", "_runtime", cursors[run.name][1]))
                for series_stream, x_key, since in replays:
                    if since is None or since >= run.lines(series_stream):
                        continue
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
