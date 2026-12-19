"""100-user stress test on a prod clone, looking for pathological behaviour (event loop stalls,
busy loops, background work that never settles), not benchmark numbers. See README.md.

    UV_PROJECT_ENVIRONMENT=$ROOT/venv-main uv run --no-sync \
        python tests/app/prod_clone_bench/stress.py <targets|run|verdict> [options]

`run` drives ``--users`` virtual users browsing like people do (project list, runs table,
workspace, run pages, sometimes a live SSE stream), with ``--live-runs`` simulated training
runs posting file_stream every 15 s, for ``--load-minutes``; then ``--idle-minutes`` with no
traffic at all. Throughout it samples /healthz, the API process (CPU, RSS from /proc), the
PostgreSQL container (CPU, I/O from its cgroup), pg_stat_activity, pg_stat_statements and row
churn on the curve tables, and finally reads the API log for stall reports.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import secrets
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import orjson

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench  # noqa: E402

ROOT = bench.ROOT
API = bench.API
STRESS_EMAIL = "stress@bench.invalid"
CLK = os.sysconf("SC_CLK_TCK")


# ---------------------------------------------------------------------------- targets


async def targets(args: argparse.Namespace) -> None:
    """Projects weighted toward big and recently active ones, each with recent and long runs,
    and a non-admin stress user who is a member of their orgs (so the project list is a
    member's, not a super admin's list of everything)."""
    conn = await asyncpg.connect(bench.dsn(args.db_port))
    try:
        latest = await conn.fetchval("SELECT max(updated_at) FROM runs")
        rows = await conn.fetch(
            """
            SELECT p.pk, p.org_pk, o.name AS entity, p.name, count(r.pk) AS runs,
                   count(r.pk) FILTER (WHERE r.updated_at > $1::timestamptz - interval '14 days') AS recent,
                   count(r.pk) FILTER (WHERE r.state IN ('running', 'preempting')) AS running
            FROM projects p JOIN orgs o ON o.pk = p.org_pk JOIN runs r ON r.project_pk = p.pk
            WHERE p.deleted_at IS NULL AND o.deleted_at IS NULL AND r.deleted_at IS NULL
            GROUP BY p.pk, o.name ORDER BY count(r.pk) DESC
            """,
            latest,
        )
        projects = []
        for row in rows:
            weight = (row["runs"] ** 0.5) * (1 + row["recent"]) * (1 + row["running"])
            projects.append({**dict(row), "weight": weight})
        projects.sort(key=lambda p: -p["weight"])
        projects = projects[: args.projects]
        for p in projects:
            runs = await conn.fetch(
                """
                (SELECT name AS id, history_line_count AS lines, updated_at FROM runs
                 WHERE project_pk = $1 AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 20)
                UNION
                (SELECT name, history_line_count, updated_at FROM runs
                 WHERE project_pk = $1 AND deleted_at IS NULL ORDER BY history_line_count DESC LIMIT 10)
                """,
                p["pk"],
            )
            runs = sorted(runs, key=lambda r: r["updated_at"], reverse=True)
            # Recent runs are clicked most: weight by recency rank, with long runs still likely.
            p["runs"] = [
                {
                    "id": r["id"],
                    "lines": r["lines"],
                    "weight": 1 / (1 + i) + (0.2 if r["lines"] > 10_000 else 0),
                }
                for i, r in enumerate(runs)
            ]
            keys = await conn.fetch(
                "SELECT key FROM project_keys WHERE project_pk = $1 AND key LIKE 'summary.%' "
                "AND nums > 0 ORDER BY runs DESC LIMIT 5",
                p["pk"],
            )
            p["sort_keys"] = [k[0] for k in keys]
        creds = bench.credentials()
        user = await conn.fetchval("SELECT pk FROM users WHERE email = $1", STRESS_EMAIL)
        if user is None:
            user = await conn.fetchval(
                "INSERT INTO users (email, name, created_at) VALUES ($1, 'stress', now()) RETURNING pk",
                STRESS_EMAIL,
            )
            await conn.execute(
                "INSERT INTO sessions (user_pk, refresh_hash, created_at, expires_at, kind, name) "
                "VALUES ($1, $2, now(), now() + interval '365 days', 'cli', 'stress')",
                user,
                bench.sha256(creds["stress_token"] if "stress_token" in creds else stress_token()),
            )
        for org in {p["org_pk"] for p in projects}:
            await conn.execute(
                "INSERT INTO memberships (user_pk, org_pk, role, created_at) VALUES ($1, $2, 'member', now()) "
                "ON CONFLICT DO NOTHING",
                user,
                org,
            )
        out = {
            "projects": projects,
            "live_entity": projects[0]["entity"],
            "live_project": projects[0]["name"],
        }
        Path(args.out).write_text(json.dumps(out, indent=1, default=str))
        print(f"wrote {args.out}: {len(projects)} projects; top weights:")
        for p in projects[:8]:
            print(
                f"  pk {p['pk']}: {p['runs'] if isinstance(p['runs'], int) else len(p['runs'])} runs listed, weight {p['weight']:.0f}"
            )
    finally:
        await conn.close()


def stress_token() -> str:
    path = ROOT / "bench-credentials.json"
    creds = json.loads(path.read_text())
    if "stress_token" not in creds:
        creds["stress_token"] = "flock_cli_" + secrets.token_urlsafe(32)
        path.write_text(json.dumps(creds))
    return creds["stress_token"]


# ---------------------------------------------------------------------------- the load


class Recorder:
    def __init__(self, path: Path) -> None:
        self.f = open(path, "a")
        self.requests: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def write(self, kind: str, **fields: Any) -> None:
        record = {"t": round(time.time(), 3), "kind": kind, **fields}
        self.f.write(json.dumps(record, default=str) + "\n")
        if kind == "request":
            self.requests[fields["endpoint"]].append(record)

    def close(self) -> None:
        self.f.close()


async def call(
    client: httpx.AsyncClient, rec: Recorder, endpoint: str, method: str, path: str, **kw: Any
) -> httpx.Response | None:
    start = time.perf_counter()
    try:
        resp = await client.request(method, path, **kw)
        rec.write(
            "request",
            endpoint=endpoint,
            ms=round((time.perf_counter() - start) * 1000, 1),
            status=resp.status_code,
            bytes=len(resp.content),
        )
        return resp
    except httpx.TimeoutException:
        rec.write(
            "request",
            endpoint=endpoint,
            ms=round((time.perf_counter() - start) * 1000, 1),
            status="timeout",
        )
    except httpx.HTTPError as exc:
        rec.write(
            "request",
            endpoint=endpoint,
            ms=round((time.perf_counter() - start) * 1000, 1),
            status=f"error:{type(exc).__name__}",
        )
    return None


def header_runs(body: bytes) -> list[dict[str, Any]]:
    """The runs listed in an FLK2 snapshot's header."""
    if body[:4] != b"FLK2":
        return []
    n = int.from_bytes(body[4:8], "little")
    return orjson.loads(body[8 : 8 + n]).get("runs", [])


