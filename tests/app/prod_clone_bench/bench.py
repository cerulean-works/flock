"""Client side of the prod-clone curve benchmark (see README.md in this folder).

Run with the API's own environment, from the repository root:

    UV_PROJECT_ENVIRONMENT=$ROOT/venv-main uv run --no-sync \
        python tests/app/prod_clone_bench/bench.py <command> [options]

Every result, target list and credential is written under $ROOT (on /mnt/data), never into
the repository: they name real projects and runs.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import secrets
import string
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import numpy as np
import orjson

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("ROOT", "/mnt/data/andrew/flock-bench"))
SH = str(HERE / "bench.sh")
API = "/api/v1/projects"
BENCH_EMAIL = "bench@bench.invalid"


def dsn(port: int) -> str:
    return f"postgresql://flock:{os.environ.get('PGPASS', 'bench')}@127.0.0.1:{port}/flock"


def credentials() -> dict[str, str]:
    """The bench user's CLI token and wandb key, shared by every arm's copy."""
    path = ROOT / "bench-credentials.json"
    if not path.exists():
        alphabet = string.ascii_letters + string.digits
        data = {
            "cli_token": "flock_cli_" + secrets.token_urlsafe(32),
            "wandb_key": "local-" + "".join(secrets.choice(alphabet) for _ in range(40)),
        }
        path.write_text(json.dumps(data))
        path.chmod(0o600)
    return json.loads(path.read_text())


def sha256(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def pct(samples: list[float], p: float) -> float:
    """Nearest-rank percentile (the rounded index 037 used)."""
    ordered = sorted(samples)
    return ordered[round((len(ordered) - 1) * p / 100)]


def sh(*args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run([SH, *args], check=True, env={**os.environ, **(env or {})})


# ---------------------------------------------------------------------------- prepare


async def prepare(args: argparse.Namespace) -> None:
    """Add the bench super admin (CLI token, wandb key) and set ``meta.curve_storage``."""
    creds = credentials()
    conn = await asyncpg.connect(dsn(args.db_port))
    try:
        user = await conn.fetchval("SELECT pk FROM users WHERE email = $1", BENCH_EMAIL)
        if user is None:
            user = await conn.fetchval(
                "INSERT INTO users (email, name, is_superadmin, created_at) "
                "VALUES ($1, 'bench', true, now()) RETURNING pk",
                BENCH_EMAIL,
            )
            await conn.execute(
                "INSERT INTO sessions (user_pk, refresh_hash, created_at, expires_at, kind, name) "
                "VALUES ($1, $2, now(), now() + interval '365 days', 'cli', 'bench')",
                user,
                sha256(creds["cli_token"]),
            )
            await conn.execute(
                "INSERT INTO api_keys (user_pk, name, prefix, hash, created_at) "
                "VALUES ($1, 'bench', $2, $3, now())",
                user,
                creds["wandb_key"][:12],
                sha256(creds["wandb_key"]),
            )
        if args.curve_storage:
            async with conn.transaction():
                await conn.execute(
                    "UPDATE meta SET value = $1 WHERE key = 'curve_storage'", args.curve_storage
                )
                if args.curve_storage == "paused":  # operations.md, "Migrating metric curves"
                    await conn.execute("TRUNCATE metric_rollup_progress")
        state = await conn.fetchval("SELECT value FROM meta WHERE key = 'curve_storage'")
        print(f"bench user {user}; curve_storage = {state}")
    finally:
        await conn.close()


# Background work that `Store.work` would do on its next rounds (no setting turns it off).
PENDING_WORK = """
SELECT
  (SELECT count(*) FROM runs WHERE uncompacted > 0 AND deleted_at IS NULL
     AND (state NOT IN ('running', 'preempting') OR uncompacted >= 64)) AS compactions,
  (SELECT count(*) FROM runs WHERE deleted_at IS NOT NULL) AS purges,
  (SELECT count(*) FROM project_key_changes) AS folds
