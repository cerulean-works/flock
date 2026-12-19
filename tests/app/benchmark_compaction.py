"""Write amplification of curve compaction: how many points compaction writes into
``series_chunks`` for each point logged, for runs that log many metrics in small requests, as
most of prod's runs do (design 044, D292). Run with python -m tests.app.benchmark_compaction.

Each run logs ``--metrics`` metrics on every line, ``--lines`` lines per file_stream request,
then finishes. After every request the benchmark compacts what is due, as a worker that keeps
up would. A trigger in the throwaway database adds up the points of every row written to
``series_chunks``. Then it times full reads of the first run's curves through the API (the
median of ``--reads`` after 5 warm-up reads, cache warm), stops the server so every
connection reports its row counts, and measures the table after a ``VACUUM``.

Set ``FLOCK_BENCH_DATA`` to keep the database's files off the root disk."""

import argparse
import asyncio
import json
import statistics
import tempfile
import time
from contextlib import closing
from pathlib import Path

import asyncpg

from tests.app.benchmark_series import database
from tests.app.conftest import FlockServer
from tests.app.test_compaction import LOG_WRITES

WAL = "SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')::bigint"
STATS = """
    SELECT (SELECT coalesce(sum(points), 0) FROM chunk_writes)::bigint AS points_written,
           n_tup_ins + n_tup_upd AS rows_written, n_tup_del AS rows_deleted,
           pg_total_relation_size('series_chunks') AS bytes,
           pg_relation_size('series_chunks_pkey') AS pkey_bytes,
           (SELECT count(*) FROM series_chunks) AS chunks,
           (SELECT max(c) FROM (SELECT count(*) AS c FROM series_chunks
                                GROUP BY run_pk, stream, key) per_series) AS most_chunks
    FROM pg_stat_user_tables WHERE relname = 'series_chunks'
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--metrics", type=int, default=200)
    parser.add_argument("--lines", type=int, default=2, help="lines per request")
    parser.add_argument("--requests", type=int, default=3000, help="requests per run")
    parser.add_argument("--reads", type=int, default=30, help="timed reads of each kind")
    parser.add_argument("--label", default="", help="recorded with the result")
    parser.add_argument("--output", type=Path, required=True, help="append a JSON line")
    args = parser.parse_args()

    with database() as dsn, tempfile.TemporaryDirectory() as directory:

        async def prepare() -> None:
            conn = await asyncpg.connect(dsn)
            try:
                await conn.execute(LOG_WRITES)
            finally:
                await conn.close()

        asyncio.run(prepare())
        server = FlockServer(dsn, Path(directory))
        store = server.store

        async def compact() -> None:
            while await store.compact():
                pass

        try:
            names = [f"run{i}" for i in range(args.runs)]
            wal = server.call(store.db.fetchval(WAL))
            started = time.perf_counter()
            with closing(server.client()) as api:
                for name in names:
                    api.create_run("bench", name)
                for request in range(args.requests):
                    first = request * args.lines
                    rows = [
                        {"_step": line, **{f"m{k}": (line * 31 + k) % 997 / 7 for k in range(args.metrics)}}
                        for line in range(first, first + args.lines)
                    ]  # fmt: skip
                    for name in names:
                        last = request == args.requests - 1
                        api.stream("bench", name, rows, offset=first, complete=0 if last else None)
                        server.call(compact())
                server.call(compact())
                elapsed = time.perf_counter() - started
                history = api.run_history("bench", names[0], keys="m0", max_points=0)["m0"]
                assert history["x"] == list(range(args.requests * args.lines))
                reads = {
                    "read_1_metric_ms": "m0",
                    "read_20_metrics_ms": ",".join(f"m{k}" for k in range(min(20, args.metrics))),
                }
                timings = {}
                for label, keys in reads.items():
                    times = []
                    for i in range(5 + args.reads):
                        t = time.perf_counter()
                        api.run_history("bench", names[0], keys=keys, max_points=0)
                        if i >= 5:
                            times.append((time.perf_counter() - t) * 1000)
                    timings[label] = round(statistics.median(times), 1)
        finally:
            server.stop()

        async def measure() -> dict:
            conn = await asyncpg.connect(dsn)
            try:
                # The server's connections have closed and reported their row counts.
                written = await conn.fetchval(WAL) - wal  # before VACUUM's own WAL
                await conn.execute("VACUUM series_chunks")
                return {**dict(await conn.fetchrow(STATS)), "wal": written}
            finally:
                await conn.close()

        stats = asyncio.run(measure())
        logged = args.runs * args.requests * args.lines * (args.metrics + 1)
        result = {
            "label": args.label,
            **{k: getattr(args, k) for k in ("runs", "metrics", "lines", "requests")},
            "points_logged": logged,
            **stats,
            "write_amplification": round(stats["points_written"] / logged, 2),
            "rows_deleted_per_request": round(
                stats["rows_deleted"] / (args.runs * args.requests), 1
            ),
            "elapsed_s": round(elapsed, 1),
            **timings,
        }
        with args.output.open("a") as file:
            file.write(json.dumps(result) + "\n")
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