async def sse(
    client: httpx.AsyncClient,
    rec: Recorder,
    base: str,
    cursors: str,
    seconds: float,
    stop: asyncio.Event,
) -> None:
    """Keep the project's live stream open, as an open workspace does."""
    start = time.perf_counter()
    events = 0
    first = None
    try:
        async with client.stream(
            "GET", f"{base}/stream", params={"runs": cursors}, timeout=httpx.Timeout(30, read=60)
        ) as resp:
            status = resp.status_code
            deadline = time.monotonic() + seconds
            async for line in resp.aiter_lines():
                if line.startswith("event: "):
                    events += 1
                    if first is None:
                        first = (time.perf_counter() - start) * 1000
                if time.monotonic() > deadline or stop.is_set():
                    break
    except httpx.TimeoutException:
        status = "timeout"
    except httpx.HTTPError as exc:
        status = f"error:{type(exc).__name__}"
    rec.write(
        "request",
        endpoint="stream (SSE, first event)",
        ms=round(first or (time.perf_counter() - start) * 1000, 1),
        status=status,
        events=events,
        open_s=round(time.perf_counter() - start, 1),
    )


async def user(
    i: int, args: argparse.Namespace, t: dict[str, Any], rec: Recorder, stop: asyncio.Event
) -> None:
    rng = random.Random(1000 + i)
    projects = t["projects"]
    weights = [p["weight"] for p in projects]
    streams: list[asyncio.Task] = []
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{args.api_port}",
        headers={"Authorization": f"Bearer {stress_token()}"},
        timeout=httpx.Timeout(args.timeout),
    ) as client:

        async def think() -> bool:
            try:
                await asyncio.wait_for(stop.wait(), rng.uniform(args.think_min, args.think_max))
            except TimeoutError:
                return True
            return False

        await asyncio.sleep(
            rng.uniform(0, args.think_max)
        )  # users arrive over the first half minute
        while not stop.is_set():
            await call(client, rec, "projects list", "GET", f"{API}")
            if not await think():
                break
            p = rng.choices(projects, weights)[0]
            base = f"{API}/{p['entity']}/{p['name']}"
            body: dict[str, Any] = {
                "sort": "-created_at",
                "limit": 50,
                "columns": [
                    "display_name",
                    "state",
                    "created_at",
                    "updated_at",
                    "tags",
                    "group",
                    "summary.*",
                ],
            }
            if p["sort_keys"] and rng.random() < 0.3:
                body["sort"] = rng.choice(["-", ""]) + rng.choice(p["sort_keys"])
            if rng.random() < 0.2:
                body["filter"] = {"state": rng.choice(["finished", "running", "crashed"])}
            await call(client, rec, "runs table", "POST", f"{base}/runs/query", json=body)
            if not await think():
                break
            ws = await call(
                client,
                rec,
                "workspace",
                "GET",
                f"{base}/workspace",
                params={
                    "sort": "-created_at",
                    "offset": 0,
                    "limit": 50,
                    "system": "true",
                    "system_curves": "false",
                },
            )
            page = header_runs(ws.content) if ws is not None and ws.status_code == 200 else []
            if page:
                await call(
                    client,
                    rec,
                    "workspace system curves",
                    "GET",
                    f"{base}/workspace/curves",
                    params={
                        "runs": ",".join(r["id"] for r in page),
                        "history": "false",
                        "system": "true",
                    },
                )
                if rng.random() < args.sse_share:
                    cursors = ",".join(f"{r['id']}:{r['lines']}" for r in page)
                    streams.append(
                        asyncio.create_task(
                            sse(client, rec, base, cursors, rng.uniform(60, 120), stop)
                        )
                    )
            if not await think():
                break
            for _ in range(rng.choice([1, 1, 2, 3])):
                if not p["runs"]:
                    break
                r = rng.choices(p["runs"], [x["weight"] for x in p["runs"]])[0]
                run = f"{base}/runs/{r['id']}"
                await call(client, rec, "run", "GET", run)
                await call(
                    client, rec, "run curves", "GET", f"{run}/curves", params={"max_points": 2000}
                )
                if not await think():
                    break
                if rng.random() < 0.5:
                    await call(
                        client,
                        rec,
                        "run history",
                        "GET",
                        f"{run}/history",
                        params={"max_points": 2000},
                    )
                if rng.random() < 0.4:
                    await call(client, rec, "run logs", "GET", f"{run}/logs")
                if not await think():
                    break
        streams = [s for s in streams if not s.done()]
        if streams:
            await asyncio.gather(*streams, return_exceptions=True)