"""


async def drain(args: argparse.Namespace) -> None:
    """Wait until the running API has no compaction, purge or fold left, and is idle."""
    conn = await asyncpg.connect(dsn(args.db_port))
    try:
        quiet_since = None
        start = time.monotonic()
        while True:
            work = await conn.fetchrow(PENDING_WORK)
            busy = await conn.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = 'flock' "
                "AND state = 'active' AND pid <> pg_backend_pid() AND backend_type = 'client backend'"
            )
            pending = any(work.values()) or busy
            now = time.monotonic()
            if pending:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = now
            elif now - quiet_since >= args.quiet:
                print(f"drained after {now - start:.0f} s")
                return
            if int(now - start) % 30 == 0:
                print(f"{now - start:.0f} s: {dict(work)} active={busy}", flush=True)
            await asyncio.sleep(1)
    finally:
        await conn.close()


# ---------------------------------------------------------------------------- targets


async def targets(args: argparse.Namespace) -> None:
    """Pick the read targets from the copy: the largest and the widest project, the longest
    runs and seeded samples of typical runs (p50 and p90 line counts)."""
    rng = random.Random(args.seed)
    conn = await asyncpg.connect(dsn(args.db_port))
    try:
        live_runs = "r.deleted_at IS NULL AND p.deleted_at IS NULL AND o.deleted_at IS NULL"
        base = (
            "FROM runs r JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk "
            f"WHERE {live_runs}"
        )

        async def project(pk: int) -> dict[str, Any]:
            row = await conn.fetchrow(
                "SELECT p.pk, o.name AS entity, p.name, "
                "(SELECT count(*) FROM runs r WHERE r.project_pk = p.pk AND r.deleted_at IS NULL) "
                "AS runs, (SELECT count(*) FROM project_keys k WHERE k.project_pk = p.pk) AS columns "
                "FROM projects p JOIN orgs o ON o.pk = p.org_pk WHERE p.pk = $1",
                pk,
            )
            page = await conn.fetch(
                "SELECT pk, name, state, history_line_count FROM runs "
                "WHERE project_pk = $1 AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 50",
                pk,
            )
            return {
                **dict(row),
                "page_ids": [r["name"] for r in page],
                "page_pks": [r["pk"] for r in page],
                "page_active": sum(r["state"] in ("running", "preempting") for r in page),
                "page_lines": sum(r["history_line_count"] for r in page),
            }

        largest = await conn.fetchval(
            f"SELECT r.project_pk {base} GROUP BY 1 ORDER BY count(*) DESC LIMIT 1"
        )
        wide = await conn.fetchval(
            "SELECT k.project_pk FROM project_keys k JOIN projects p ON p.pk = k.project_pk "
            "WHERE p.deleted_at IS NULL AND k.project_pk <> $1 "
            "GROUP BY 1 ORDER BY count(*) DESC LIMIT 1",
            largest,
        )
        top = await conn.fetch(
            f"SELECT r.project_pk {base} GROUP BY 1 ORDER BY count(*) DESC LIMIT 8"
        )

        async def run(pk: int) -> dict[str, Any]:
            row = await conn.fetchrow(
                "SELECT r.pk, o.name AS entity, p.name AS project, r.name AS id, r.state, "
                "r.history_line_count AS lines, r.events_line_count AS system_lines "
                "FROM runs r JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk "
                "WHERE r.pk = $1",
                pk,
            )
            # The run's biggest logged metric that isn't an axis: what a chart of it reads.
            key = await conn.fetchval(
                "SELECT key FROM series_chunks WHERE run_pk = $1 AND stream = 'history' "
                "AND key NOT LIKE '\\_%' GROUP BY key ORDER BY sum(n) DESC, key LIMIT 1",
                pk,
            )
            metrics = await conn.fetchval(
                "SELECT count(*) FROM run_metrics WHERE run_pk = $1 AND stream = 'history'", pk
            )
            return {**dict(row), "key": key, "metrics": metrics}

        longest = [
            r[0]
            for r in await conn.fetch(
                f"SELECT r.pk {base} ORDER BY r.history_line_count DESC LIMIT {args.longest}"
            )
        ]

        async def sample(lo: int, hi: int, n: int) -> list[int]:
            pks = [
                r[0]
                for r in await conn.fetch(
                    f"SELECT r.pk {base} AND r.history_line_count BETWEEN $1 AND $2 ORDER BY r.pk",
                    lo,
                    hi,
                )
            ]
            return sorted(rng.sample(pks, min(n, len(pks))))

        quantiles = await conn.fetchrow(
            f"SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY r.history_line_count) AS p50, "
            f"percentile_disc(0.9) WITHIN GROUP (ORDER BY r.history_line_count) AS p90, "
            f"percentile_disc(0.99) WITHIN GROUP (ORDER BY r.history_line_count) AS p99, "
            f"count(*) AS runs {base}"
        )
        p50, p90 = quantiles["p50"], quantiles["p90"]
        out = {
            "quantiles": dict(quantiles),
            "projects": {
                "largest": await project(largest),
                "wide": await project(wide),
            },
            "top_projects": [await project(r[0]) for r in top],
            "runs": {
                "longest": [await run(pk) for pk in longest],
                "p90": [
                    await run(pk)
                    for pk in await sample(int(p90 * 0.9), int(p90 * 1.1), args.typical)
                ],
                "p50": [
                    await run(pk)
                    for pk in await sample(int(p50 * 0.9), int(p50 * 1.1), args.typical)
                ],
            },
            # Parity sample: the longest runs and seeded random runs with history.
            "parity": longest
            + sorted(
                rng.sample(
                    [
                        r[0]
                        for r in await conn.fetch(
                            f"SELECT r.pk {base} AND r.history_line_count > 0"
                        )
                    ],
                    args.parity,
                )
            ),
        }
        out["parity_runs"] = [await run(pk) for pk in out["parity"]]
        path = Path(args.out)
        path.write_text(json.dumps(out, indent=1, default=str))
        print(f"wrote {path}")
        summary = {
            "quantiles": out["quantiles"],
            "largest": {
                k: out["projects"]["largest"][k]
                for k in ("pk", "runs", "columns", "page_active", "page_lines")
            },
            "wide": {
                k: out["projects"]["wide"][k]
                for k in ("pk", "runs", "columns", "page_active", "page_lines")
            },
            "longest": [
                (r["pk"], r["lines"], r["metrics"], r["state"]) for r in out["runs"]["longest"]
            ],
            "p90": [(r["pk"], r["lines"], r["metrics"]) for r in out["runs"]["p90"]],
            "p50": [(r["pk"], r["lines"], r["metrics"]) for r in out["runs"]["p50"]],
        }
        print(json.dumps(summary, default=str))
    finally:
        await conn.close()


# ---------------------------------------------------------------------------- reads


def read_items(t: dict[str, Any]) -> list[dict[str, Any]]:
    """Every timed request of one pass, in a fixed order."""
    items: list[dict[str, Any]] = []
    for label in ("largest", "wide"):
        p = t["projects"][label]
        base = f"{API}/{p['entity']}/{p['name']}"
        ids = ",".join(p["page_ids"])
        # What the web app's Runs page sends first (app/web/src/lib/server/snapshot.ts).
        items.append(
            dict(
                cat=f"workspace/{label}",
                path=f"{base}/workspace",
                params={
                    "sort": "-created_at",
                    "offset": 0,
                    "limit": 50,
                    "system": "true",
                    "system_curves": "false",
                },
                pks=p["page_pks"],
            )
        )
        # The API's own default limits (limit=100, 500 points, no system metrics).
        items.append(
            dict(
                cat=f"workspace_api_default/{label}", path=f"{base}/workspace", params={}, pks=None
            )
        )
        # Then the page's system curves (D241) and a page of runs' curves (D239).
        items.append(
            dict(
                cat=f"workspace_system/{label}",
                path=f"{base}/workspace/curves",
                params={"runs": ids, "history": "false", "system": "true"},
                pks=p["page_pks"],
            )
        )
        items.append(
            dict(
                cat=f"workspace_curves/{label}",
                path=f"{base}/workspace/curves",
                params={"runs": ids, "points": 500},
                pks=p["page_pks"],
            )
        )
        items.append(
            dict(
                cat=f"runs_table/{label}",
                path=f"{base}/runs/query",
                body={
                    "sort": "-created_at",
                    "limit": 50,
                    "columns": ["display_name", "state", "created_at", "summary.*", "config.*"],
                },
                pks=None,
            )
        )
    for size in ("longest", "p90", "p50"):
        for r in t["runs"][size]:
            base = f"{API}/{r['entity']}/{r['project']}/runs/{r['id']}"
            items.append(
                dict(
                    cat=f"run_curves/{size}",
                    path=f"{base}/curves",
                    params={"max_points": 2000},
                    pks=[r["pk"]],
                )
            )
            items.append(
                dict(
                    cat=f"run_history_2000/{size}",
                    path=f"{base}/history",
                    params={"max_points": 2000},
                    pks=None,
                )
            )
            if r["key"]:
                items.append(
                    dict(
                        cat=f"run_history_full_key/{size}",
                        path=f"{base}/history",
                        params={"keys": r["key"], "max_points": 0},
                        pks=None,
                    )
                )
            since = max(0, r["lines"] - 100)
            items.append(
                dict(
                    cat=f"sse_replay_100/{size}",
                    path=f"{API}/{r['entity']}/{r['project']}/stream",
                    params={"runs": f"{r['id']}:{since}"},
                    sse=True,
                    pks=None,
                )
            )
    return items


async def timed(client: httpx.AsyncClient, item: dict[str, Any]) -> tuple[float, int, int]:
    """One request: milliseconds until the whole body (SSE: the replayed history event)."""
    start = time.perf_counter()
    if item.get("sse"):
        size = 0
        async with client.stream("GET", item["path"], params=item["params"]) as resp:
            event = None
            async for line in resp.aiter_lines():
                size += len(line)
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: ") and event == "history":
                    break
            status = resp.status_code
    elif "body" in item:
        resp = await client.post(item["path"], json=item["body"])
        size, status = len(resp.content), resp.status_code
    else:
        resp = await client.get(item["path"], params=item["params"])
        size, status = len(resp.content), resp.status_code
    return (time.perf_counter() - start) * 1000, status, size


class Clearer:
    """Deletes runs' kept samples (D246) before a request, so it reads the curve storage."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.conn: asyncpg.Connection | None = None

    async def __call__(self, pks: list[int] | None) -> None:
        if not pks:
            return
        if self.conn is None or self.conn.is_closed():
            self.conn = await asyncpg.connect(dsn(self.port))
        await self.conn.execute("DELETE FROM series_samples WHERE run_pk = ANY($1)", pks)

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None


