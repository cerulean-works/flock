"""Local end-to-end comparison of Flock's curve layouts. Run with python -m tests.app.benchmark_series."""

import argparse
import asyncio
import json
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import asyncpg
import orjson

from app.api.src.db.migrate import Migrations
from tests.app.conftest import Client, EventStream, FlockServer

IMAGE = "timescale/timescaledb:2.32.1-pg18@sha256:70e6526ad8e31e3f4833f2c5863b50b92d7a6bee4d432ad1f660e2c6dd956d94"
BASE = "/api/v1/projects/flock/bench"
BATCH = 50
READ_REPEATS = 5


@contextmanager
def database(layout: str) -> Generator[str]:
    """A fresh volume per workload. PostgreSQL durability stays enabled on every arm."""
    cid = subprocess.check_output(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--cpus=4",
            "--memory=4g",
            "--shm-size=256m",
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD=bench",
            IMAGE,
            "-c",
            "shared_buffers=256MB",
            "-c",
            "work_mem=32MB",
            "-c",
            "jit=off",
            "-c",
            "timescaledb.telemetry_level=off",
        ],
        text=True,
    ).strip()
    try:
        address = subprocess.check_output(["docker", "port", cid, "5432/tcp"], text=True).strip()
        dsn = f"postgresql://postgres:bench@{address}/postgres"

        async def prepare() -> None:
            for _ in range(120):
                try:
                    conn = await asyncpg.connect(dsn, timeout=2)
                    break
                except OSError, asyncpg.PostgresError:
                    await asyncio.sleep(0.5)
            else:
                raise RuntimeError("database did not start")
            try:
                await Migrations().apply(dsn)
                if layout != "chunks":
                    from app.api.src.core.metric_points import install

                    await install(
                        conn,
                        hypertable=layout in ("timescale", "timescale_native"),
                        rollups=layout == "timescale_native",
                    )
            finally:
                await conn.close()

        asyncio.run(prepare())
        yield dsn
    finally:
        subprocess.run(["docker", "stop", cid], check=True, stdout=subprocess.DEVNULL)