async def live_run(
    i: int, args: argparse.Namespace, t: dict[str, Any], rec: Recorder, stop: asyncio.Event
) -> None:
    """A training run posting file_stream every 15 s; half finish at the end, half just stop
    (as a killed job does), so crash marking has something to do in the idle phase."""
    rng = random.Random(i)
    entity, project = t["live_entity"], t["live_project"]
    name = f"stress{i:02d}{secrets.token_hex(3)}"
    auth = httpx.BasicAuth("api", bench.credentials()["wandb_key"])
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{args.api_port}", auth=auth, timeout=httpx.Timeout(args.timeout)
    ) as client:
        mutation = (
            "mutation UpsertBucket($name: String, $project: String, $entity: String) {"
            " upsertBucket(input: {name: $name, modelName: $project, entityName: $entity}) { bucket { id } } }"
        )
        await call(
            client,
            rec,
            "graphql upsertBucket",
            "POST",
            "/graphql",
            json={
                "query": mutation,
                "variables": {"name": name, "project": project, "entity": entity},
            },
        )
        await asyncio.sleep(rng.uniform(0, args.interval))
        k = 0
        t0 = 1.8e9
        dt = args.interval / args.lines
        while not stop.is_set():
            tick = time.monotonic()
            first = k * args.lines
            history = bench.history_payload(first, args.lines, args.metrics, rng, t0, dt)
            events = [
                orjson.dumps(
                    {
                        "_runtime": k * args.interval,
                        "_timestamp": t0 + k * args.interval,
                        **{f"system.gpu.{g}.gpu": rng.random() * 100 for g in range(8)},
                    }
                ).decode()
            ]
            payload = {
                "files": {
                    "wandb-history.jsonl": {"offset": first, "content": history},
                    "wandb-events.jsonl": {"offset": k, "content": events},
                }
            }
            await call(
                client,
                rec,
                "file_stream",
                "POST",
                f"/files/{entity}/{project}/{name}/file_stream",
                content=orjson.dumps(payload),
            )
            k += 1
            try:
                await asyncio.wait_for(
                    stop.wait(), max(0.0, args.interval - (time.monotonic() - tick))
                )
            except TimeoutError:
                pass
        if i % 2 == 0:
            await call(
                client,
                rec,
                "file_stream",
                "POST",
                f"/files/{entity}/{project}/{name}/file_stream",
                content=orjson.dumps({"files": {}, "complete": True, "exitcode": 0}),
            )