def api_client(port: int) -> httpx.AsyncClient:
    token = credentials()["cli_token"]
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(600.0),
    )


def restart(args: argparse.Namespace, cold: bool) -> None:
    sh("api-stop", args.arm)
    if cold:
        sh("pg-restart", args.arm)
        sh("drop-cache")
    sh("api-start", args.arm, args.src, str(args.api_port), str(args.db_port), *args.api_env)


async def reads(args: argparse.Namespace) -> None:
    t = json.loads(Path(args.targets).read_text())
    items = read_items(t)
    if args.only:
        items = [i for i in items if any(i["cat"].startswith(o) for o in args.only)]
    nocache = args.mode == "nocache"
    out = open(args.out, "a")
    clear = Clearer(args.db_port)

    def record(**fields: Any) -> None:
        out.write(json.dumps({"arm": args.arm, "mode": args.mode, **fields}) + "\n")
        out.flush()

    async def one(client: httpx.AsyncClient, item: dict[str, Any], phase: str, rnd: int) -> None:
        if nocache:
            await clear(item.get("pks"))
        ms, status, size = await timed(client, item)
        if status != 200:
            print(f"  {item['cat']} -> HTTP {status}", flush=True)
        record(
            phase=phase,
            round=rnd,
            cat=item["cat"],
            path=item["path"],
            ms=round(ms, 2),
            status=status,
            bytes=size,
        )
        if nocache:
            await asyncio.sleep(0.3)  # let the response's background keep_samples land first

    try:
        for rnd in range(args.cold_rounds):
            await clear.close()  # its connection doesn't survive the restart
            restart(args, cold=True)
            print(f"cold round {rnd + 1}/{args.cold_rounds}", flush=True)
            async with api_client(args.api_port) as client:
                for item in items:
                    await one(client, item, "cold", rnd)
        if not args.cold_rounds:
            restart(args, cold=False)
        async with api_client(args.api_port) as client:
            for rep in range(args.warm_reps):
                print(f"warm rep {rep + 1}/{args.warm_reps}", flush=True)
                for item in items:
                    await one(client, item, "warm", rep)
    finally:
        await clear.close()
        out.close()