def payload(first: int, count: int, profile: str) -> dict:
    # Deterministic values and sparse validation samples, including across batch boundaries.
    history, events = [], []
    for line in range(first, first + count):
        row = {
            "_step": line * 2,
            "_runtime": line * 0.5,
            "_timestamp": 1.8e9 + line * 0.5,
            "loss": (line % 127) / 127,
        }
        if profile == "irregular":
            row["_step"] = 2 * (line - int(line > 0 and line % 17 == 0))
            runtime = line * 0.5 + (line % 11) * 0.02
            row["_runtime"] = runtime
            row["_timestamp"] = 1.8e9 + runtime
            noise = ((line * 2654435761) & 0xFFFFFFFF) / 2**32
            row["loss"] = 1 / (1 + line / 10000) + 0.05 * noise + (5 if line % 4093 == 0 else 0)
        if line % 97 == 0:
            row["val_loss"] = (line % 31) / 31
        history.append(orjson.dumps(row).decode())
        if line % 50 == 0:
            events.append(
                orjson.dumps(
                    {
                        "_runtime": line * 0.5,
                        "_timestamp": 1.8e9 + line * 0.5,
                        "system.gpu.0.gpu": line % 101,
                    }
                ).decode()
            )
    return {
        "files": {
            "wandb-history.jsonl": {"offset": first, "content": history},
            "wandb-events.jsonl": {"offset": (first + 49) // 50, "content": events},
        }
    }


def send(client: Client, run: str, first: int, count: int, profile: str) -> float:
    body = payload(first, count, profile)
    start = time.perf_counter()
    response = client.file_stream("flock", "bench", run, body)
    assert response.status == 200, response.body
    return (time.perf_counter() - start) * 1000


def percentiles(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {f"p{p}": round(ordered[round((len(ordered) - 1) * p / 100)], 3) for p in (50, 95, 99)}


def workspace(api: Client, names: list[str], curves: bool = False) -> None:
    if curves:
        result = api.get(BASE + "/workspace/curves", runs=",".join(names), system="true")
    else:
        result = api.get(BASE + "/workspace", inline=20)
    assert result.status == 200 and result.body.startswith(b"FLK2"), result.body[:200]


def history(api: Client, run: str, cap: int) -> None:
    response = api.get(BASE + "/history", runs=run, keys="loss", max_points=cap)
    assert response.status == 200, response.body[:200]
    curve = response.json()["runs"][0]["series"]["loss"]
    assert len(curve["x"]) == len(curve["y"]) and curve["x"]
    if cap:
        assert len(curve["x"]) <= cap


def replay(api: Client, run: str, cursor: int) -> None:
    with closing(EventStream(api, BASE + f"/stream?runs={run}:{cursor}")) as stream:
        event = stream.next_of("history")
        assert event["series"]["loss"]["rows"] == list(range(cursor, cursor + 100))


def stats(server: FlockServer, layout: str) -> dict[str, int]:
    size = {
        "chunks": "pg_total_relation_size('series_chunks')",
        "points": "pg_total_relation_size('metric_points')",
        "timescale": "hypertable_size('metric_points')",
        "timescale_native": """hypertable_size('metric_points') + pg_total_relation_size('metric_rollup_progress')
            + pg_total_relation_size('metric_rollup_retired') +
            (SELECT hypertable_size(format('%I.%I', materialization_hypertable_schema,
                materialization_hypertable_name)::regclass) FROM timescaledb_information.continuous_aggregates
             WHERE view_name='metric_blocks')""",
    }[layout]
    return dict(
        server.call(
            server.store.db.fetchrow(
                "SELECT pg_database_size(current_database()) AS bytes, "
                f"{size} + pg_total_relation_size('run_metrics') AS series_bytes, "
                "pg_wal_lsn_diff(pg_current_wal_insert_lsn(),'0/0')::bigint AS wal, "
                "(SELECT coalesce(sum(n_tup_del),0)::bigint FROM pg_stat_user_tables "
                " WHERE relname='series_chunks') AS compacted_rows"
            )
        )
    )


def measure(
    server: FlockServer, layout: str, names: list[str], first: int, batches: int, profile: str
) -> dict[str, Any]:
    stop = threading.Event()
    health, failures = [], []
    before = stats(server, layout)

    def monitor() -> None:
        with closing(server.client()) as client:
            while not stop.is_set():
                t = time.perf_counter()
                try:
                    response = client.get("/healthz")
                    if response.status != 200:
                        failures.append(response.status)
                except OSError as exc:
                    failures.append(str(exc))
                health.append((time.perf_counter() - t) * 1000)
                stop.wait(0.1)

    def writer(
        run: str, offset: int, n: int, start: threading.Barrier
    ) -> tuple[list[float], float]:
        with closing(server.client()) as client:
            start.wait()
            times = [send(client, run, offset + i * BATCH, BATCH, profile) for i in range(n)]
            return times, time.perf_counter()

    # Start each read together with a fixed burst on every active run. Long reads may
    # outlast the burst. Exclude that idle time from the writers' sustained throughput.
    read_times, times, elapsed = {}, [], 0.0
    with ThreadPoolExecutor(max_workers=len(names) + 1) as pool, closing(server.client()) as reader:
        monitoring = pool.submit(monitor)
        try:

            def burst(
                offset: int, n: int, read: Callable[[], None] | None = None
            ) -> tuple[list[float], float, float]:
                barrier = threading.Barrier(len(names) + 1, timeout=30)
                jobs = [pool.submit(writer, run, offset, n, barrier) for run in names]
                barrier.wait()
                begin = time.perf_counter()
                if read is not None:
                    read()
                read_ms = (time.perf_counter() - begin) * 1000
                results = [job.result() for job in jobs]
                samples = [latency for batch, _ in results for latency in batch]
                return samples, max(end for _, end in results) - begin, read_ms

            steady_times, steady_elapsed, _ = burst(first, batches)
            drain_start = time.perf_counter()
            server.call(server.store.flush())
            steady_drain = time.perf_counter() - drain_start
            steady_end = stats(server, layout)
            operations = [
                ("workspace_ms", lambda: workspace(reader, names)),
                ("curves_ms", lambda: workspace(reader, names, curves=True)),
                ("history_500_ms", lambda: history(reader, names[0], 500)),
                ("history_full_ms", lambda: history(reader, names[0], 0)),
            ] * READ_REPEATS
            offset = first + batches * BATCH
            for index, (metric, read) in enumerate(operations):
                n = batches // len(operations) + int(index < batches % len(operations))
                latencies, seconds, read_ms = burst(offset, n, read)
                times.extend(latencies)
                elapsed += seconds
                read_times.setdefault(metric, []).append(round(read_ms, 2))
                offset += n * BATCH
            for _ in range(READ_REPEATS):
                t = time.perf_counter()
                replay(reader, names[0], offset - 100)
                read_times.setdefault("replay_ms", []).append(
                    round((time.perf_counter() - t) * 1000, 2)
                )
        finally:
            stop.set()
            monitoring.result()
    rows = batches * BATCH

    def points(offset: int) -> int:
        sparse = (offset + rows + 96) // 97 - (offset + 96) // 97
        return len(names) * (4 * rows + sparse + 3 * batches)

    drain_start = time.perf_counter()
    server.call(server.store.flush())
    mixed_drain = time.perf_counter() - drain_start
    after = stats(server, layout)
    return {
        **read_times,
        "steady_points_per_s": round(points(first) / steady_elapsed),
        "steady_with_drain_points_per_s": round(points(first) / (steady_elapsed + steady_drain)),
        "steady_drain_ms": round(steady_drain * 1000, 2),
        "steady_write_ms": percentiles(steady_times),
        "steady_wal_bytes": steady_end["wal"] - before["wal"],
        "mixed_points_per_s": round(points(first + rows) / elapsed),
        "mixed_drain_ms": round(mixed_drain * 1000, 2),
        "write_ms": percentiles(times),
        "health_max_ms": round(max(health), 2),
        "health_errors": failures,
        "mixed_wal_bytes": after["wal"] - steady_end["wal"],
        "db_bytes": after["bytes"],
        "series_bytes": after["series_bytes"],
        "chunk_rows_deleted": after["compacted_rows"] - before["compacted_rows"],
    }


def run(
    layout: str, count: int, rows: int, rounds: int, batches: int, output: Path, profile: str
) -> None:
    def record(row: dict[str, Any]) -> None:
        emit(output, {"layout": layout, "runs": count, "profile": profile, **row})

    with database(layout) as dsn, tempfile.TemporaryDirectory() as directory:
        server = FlockServer(dsn, Path(directory), timescale_rollups=True)
        names = [f"run{i}" for i in range(count)]
        try:
            with closing(server.client()) as api:
                for name in names:
                    api.create_run("bench", name)

            def seed(name: str) -> None:
                with closing(server.client()) as api:
                    for first in range(0, rows, 5000):
                        send(api, name, first, min(5000, rows - first), profile)

            seed_start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=count) as pool:
                list(pool.map(seed, names))
            server.call(server.store.flush())
            server.call(server.store.db.execute("ANALYZE"))
            seed_elapsed = time.perf_counter() - seed_start
            for trial in range(rounds):
                result = measure(
                    server, layout, names, rows + 2 * trial * batches * BATCH, batches, profile
                )
                record(
                    {
                        "seed_lines_per_run": rows,
                        "round": trial + 1,
                        "batches_per_run": batches,
                        "seed_and_prepare_s": round(seed_elapsed, 2),
                        **result,
                    },
                )
            with closing(server.client()) as api:
                for name in names:
                    api.stream("bench", name, complete=0)
                server.call(server.store.flush())
                cold, warm, persisted = [], [], []
                for _ in range(rounds):
                    # In this disposable DB, evict both application caches, then only the LRU.
                    server.call(server.store.db.execute("DELETE FROM series_samples"))
                    server.store.sampled = type(server.store.sampled)()
                    for timing in (cold, warm, persisted):
                        t = time.perf_counter()
                        workspace(api, names)
                        timing.append(round((time.perf_counter() - t) * 1000, 2))
                        server.call(server.store.flush())
                        if timing is warm:
                            server.store.sampled = type(server.store.sampled)()
                record(
                    {
                        "finished_cold_ms": cold,
                        "finished_warm_ms": warm,
                        "finished_persisted_ms": persisted,
                    },
                )
            stop = rows + 2 * rounds * batches * BATCH
            if layout == "chunks":
                sql = "SELECT n,data FROM series_chunks WHERE run_pk=1 AND stream='history' AND key='loss'"
            else:
                sql = (
                    "SELECT line,value FROM metric_points WHERE series_id=(SELECT series_id FROM "
                    "run_metrics WHERE run_pk=1 AND stream='history' AND key='loss') "
                    f"AND line >= {stop - 100} AND line < {stop} ORDER BY line"
                )
            explain = server.call(server.store.db.fetch("EXPLAIN (ANALYZE, BUFFERS) " + sql))
            record({"replay_plan": [r[0] for r in explain]})
            if layout == "timescale_native":
                from app.api.src.core.metric_rollups import READ, WIDTH

                plan = server.call(
                    server.store.db.fetch(
                        "EXPLAIN (ANALYZE, BUFFERS) " + READ,
                        list(range(1, count + 1)),
                        [stop] * count,
                        "history",
                        ["loss", "val_loss", "_step", "_runtime", "_timestamp"],
                        WIDTH,
                    )
                )
                detail = server.call(
                    server.store.db.fetchrow("""
                    SELECT (SELECT count(*) FROM metric_blocks) AS blocks,
                           (SELECT count(*) FROM timescaledb_information.chunks
                            WHERE hypertable_name='metric_points' AND is_compressed) AS columnstore_chunks,
                           (SELECT min(stop) FROM metric_rollup_progress WHERE stream='history') AS history_frontier
                    """)
                )
                # After timings and plans, verify that deleting one large run also removes
                # its compressed segments and persisted aggregate blocks.
                ids = [
                    r[0]
                    for r in server.call(
                        server.store.db.fetch("SELECT series_id FROM run_metrics WHERE run_pk=1")
                    )
                ]
                purge_start = time.perf_counter()
                with closing(server.client()) as api:
                    response = api.delete(BASE + "/runs/" + names[0])
                    assert response.status in (200, 204), response.body
                server.call(server.store.flush())
                for relation in ("metric_blocks", "metric_points"):
                    assert not server.call(
                        server.store.db.fetchval(
                            f"SELECT EXISTS (SELECT FROM {relation} WHERE series_id=ANY($1))", ids
                        )
                    )
                record(
                    {
                        "rollup_read_plan": [r[0] for r in plan],
                        "verified_purge_s": round(time.perf_counter() - purge_start, 2),
                        **dict(detail),
                    },
                )
            elif layout != "chunks":
                from app.api.src.core.metric_points import SAMPLE

                plan = server.call(
                    server.store.db.fetch(
                        "EXPLAIN (ANALYZE, BUFFERS) " + SAMPLE,
                        1,
                        "history",
                        "loss",
                        "_step",
                        500,
                        stop,
                    )
                )
                record({"sample_plan": [r[0] for r in plan]})
        finally:
            server.stop()


def emit(path: Path, row: dict[str, Any]) -> None:
    with path.open("a") as file:
        file.write(json.dumps(row) + "\n")
    if not any(k.endswith("_plan") for k in row):
        print(json.dumps(row), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--layouts",
        nargs="+",
        choices=("chunks", "points", "timescale", "timescale_native"),
        default=["chunks", "points", "timescale", "timescale_native"],
    )
    parser.add_argument("--profile", choices=("regular", "irregular"), default="regular")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--batches", type=int, default=128)
    parser.add_argument("--long", type=int, default=1_000_000)
    parser.add_argument("--parallel", type=int, default=100_000)
    parser.add_argument(
        "--output", type=Path, required=True, help="append results in JSON Lines format"
    )
    args = parser.parse_args()
    if min(args.long, args.parallel) < 100 or args.rounds < 1 or args.batches < 4 * READ_REPEATS:
        parser.error("need at least 100 seed rows and one measured round and twenty batches")
    for layout in args.layouts:
        for count, rows in [(1, args.long), (8, args.parallel)]:
            run(layout, count, rows, args.rounds, args.batches, args.output, args.profile)


if __name__ == "__main__":
    main()