# ---------------------------------------------------------------------------- monitors


def api_pid(arm: str) -> int:
    """uvicorn's pid: the descendant of the `uv run` process bench.sh started that runs it."""
    parent = int((ROOT / "logs" / f"api-{arm}.pid").read_text())
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes().replace(b"\0", b" ")
            ppid = int((proc / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except OSError:
            continue
        if b"uvicorn" in cmdline and b"uv run" not in cmdline and ppid == parent:
            return int(proc.name)
    raise RuntimeError(f"no uvicorn process under {parent}")


def proc_cpu(pid: int) -> tuple[float, int]:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    cpu = (int(fields[11]) + int(fields[12])) / CLK
    rss = next(
        int(line.split()[1])
        for line in Path(f"/proc/{pid}/status").read_text().splitlines()
        if line.startswith("VmRSS")
    )
    return cpu, rss * 1024


def cgroup_stats(container: str) -> tuple[float, int, int]:
    cid = os.popen(f"docker inspect -f '{{{{.Id}}}}' {container}").read().strip()
    base = Path(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope")
    usage = next(
        int(line.split()[1])
        for line in (base / "cpu.stat").read_text().splitlines()
        if line.startswith("usage_usec")
    )
    rbytes = wbytes = 0
    for line in (base / "io.stat").read_text().splitlines():
        for part in line.split()[1:]:
            k, v = part.split("=")
            if k == "rbytes":
                rbytes += int(v)
            elif k == "wbytes":
                wbytes += int(v)
    return usage / 1e6, rbytes, wbytes


CHURN = """
SELECT relname AS rel, n_tup_ins AS ins, n_tup_upd AS upd, n_tup_del AS del FROM pg_stat_user_tables
WHERE schemaname = 'public' AND relname IN ('series_chunks', 'series_samples', 'runs', 'history', 'run_values', 'curve_migration_pending')
UNION ALL
SELECT 'metric_points', coalesce(sum(s.n_tup_ins), 0)::bigint, coalesce(sum(s.n_tup_upd), 0)::bigint, coalesce(sum(s.n_tup_del), 0)::bigint
FROM pg_stat_user_tables s JOIN timescaledb_information.chunks c
  ON c.chunk_schema = s.schemaname AND c.chunk_name = s.relname WHERE c.hypertable_name = 'metric_points'
"""

STATEMENTS = """
SELECT queryid, calls, total_exec_time, rows, left(regexp_replace(query, '\\s+', ' ', 'g'), 160) AS query
FROM pg_stat_statements WHERE dbid = (SELECT oid FROM pg_database WHERE datname = 'flock')
"""


async def monitors(
    args: argparse.Namespace, rec: Recorder, done: asyncio.Event, phase: dict[str, str]
) -> None:
    conn = await asyncpg.connect(bench.dsn(args.db_port))
    pid = api_pid(args.arm)
    container = f"flockbench-{args.arm}"
    has_points = await conn.fetchval("SELECT to_regclass('metric_points') IS NOT NULL")
    churn_sql = CHURN if has_points else CHURN.split("UNION ALL")[0]

    async def healthz() -> None:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{args.api_port}", timeout=10
        ) as client:
            while not done.is_set():
                start = time.perf_counter()
                try:
                    resp = await client.get("/healthz")
                    status: Any = resp.status_code
                except httpx.HTTPError as exc:
                    status = type(exc).__name__
                rec.write(
                    "healthz",
                    phase=phase["name"],
                    ms=round((time.perf_counter() - start) * 1000, 1),
                    status=status,
                )
                await asyncio.sleep(args.health_every)

    async def resources() -> None:
        last_api, _ = proc_cpu(pid)
        last_pg, last_r, last_w = cgroup_stats(container)
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(5)
            now = time.monotonic()
            cpu, rss = proc_cpu(pid)
            pg, r, w = cgroup_stats(container)
            dt = now - last
            rec.write(
                "resources",
                phase=phase["name"],
                api_cpu_pct=round(100 * (cpu - last_api) / dt, 1),
                api_rss_mb=round(rss / 2**20, 1),
                pg_cpu_pct=round(100 * (pg - last_pg) / dt, 1),
                pg_read_mbs=round((r - last_r) / dt / 2**20, 2),
                pg_write_mbs=round((w - last_w) / dt / 2**20, 2),
            )
            last_api, last_pg, last_r, last_w, last = cpu, pg, r, w, now

    async def database() -> None:
        last_churn = {r["rel"]: dict(r) for r in await conn.fetch(churn_sql)}
        last_statements = {r["queryid"]: dict(r) for r in await conn.fetch(STATEMENTS)}
        tick = 0
        while not done.is_set():
            await asyncio.sleep(10)
            tick += 1
            active = await conn.fetch(
                "SELECT backend_type, state, wait_event_type, wait_event, "
                "extract(epoch FROM now() - query_start)::float8 AS running_s, "
                "left(regexp_replace(query, '\\s+', ' ', 'g'), 160) AS query FROM pg_stat_activity "
                "WHERE datname = 'flock' AND pid <> pg_backend_pid() AND state IS DISTINCT FROM 'idle'"
            )
            workers = await conn.fetch(
                "SELECT backend_type, count(*) FROM pg_stat_activity WHERE backend_type NOT IN "
                "('client backend', 'checkpointer', 'background writer', 'walwriter', 'logical replication launcher', "
                "'archiver', 'io worker') GROUP BY 1"
            )
            rec.write(
                "activity",
                phase=phase["name"],
                active=[dict(a) for a in active],
                workers={w[0]: w[1] for w in workers},
            )
            if tick % 3 == 0:  # every 30 s: row churn and statement deltas
                churn = {r["rel"]: dict(r) for r in await conn.fetch(churn_sql)}
                rec.write(
                    "churn",
                    phase=phase["name"],
                    delta={
                        rel: {
                            k: churn[rel][k] - last_churn.get(rel, {}).get(k, 0)
                            for k in ("ins", "upd", "del")
                        }
                        for rel in churn
                    },
                )
                last_churn = churn
                statements = {r["queryid"]: dict(r) for r in await conn.fetch(STATEMENTS)}
                deltas = []
                for qid, s in statements.items():
                    calls = s["calls"] - last_statements.get(qid, {}).get("calls", 0)
                    if calls > 0:
                        ms = s["total_exec_time"] - last_statements.get(qid, {}).get(
                            "total_exec_time", 0
                        )
                        deltas.append(
                            {
                                "queryid": qid,
                                "calls": calls,
                                "ms": round(ms, 1),
                                "query": s["query"],
                            }
                        )
                deltas.sort(key=lambda d: -d["ms"])
                rec.write(
                    "statements",
                    phase=phase["name"],
                    top=deltas[:25],
                    distinct=len(deltas),
                    calls=sum(d["calls"] for d in deltas),
                )
                last_statements = statements

    try:
        await asyncio.gather(healthz(), resources(), database())
    finally:
        await conn.close()


async def run(args: argparse.Namespace) -> None:
    t = json.loads(Path(args.targets).read_text())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = Recorder(out_dir / f"stress-{args.arm}.jsonl")
    log_path = ROOT / "logs" / f"api-{args.arm}.log"
    log_start = log_path.stat().st_size if log_path.exists() else 0
    phase = {"name": "load"}
    stop_load = asyncio.Event()
    done = asyncio.Event()
    rec.write("phase", phase="load", users=args.users, live_runs=args.live_runs)
    mon = asyncio.create_task(monitors(args, rec, done, phase))
    tasks = [asyncio.create_task(user(i, args, t, rec, stop_load)) for i in range(args.users)]
    tasks += [
        asyncio.create_task(live_run(i, args, t, rec, stop_load)) for i in range(args.live_runs)
    ]
    await asyncio.sleep(args.load_minutes * 60)
    stop_load.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    phase["name"] = "idle"
    rec.write("phase", phase="idle")
    print(f"load done; idle for {args.idle_minutes} min", flush=True)
    await asyncio.sleep(args.idle_minutes * 60)
    done.set()
    await mon
    with open(log_path, "rb") as f:
        f.seek(log_start)
        for line in f:
            text = line.decode(errors="replace").rstrip()
            if " WARNING " in text or " ERROR " in text or "blocked" in text:
                rec.write("log", line=text[:2000])
    rec.write("phase", phase="end")
    rec.close()
    verdict_for(out_dir / f"stress-{args.arm}.jsonl", args.arm)


# ---------------------------------------------------------------------------- verdict


def pctl(values: list[float], p: float) -> float:
    return bench.pct(values, p) if values else float("nan")


def verdict_for(path: Path, arm: str) -> None:
    records = [json.loads(line) for line in open(path)]
    phases = [r for r in records if r["kind"] == "phase"]
    idle_start = next((r["t"] for r in phases if r["phase"] == "idle"), None)
    print(f"\n## {arm}\n")
    # Requests per endpoint.
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        if r["kind"] == "request":
            by[r["endpoint"]].append(r)
    total = sum(len(v) for v in by.values())
    five = sum(
        1 for v in by.values() for r in v if isinstance(r["status"], int) and r["status"] >= 500
    )
    failed = sum(1 for v in by.values() for r in v if not isinstance(r["status"], int))
    print(f"{total} requests, {five} 5xx, {failed} timeouts/connection errors\n")
    print("| endpoint | n | errors | p50 | p95 | p99 | max (ms) |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for endpoint, rs in sorted(by.items()):
        ok = [r["ms"] for r in rs if r["status"] == 200]
        errors = Counter(str(r["status"]) for r in rs if r["status"] != 200)
        print(
            f"| {endpoint} | {len(rs)} | {dict(errors) or 0} | {pctl(ok, 50):,.0f} | {pctl(ok, 95):,.0f} | {pctl(ok, 99):,.0f} | {max(ok, default=float('nan')):,.0f} |"
        )
    # Health.
    health = [r for r in records if r["kind"] == "healthz"]
    hms = [r["ms"] for r in health]
    bad_health = [r for r in health if r["status"] != 200 or r["ms"] >= 1000]
    print(
        f"\n/healthz: {len(health)} probes, p50 {pctl(hms, 50):.0f} ms, p99 {pctl(hms, 99):.0f} ms, max {max(hms, default=0):.0f} ms, {len(bad_health)} at or over 1 s or failed"
    )
    # Stalls.
    logs = [r["line"] for r in records if r["kind"] == "log"]
    if not logs and (ROOT / "logs" / f"api-{arm}.log").exists():
        logs = (ROOT / "logs" / f"api-{arm}.log").read_text(errors="replace").splitlines()
    stalls = [
        float(m.group(1))
        for line in logs
        if (m := re.search(r"event loop (?:was|is) blocked (?:for |\()([\d.]+)s", line))
    ]
    print(f"stall reports: {len(stalls)}, longest {max(stalls, default=0):.1f} s")
    errors = [line for line in logs if " ERROR " in line]
    if errors:
        print(f"API log errors: {len(errors)}; first: {errors[0][:300]}")
    # Resources.
    res = [r for r in records if r["kind"] == "resources"]
    load = [r for r in res if r["phase"] == "load"]
    idle = [r for r in res if r["phase"] == "idle"]
    if load:
        print(
            f"API CPU under load: p50 {pctl([r['api_cpu_pct'] for r in load], 50):.0f}%, max {max(r['api_cpu_pct'] for r in load):.0f}%; "
            f"PostgreSQL CPU p50 {pctl([r['pg_cpu_pct'] for r in load], 50):.0f}%, max {max(r['pg_cpu_pct'] for r in load):.0f}%; "
            f"PG read p50 {pctl([r['pg_read_mbs'] for r in load], 50):.1f} MB/s, write p50 {pctl([r['pg_write_mbs'] for r in load], 50):.1f} MB/s"
        )
    rss = [r["api_rss_mb"] for r in res]
    if rss:
        print(
            f"API RSS: start {rss[0]:.0f} MB, end of load {load[-1]['api_rss_mb'] if load else 0:.0f} MB, end {rss[-1]:.0f} MB, max {max(rss):.0f} MB"
        )
    settle_s = None
    spikes: list[tuple[int, float, float]] = []
    if idle and idle_start:
        print("idle, per minute (API CPU % / PG CPU % / PG write MB/s, averages):")
        minutes: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in idle:
            minutes[int((r["t"] - idle_start) // 60)].append(r)
        for m, rs in sorted(minutes.items()):
            avg = lambda k: sum(x[k] for x in rs) / len(rs)  # noqa: E731
            print(
                f"  min {m}: {avg('api_cpu_pct'):.1f} / {avg('pg_cpu_pct'):.1f} / {avg('pg_write_mbs'):.2f}"
            )
        # Settled: the first full minute in which every sample has API CPU under 5% and
        # PostgreSQL CPU under 10%. Later spikes are listed (crash marking, for one, runs
        # once crash_timeout after the last heartbeat) and fail only if they keep coming.
        quiet = [x["api_cpu_pct"] < 5 and x["pg_cpu_pct"] < 10 for x in idle]
        for i, r in enumerate(idle):
            window = [q for x, q in zip(idle[i:], quiet[i:], strict=True) if x["t"] - r["t"] < 60]
            if window and all(window) and idle[-1]["t"] - r["t"] >= 60:
                settle_s = r["t"] - idle_start
                spikes = [
                    (round(x["t"] - idle_start), x["api_cpu_pct"], x["pg_cpu_pct"])
                    for x, q in zip(idle[i:], quiet[i:], strict=True)
                    if not q
                ]
                break
        print(f"idle CPU settled after: {'never' if settle_s is None else f'{settle_s:.0f} s'}")
        if settle_s is not None and spikes:
            print(f"  later spikes (s into idle, API %, PG %): {spikes}")
    # Background statements and churn in the idle phase, after the first two minutes.
    late = [
        r
        for r in records
        if r["kind"] in ("statements", "churn", "activity")
        and idle_start
        and r["t"] - idle_start > 120
    ]
    # A statement repeats if it runs more than once a second, or keeps the database busy (over
    # 1 s of execution in total), after the first two idle minutes. The work loop's fixed 5 s
    # poll (claims that find nothing, and the pool's connection resets) stays under both.
    calls: Counter[str] = Counter()
    busy: Counter[str] = Counter()
    calls_late = 0
    for r in late:
        if r["kind"] == "statements":
            calls_late += r["calls"]
            for s in r["top"]:
                # asyncpg resets every connection it returns to the pool; those four
                # statements count pool releases (health checks, the poll), not work.
                if (
                    not s["query"].startswith(
                        ("SELECT relname AS rel", "SELECT queryid", "SELECT backend_type")
                    )
                    and s["query"] not in POOL_RESET
                ):
                    calls[s["query"]] += s["calls"]
                    busy[s["query"]] += s["ms"]
    span = max((r["t"] for r in late), default=0) - (idle_start or 0) - 120
    repeating = {
        q: (n, round(busy[q]))
        for q, n in calls.items()
        if (span > 0 and n / span > 1) or busy[q] > 1000
    }
    churn_late: Counter[str] = Counter()
    for r in late:
        if r["kind"] == "churn":
            for rel, d in r["delta"].items():
                churn_late[rel] += d["ins"] + d["upd"] + d["del"]
    long_active = Counter(
        a["query"]
        for r in late
        if r["kind"] == "activity"
        for a in r["active"]
        if a["backend_type"] == "client backend"
    )
    print(
        f"idle after 2 min ({span:.0f} s): {calls_late} statement calls; most called: {calls.most_common(6)}"
    )
    print(f"repeating or busy statements (calls, ms): {repeating or 'none'}")
    print(
        f"idle after 2 min: row churn {dict(churn_late)}; still-active queries seen: {long_active.most_common(5)}"
    )
    # Verdict.
    criteria = {
        "no stall over 1 s": not any(s > 1.0 for s in stalls),
        "/healthz always under 1 s": not bad_health,
        "no 5xx": five == 0,
        "idle CPU settles (within ~1 min)": settle_s is not None
        and settle_s <= 90
        and len(spikes) <= 3,
        "no repeating background statement": not repeating and not any(churn_late.values()),
    }
    print(
        "\n" + "\n".join(f"- {'PASS' if ok else 'FAIL'}: {name}" for name, ok in criteria.items())
    )
    print(f"\n**{arm}: {'PASS' if all(criteria.values()) else 'FAIL'}**")


POOL_RESET = {"RESET ALL", "SELECT pg_advisory_unlock_all()", "CLOSE ALL", "UNLISTEN *"}


def verdict(args: argparse.Namespace) -> None:
    for arm in args.arms:
        verdict_for(Path(args.out) / f"stress-{arm}.jsonl", arm)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("targets")
    p.add_argument("--db-port", type=int, required=True)
    p.add_argument("--projects", type=int, default=40)
    p.add_argument("--out", default=str(ROOT / "stress-targets.json"))
    p = sub.add_parser("run")
    p.add_argument("--arm", required=True)
    p.add_argument("--db-port", type=int, required=True)
    p.add_argument("--api-port", type=int, required=True)
    p.add_argument("--targets", default=str(ROOT / "stress-targets.json"))
    p.add_argument("--users", type=int, default=100)
    p.add_argument("--think-min", type=float, default=5)
    p.add_argument("--think-max", type=float, default=30)
    p.add_argument(
        "--sse-share",
        type=float,
        default=0.3,
        help="share of workspace views that keep the stream open",
    )
    p.add_argument("--live-runs", type=int, default=20)
    p.add_argument("--lines", type=int, default=15)
    p.add_argument("--metrics", type=int, default=200)
    p.add_argument("--interval", type=float, default=15)
    p.add_argument("--load-minutes", type=float, default=20)
    p.add_argument("--idle-minutes", type=float, default=10)
    p.add_argument("--health-every", type=float, default=2)
    p.add_argument("--timeout", type=float, default=60)
    p.add_argument("--out", default=str(ROOT / "stress"))
    p = sub.add_parser("verdict")
    p.add_argument("arms", nargs="+")
    p.add_argument("--out", default=str(ROOT / "stress"))
    args = parser.parse_args()
    if args.command == "targets":
        asyncio.run(targets(args))
    elif args.command == "run":
        asyncio.run(run(args))
    else:
        verdict(args)


if __name__ == "__main__":
    main()