# ---------------------------------------------------------------------------- concurrency


async def concurrency(args: argparse.Namespace) -> None:
    """``viewers`` simultaneous viewers each load workspaces (page, then its system curves)
    for ``seconds``, while a probe hits /healthz every 100 ms."""
    t = json.loads(Path(args.targets).read_text())
    projects = t["top_projects"]
    log_path = ROOT / "logs" / f"api-{args.arm}.log"
    log_start = log_path.stat().st_size if log_path.exists() else 0
    out = open(args.out, "a")
    stop = asyncio.Event()
    nocache = args.mode == "nocache"

    done: list[dict[str, Any]] = []

    def record(**fields: Any) -> None:
        if "status" in fields:
            done.append(fields)
        out.write(
            json.dumps({"arm": args.arm, "mode": args.mode, "phase": "concurrent", **fields}) + "\n"
        )

    async def viewer(i: int) -> None:
        async with api_client(args.api_port) as client:
            k = i
            while not stop.is_set():
                p = projects[k % len(projects)]
                k += 1
                base = f"{API}/{p['entity']}/{p['name']}"
                for cat, item in (
                    (
                        "workspace",
                        dict(
                            path=f"{base}/workspace",
                            params={
                                "sort": "-created_at",
                                "offset": 0,
                                "limit": 50,
                                "system": "true",
                                "system_curves": "false",
                            },
                        ),
                    ),
                    (
                        "workspace_system",
                        dict(
                            path=f"{base}/workspace/curves",
                            params={
                                "runs": ",".join(p["page_ids"]),
                                "history": "false",
                                "system": "true",
                            },
                        ),
                    ),
                ):
                    ms, status, size = await timed(client, item)
                    record(
                        cat=f"{cat}/{args.viewers}_viewers",
                        viewer=i,
                        ms=round(ms, 2),
                        status=status,
                        bytes=size,
                    )

    async def clearer() -> None:
        # Without kept samples, every load reads the curve storage.
        conn = await asyncpg.connect(dsn(args.db_port))
        pks = [pk for p in projects for pk in p["page_pks"]]
        try:
            while not stop.is_set():
                # SKIP LOCKED: never wait on (or deadlock with) the API's own upserts.
                await conn.execute(
                    "DELETE FROM series_samples WHERE ctid IN (SELECT ctid FROM series_samples "
                    "WHERE run_pk = ANY($1) FOR UPDATE SKIP LOCKED)",
                    pks,
                )
                await asyncio.sleep(0.5)
        finally:
            await conn.close()

    async def probe() -> list[float]:
        lat = []
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{args.api_port}", timeout=60
        ) as client:
            while not stop.is_set():
                s = time.perf_counter()
                await client.get("/healthz")
                lat.append((time.perf_counter() - s) * 1000)
                await asyncio.sleep(0.1)
        return lat

    tasks = [asyncio.create_task(viewer(i)) for i in range(args.viewers)]
    probe_task = asyncio.create_task(probe())
    extra = [asyncio.create_task(clearer())] if nocache else []
    await asyncio.sleep(args.seconds)
    stop.set()
    await asyncio.gather(*tasks, *extra)
    health = await probe_task
    stalls = []
    if log_path.exists():
        with open(log_path, "rb") as f:
            f.seek(log_start)
            lines = [line.decode(errors="replace").strip() for line in f]
        stalls = [line for line in lines if "event loop" in line]
        errors = [
            line for line in lines if " ERROR " in line or "WARNING" in line and "503" in line
        ]
    else:
        errors = []
    requests = [r for r in done if r["status"] != 200]
    record(
        cat="healthz",
        ms=round(max(health), 2),
        p99=round(pct(health, 99), 2),
        probes=len(health),
        stalls=len(stalls),
        errors=len(errors),
        non_200=len(requests),
        loads=len(done),
    )
    for line in errors[:10]:
        print("  error:", line[:300])
    out.close()
    print(
        f"healthz max {max(health):.0f} ms p99 {pct(health, 99):.0f} ms; {len(stalls)} stall reports"
    )
    for line in stalls[:20]:
        print("  ", line[:300])


# ---------------------------------------------------------------------------- ingest

WRITE_TABLES = (
    "series_chunks",
    "history",
    "events",
    "run_metrics",
    "run_values",
    "curve_migration_pending",
    "series_samples",
    "runs",
)


async def write_stats(conn: asyncpg.Connection) -> dict[str, Any]:
    rows = {
        r["relname"]: r["n_tup_ins"] + r["n_tup_upd"] + r["n_tup_del"]
        for r in await conn.fetch(
            "SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables "
            "WHERE schemaname = 'public' AND relname = ANY($1)",
            list(WRITE_TABLES),
        )
    }
    has_points = await conn.fetchval("SELECT to_regclass('metric_points') IS NOT NULL")
    if has_points:
        rows["metric_points"] = await conn.fetchval(
            "SELECT coalesce(sum(s.n_tup_ins + s.n_tup_upd + s.n_tup_del), 0)::bigint FROM pg_stat_user_tables s "
            "JOIN timescaledb_information.chunks c ON c.chunk_schema = s.schemaname AND c.chunk_name = s.relname "
            "WHERE c.hypertable_name = 'metric_points'"
        )
    wal = await conn.fetchrow("SELECT wal_records, wal_fpi, wal_bytes FROM pg_stat_wal")
    lsn = await conn.fetchval("SELECT pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0')::bigint")
    return {
        "rows": rows,
        "wal_bytes": int(wal["wal_bytes"]),
        "wal_records": wal["wal_records"],
        "wal_fpi": wal["wal_fpi"],
        "lsn": lsn,
    }


def history_payload(
    first: int, count: int, metrics: int, rng: random.Random, t0: float, dt: float
) -> list[str]:
    lines = []
    for line in range(first, first + count):
        row: dict[str, Any] = {"_step": line, "_runtime": line * dt, "_timestamp": t0 + line * dt}
        for j in range(metrics):
            row[f"train/metric_{j:03d}"] = rng.random() / (1 + line / 1000) + j
        lines.append(orjson.dumps(row).decode())
    return lines


async def ingest(args: argparse.Namespace) -> None:
    """``runs`` concurrent runs each POST a file_stream request every ``interval`` s with
    ``lines`` history lines of ``metrics`` metrics (and one system sample), for ``requests``
    requests, then finish. WAL and rows written are compared after background work drains."""
    dt = args.interval / max(args.lines, 1)
    t = json.loads(Path(args.targets).read_text())
    entity = t["projects"]["largest"]["entity"]
    project = f"bench-ingest-{args.arm}-{int(time.time())}"
    key = credentials()["wandb_key"]
    auth = httpx.BasicAuth("api", key)
    conn = await asyncpg.connect(dsn(args.db_port))
    out = open(args.out, "a")
    names = [f"bench{i:03d}{secrets.token_hex(3)}" for i in range(args.runs)]
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{args.api_port}", auth=auth, timeout=600
    ) as client:
        mutation = (
            "mutation UpsertBucket($name: String, $project: String, $entity: String) {"
            " upsertBucket(input: {name: $name, modelName: $project, entityName: $entity}) {"
            " bucket { id name } inserted } }"
        )
        for name in names:
            resp = await client.post(
                "/graphql",
                json={
                    "query": mutation,
                    "variables": {"name": name, "project": project, "entity": entity},
                },
            )
            assert resp.status_code == 200 and "errors" not in resp.json(), resp.text
        await conn.execute("CHECKPOINT")
        before = await write_stats(conn)
        start = time.monotonic()
        latencies: list[float] = []

        async def writer(i: int, name: str) -> None:
            rng = random.Random(i)
            t0 = 1.8e9
            await asyncio.sleep(rng.uniform(0, args.interval))
            for k in range(args.requests):
                tick = time.monotonic()
                first = k * args.lines
                body = {
                    "files": {
                        "wandb-history.jsonl": {
                            "offset": first,
                            "content": history_payload(
                                first, args.lines, args.metrics, rng, t0, dt
                            ),
                        },
                        "wandb-events.jsonl": {
                            "offset": k,
                            "content": [
                                orjson.dumps(
                                    {
                                        "_runtime": k * args.interval,
                                        "_timestamp": t0 + k * args.interval,
                                        **{
                                            f"system.gpu.{g}.gpu": rng.random() * 100
                                            for g in range(8)
                                        },
                                        **{
                                            f"system.gpu.{g}.memory": rng.random() * 100
                                            for g in range(8)
                                        },
                                        "system.cpu": rng.random() * 100,
                                    }
                                ).decode()
                            ],
                        },
                    }
                }
                s = time.perf_counter()
                resp = await client.post(
                    f"/files/{entity}/{project}/{name}/file_stream", content=orjson.dumps(body)
                )
                ms = (time.perf_counter() - s) * 1000
                assert resp.status_code == 200, resp.text
                latencies.append(ms)
                out.write(
                    json.dumps(
                        {
                            "arm": args.arm,
                            "mode": "ingest",
                            "phase": "ingest",
                            "cat": f"file_stream/{args.runs}runs_{args.lines}x{args.metrics}",
                            "round": k,
                            "ms": round(ms, 2),
                            "status": 200,
                        }
                    )
                    + "\n"
                )
                await asyncio.sleep(max(0.0, args.interval - (time.monotonic() - tick)))
            resp = await client.post(
                f"/files/{entity}/{project}/{name}/file_stream",
                content=orjson.dumps({"files": {}, "complete": True, "exitcode": 0}),
            )
            assert resp.status_code == 200, resp.text

        await asyncio.gather(*(writer(i, n) for i, n in enumerate(names)))
        elapsed = time.monotonic() - start
        written = await write_stats(conn)
    # Then the finished runs' compaction (packed chunks), which the work loop does.
    for _ in range(600):
        left = await conn.fetchval(
            "SELECT count(*) FROM runs r JOIN projects p ON p.pk = r.project_pk WHERE p.name = $1 AND r.uncompacted > 0",
            project,
        )
        if not left:
            break
        await asyncio.sleep(1)
    await asyncio.sleep(15)  # backends flush table statistics within about 10 s of idling
    after = await write_stats(conn)
    # Exact contents of what the runs wrote, besides the statistics counters.
    stored = dict(
        await conn.fetchrow(
            "SELECT (SELECT count(*) FROM series_chunks c WHERE c.run_pk = ANY(r.pks)) AS chunk_rows, "
            "(SELECT coalesce(sum(n), 0)::bigint FROM series_chunks c WHERE c.run_pk = ANY(r.pks)) AS chunk_points, "
            "(SELECT pg_size_pretty(coalesce(sum(pg_column_size(c.*)), 0)) FROM series_chunks c WHERE c.run_pk = ANY(r.pks)) AS chunk_bytes, "
            "(SELECT count(*) FROM history h WHERE h.run_pk = ANY(r.pks)) AS history_rows "
            "FROM (SELECT array_agg(r.pk) AS pks FROM runs r JOIN projects p ON p.pk = r.project_pk WHERE p.name = $1) r",
            project,
        )
    )
    if await conn.fetchval("SELECT to_regclass('metric_points') IS NOT NULL"):
        stored["metric_points_rows"] = await conn.fetchval(
            "SELECT count(*) FROM metric_points p JOIN run_metrics m ON m.series_id = p.series_id "
            "JOIN runs r ON r.pk = m.run_pk JOIN projects j ON j.pk = r.project_pk WHERE j.name = $1",
            project,
        )
    await conn.close()

    def delta(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
        return {
            "wal_bytes": b["wal_bytes"] - a["wal_bytes"],
            "wal_fpi": b["wal_fpi"] - a["wal_fpi"],
            "lsn_bytes": b["lsn"] - a["lsn"],
            "rows": {k: b["rows"].get(k, 0) - a["rows"].get(k, 0) for k in b["rows"]},
        }

    summary = {
        "arm": args.arm,
        "mode": "ingest",
        "phase": "ingest_summary",
        "cat": f"file_stream/{args.runs}runs_{args.lines}x{args.metrics}",
        "requests": len(latencies),
        "points": args.runs * args.requests * args.lines * (args.metrics + 3),
        "elapsed_s": round(elapsed, 1),
        "p50": round(pct(latencies, 50), 2),
        "p95": round(pct(latencies, 95), 2),
        "p99": round(pct(latencies, 99), 2),
        "max": round(max(latencies), 2),
        "during_writes": delta(before, written),
        "including_compaction": delta(before, after),
        "stored": stored,
    }
    out.write(json.dumps(summary) + "\n")
    out.close()
    print(json.dumps(summary, indent=1))


# ---------------------------------------------------------------------------- sizes

SIZES = """
WITH rels AS (
  SELECT c.oid, n.nspname, c.relname, c.relkind
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r', 'p', 'm') AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
)
SELECT nspname, relname, pg_total_relation_size(oid) AS total, pg_relation_size(oid) AS heap,
       pg_indexes_size(oid) AS indexes,
       pg_total_relation_size(oid) - pg_relation_size(oid) - pg_indexes_size(oid) AS toast
FROM rels ORDER BY total DESC
"""


async def sizes(args: argparse.Namespace) -> None:
    conn = await asyncpg.connect(dsn(args.db_port))
    try:
        result: dict[str, Any] = {"arm": args.arm, "label": args.label}
        result["database"] = await conn.fetchval("SELECT pg_database_size('flock')")
        rows = [dict(r) for r in await conn.fetch(SIZES)]
        result["relations"] = rows
        has_ts = await conn.fetchval(
            "SELECT count(*) FROM pg_extension WHERE extname = 'timescaledb'"
        )
        result["hypertables"] = []
        if has_ts:
            for h in await conn.fetch(
                "SELECT hypertable_schema, hypertable_name FROM timescaledb_information.hypertables"
            ):
                name = f'"{h[0]}"."{h[1]}"'
                d = await conn.fetchrow(f"SELECT * FROM hypertable_detailed_size('{name}')")
                chunks = await conn.fetchval(
                    "SELECT count(*) FROM timescaledb_information.chunks WHERE hypertable_schema = $1 AND hypertable_name = $2",
                    h[0],
                    h[1],
                )
                result["hypertables"].append(
                    {"name": f"{h[0]}.{h[1]}", "chunks": chunks, **dict(d)}
                )
            result["caggs"] = [
                dict(r)
                for r in await conn.fetch(
                    "SELECT view_name, materialization_hypertable_schema AS schema, materialization_hypertable_name AS name "
                    "FROM timescaledb_information.continuous_aggregates"
                )
            ]
        state = await conn.fetchval("SELECT value FROM meta WHERE key = 'curve_storage'")
        result["curve_storage"] = state
        counts = {}
        for table in (
            "series_chunks",
            "run_metrics",
            "series_samples",
            "curve_migration_pending",
            "metric_rollup_retired",
        ):
            if await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", table):
                counts[table] = await conn.fetchval(
                    "SELECT reltuples::bigint FROM pg_class WHERE oid = $1::regclass", table
                )
        result["row_estimates"] = counts
    finally:
        await conn.close()
    with open(args.out, "a") as f:
        f.write(json.dumps(result, default=str) + "\n")
    gib = 2**30
    print(f"database {result['database'] / gib:.2f} GiB")
    for r in rows[:25]:
        print(
            f"  {r['nspname']}.{r['relname']}: {r['total'] / gib:.2f} GiB (heap {r['heap'] / gib:.2f}, idx {r['indexes'] / gib:.2f}, toast {r['toast'] / gib:.2f})"
        )
    for h in result["hypertables"]:
        print(f"  hypertable {h['name']}: {h['total_bytes'] / gib:.2f} GiB in {h['chunks']} chunks")


# ---------------------------------------------------------------------------- parity


def flk2(body: bytes) -> tuple[dict[str, Any], bytes]:
    assert body[:4] == b"FLK2", body[:100]
    n = int(np.frombuffer(body[4:8], "<u4")[0])
    header = orjson.loads(body[8 : 8 + n])
    header.pop("now", None)
    start = 8 + n + (-(8 + n)) % 8
    return header, body[start:]


async def parity_dump(args: argparse.Namespace) -> None:
    """Fetch, for each parity run: its full JSON history (every metric, max_points=0), the
    sampled JSON history at 2,000 points, the FLK2 run curves, and a 100-line SSE replay;
    plus both projects' workspace snapshots. Saved under ROOT/parity/ARM for comparison."""
    t = json.loads(Path(args.targets).read_text())
    dest = ROOT / "parity" / args.arm
    dest.mkdir(parents=True, exist_ok=True)
    clear = Clearer(args.db_port)
    async with api_client(args.api_port) as client:
        for r in t["parity_runs"]:
            base = f"{API}/{r['entity']}/{r['project']}/runs/{r['id']}"
            for name, params in (("full", {"max_points": 0}), ("s2000", {"max_points": 2000})):
                resp = await client.get(f"{base}/history", params=params)
                (dest / f"{r['pk']}.{name}.json").write_bytes(
                    resp.content if resp.status_code == 200 else b"HTTP %d" % resp.status_code
                )
            await clear([r["pk"]])
            resp = await client.get(f"{base}/curves", params={"max_points": 2000})
            (dest / f"{r['pk']}.curves.flk2").write_bytes(resp.content)
            since = max(0, r["lines"] - 100)
            events = []
            async with client.stream(
                "GET",
                f"{API}/{r['entity']}/{r['project']}/stream",
                params={"runs": f"{r['id']}:{since}"},
            ) as s:
                event = None
                async for line in s.aiter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: ") and event == "history":
                        events.append(line[6:])
                        break
                    elif line.startswith("data: ") and event == "hello" and r["lines"] == 0:
                        break
            (dest / f"{r['pk']}.sse.json").write_text("\n".join(events))
            print(f"  run {r['pk']} ({r['lines']} lines)", flush=True)
        for label in ("largest", "wide"):
            p = t["projects"][label]
            await clear(p["page_pks"])
            resp = await client.get(
                f"{API}/{p['entity']}/{p['name']}/workspace",
                params={
                    "sort": "-created_at",
                    "offset": 0,
                    "limit": 50,
                    "system": "true",
                    "system_curves": "true",
                },
            )
            (dest / f"workspace.{label}.flk2").write_bytes(resp.content)
    await clear.close()
    print(f"saved to {dest}")


def same_series(a: dict[str, Any], b: dict[str, Any]) -> tuple[bool, str]:
    if set(a) != set(b):
        return False, f"keys differ: {sorted(set(a) ^ set(b))[:5]}"
    for key in a:
        for field in set(a[key]) | set(b[key]):
            va = np.asarray(a[key].get(field, []), dtype=float)
            vb = np.asarray(b[key].get(field, []), dtype=float)
            if va.shape != vb.shape:
                return False, f"{key}.{field}: {va.shape} vs {vb.shape}"
            if not np.array_equal(va, vb, equal_nan=True):
                bad = np.flatnonzero(~((va == vb) | (np.isnan(va) & np.isnan(vb))))
                return (
                    False,
                    f"{key}.{field}: {len(bad)} values differ, first at {bad[0]}: {va[bad[0]]!r} vs {vb[bad[0]]!r}",
                )
    return True, ""


def parity_compare(args: argparse.Namespace) -> None:
    ref, *others = args.arms
    rdir = ROOT / "parity" / ref
    files = sorted(p.name for p in rdir.iterdir())
    totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for other in others:
        odir = ROOT / "parity" / other
        for name in files:
            kind = name.split(".", 1)[1]
            a, b = (
                (rdir / name).read_bytes(),
                (odir / name).read_bytes() if (odir / name).exists() else b"",
            )
            if kind.endswith("flk2"):
                try:
                    ha, ba = flk2(a)
                    hb, bb = flk2(b)
                    ok = ha == hb and ba == bb
                    why = (
                        ""
                        if ok
                        else (
                            "header differs: "
                            + ",".join(k for k in set(ha) | set(hb) if ha.get(k) != hb.get(k))
                            if ha != hb
                            else f"curve bytes differ ({len(ba)} vs {len(bb)})"
                        )
                    )
                except AssertionError as exc:
                    ok, why = False, f"not FLK2: {str(exc)[:80]}"
            elif kind == "sse.json":
                ea = [orjson.loads(x) for x in a.decode().splitlines() if x]
                eb = [orjson.loads(x) for x in b.decode().splitlines() if x]
                ok = ea == eb
                if not ok and ea and eb:
                    ok, why = same_series(ea[0].get("series", {}), eb[0].get("series", {}))
                else:
                    why = "" if ok else "events differ"
            else:
                try:
                    ja, jb = orjson.loads(a), orjson.loads(b)
                    ok, why = same_series(ja["series"], jb["series"])
                except orjson.JSONDecodeError:
                    ok, why = a == b, f"non-JSON: {a[:40]!r} vs {b[:40]!r}"
            totals[f"{ref} vs {other}"][f"{kind} {'same' if ok else 'DIFF'}"] += 1
            if not ok:
                print(f"{ref} vs {other} {name}: {why}")
    print(json.dumps(totals, indent=1))


# ---------------------------------------------------------------------------- report


def report(args: argparse.Namespace) -> None:
    records = []
    for path in args.results:
        with open(path) as f:
            records += [json.loads(line) for line in f if line.strip()]
    groups: dict[tuple[str, str, str], dict[str, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )
    arms: list[str] = []
    for r in records:
        if r.get("phase") in ("ingest_summary",) or r.get("cat") == "healthz":
            continue
        if r["arm"] not in arms:
            arms.append(r["arm"])
        groups[(r["mode"], r["phase"], r["cat"])][r["arm"]].append(r["ms"])
    arms = args.arms or arms
    for mode, phase in sorted({(m, p) for m, p, _ in groups}):
        print(f"\n#### {mode} / {phase}: p50 / p95 ms (n)\n")
        print("| request | " + " | ".join(arms) + " |")
        print("| --- | " + " | ".join("---:" for _ in arms) + " |")
        for (m, p, cat), by_arm in sorted(groups.items()):
            if (m, p) != (mode, phase):
                continue
            cells = []
            for arm in arms:
                v = by_arm.get(arm)
                cells.append(f"{pct(v, 50):,.0f} / {pct(v, 95):,.0f} ({len(v)})" if v else "–")
            print(f"| {cat} | " + " | ".join(cells) + " |")
    health = [r for r in records if r.get("cat") == "healthz"]
    if health:
        print("\n#### healthz during concurrency\n")
        for r in health:
            print(
                f"- {r['arm']} {r['mode']}: max {r['ms']} ms, p99 {r['p99']} ms, {r['probes']} probes, {r['stalls']} stall reports, {r.get('errors', '?')} API errors, {r.get('non_200', '?')} non-200 of {r.get('loads', '?')} loads"
            )
    for r in records:
        if r.get("phase") == "ingest_summary":
            print(
                f"\n- ingest {r['arm']} {r['cat']}: p50 {r['p50']} p95 {r['p95']} p99 {r['p99']} ms; "
                f"WAL {r['during_writes']['wal_bytes'] / 2**20:.0f} MiB during writes, "
                f"{r['including_compaction']['wal_bytes'] / 2**20:.0f} MiB incl. compaction; rows {r['including_compaction']['rows']}"
            )


# ---------------------------------------------------------------------------- main


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser, api: bool = True) -> None:
        p.add_argument("--arm", required=True)
        p.add_argument("--db-port", type=int, required=True)
        if api:
            p.add_argument("--api-port", type=int, required=True)

    p = sub.add_parser("prepare")
    common(p, api=False)
    p.add_argument("--curve-storage", choices=["active", "paused"])
    p = sub.add_parser("drain")
    common(p, api=False)
    p.add_argument("--quiet", type=float, default=15)
    p = sub.add_parser("targets")
    common(p, api=False)
    p.add_argument("--out", default=str(ROOT / "targets.json"))
    p.add_argument("--seed", type=int, default=20261219)
    p.add_argument("--longest", type=int, default=3)
    p.add_argument("--typical", type=int, default=5)
    p.add_argument("--parity", type=int, default=40)
    p = sub.add_parser("reads")
    common(p)
    p.add_argument("--src", required=True)
    p.add_argument("--targets", default=str(ROOT / "targets.json"))
    p.add_argument("--mode", choices=["prod", "nocache"], required=True)
    p.add_argument("--cold-rounds", type=int, default=3)
    p.add_argument("--warm-reps", type=int, default=10)
    p.add_argument("--only", nargs="*")
    p.add_argument("--api-env", nargs="*", default=[])
    p.add_argument("--out", required=True)
    p = sub.add_parser("concurrency")
    common(p)
    p.add_argument("--targets", default=str(ROOT / "targets.json"))
    p.add_argument("--mode", choices=["prod", "nocache"], required=True)
    p.add_argument("--viewers", type=int, default=8)
    p.add_argument("--seconds", type=float, default=90)
    p.add_argument("--out", required=True)
    p = sub.add_parser("ingest")
    common(p)
    p.add_argument("--targets", default=str(ROOT / "targets.json"))
    p.add_argument("--runs", type=int, default=32)
    p.add_argument("--lines", type=int, default=15)
    p.add_argument("--metrics", type=int, default=200)
    p.add_argument("--interval", type=float, default=15)
    p.add_argument("--requests", type=int, default=40)
    p.add_argument("--out", required=True)
    p = sub.add_parser("sizes")
    common(p, api=False)
    p.add_argument("--label", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("parity-dump")
    common(p)
    p.add_argument("--targets", default=str(ROOT / "targets.json"))
    p = sub.add_parser("parity-compare")
    p.add_argument("arms", nargs="+")
    p = sub.add_parser("report")
    p.add_argument("results", nargs="+")
    p.add_argument("--arms", nargs="*")
    args = parser.parse_args()
    fn = {
        "prepare": prepare,
        "drain": drain,
        "targets": targets,
        "reads": reads,
        "concurrency": concurrency,
        "ingest": ingest,
        "sizes": sizes,
        "parity-dump": parity_dump,
        "parity-compare": parity_compare,
        "report": report,
    }[args.command]
    result = fn(args)
    if asyncio.iscoroutine(result):
        asyncio.run(result)


if __name__ == "__main__":
    main()
