import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import asyncpg
import numpy as np
import pytest

from app.api.scripts.seed_demo import simulate
from app.api.src.core import metric_points
from app.api.src.core.store import ImportedRun
from tests.app.conftest import EventStream, Flocks, FlockServer, Postgres


@pytest.fixture(params=["points", "timescale", "timescale_native"])
def point_database(request: pytest.FixtureRequest, postgres: Postgres) -> str:
    url = postgres.create()

    async def prepare() -> None:
        conn = await asyncpg.connect(url)
        try:
            hyper = request.param in ("timescale", "timescale_native")
            if hyper and not await conn.fetchval(
                "SELECT EXISTS (SELECT FROM pg_available_extensions WHERE name='timescaledb')"
            ):
                pytest.skip("TimescaleDB image needed for the hypertable arm")
            await metric_points.install(
                conn, hypertable=hyper, rollups=request.param == "timescale_native"
            )
        finally:
            await conn.close()

    asyncio.run(prepare())
    return url


@pytest.fixture
def point_server(point_database: str, make_flock: Flocks) -> FlockServer:
    return make_flock(database_url=point_database)


def test_curves_match_chunks_across_a_partition(
    point_server: FlockServer, make_flock: Flocks
) -> None:
    ordinary = make_flock()
    offset = 65_520
    rows = []
    for i in range(141):
        row = {"_step": i // 2, "_runtime": i * 0.7, "loss": np.nan if i % 7 == 0 else i / 5}
        if i % 3:
            row["tokens"] = i * 11
        if i % 5:
            row["val"] = np.inf if i == 11 else -i
        if i % 17 == 0:
            del row["_step"]
        rows.append(row)
    results = []
    for server in [ordinary, point_server]:
        with closing(server.client()) as client:
            client.create_run("p", "r")
            client.stream("p", "r", rows[:80], offset=offset)
            # The overlap is acknowledged and the original plotted value survives.
            client.stream(
                "p",
                "r",
                [{"_step": -9, "loss": -99}, *rows[80:]],
                offset=offset + 79,
                events=[
                    {"_runtime": i * 0.25, "_timestamp": 1.8e9 + i, "gpu": i % 5} for i in range(80)
                ],
                complete=0,
            )
            assert (
                server.call(
                    server.store.db.fetchval(
                        "SELECT data::jsonb->>'loss' FROM history WHERE line=$1", offset + 79
                    )
                )
                == "-99"
            )
            assert -99 not in client.run_history("p", "r", keys="loss")["loss"]["y"]
            snap = client.workspace(max_points=32, system="true")
            results.append(
                (
                    snap,
                    client.run_history("p", "r", keys="val", x="tokens", max_points=18),
                    client.run_history("p", "r", keys="loss"),
                )
            )
            server.call(server.store.flush())
            client.stream("p", "r", [{"_step": 180, "loss": 10}], offset=offset + len(rows))
            assert client.run_history("p", "r", keys="loss")["loss"]["x"][-1] == 180
    for field in ("curves", "envelopes", "mappings", "metric_runs"):
        np.testing.assert_equal(results[0][0][field], results[1][0][field])
    assert results[0][1:] == results[1][1:]
    other = make_flock(reuse=point_server)
    with (
        closing(other.client()) as client,
        closing(
            EventStream(client, f"/api/v1/projects/flock/p/stream?runs=r:{offset + len(rows)}")
        ) as stream,
    ):
        assert stream.next_of("history")["series"]["loss"]["y"] == [10]
        with closing(point_server.client()) as writer:
            writer.stream("p", "r", [{"_step": 181, "loss": 20}], offset=offset + len(rows) + 1)
        assert stream.next_of("history")["series"]["loss"]["x"] == [181]


def test_concurrent_chunk_creation_import_and_purge(point_server: FlockServer) -> None:
    server = point_server
    store = server.store

    def write(i: int) -> None:
        with closing(server.client()) as client:
            client.create_run("p", f"run{i}")
            client.stream("p", f"run{i}", [{"_step": 1, "val": i}], offset=65_536)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(8)))
    project = server.call(store.project("flock", "p"))
    now = time.time()
    data = ImportedRun(
        "import",
        None,
        "finished",
        now,
        now,
        history=['{"_step":10,"loss":3}'],
        events=['{"_runtime":1,"gpu":9}'],
    )
    assert server.call(store.import_run(project, data)) is not None
    assert server.call(store.import_run(project, data)) is None
    with closing(server.client()) as client:
        assert client.run_history("p", "import", keys="loss")["loss"] == {"x": [10], "y": [3]}
        assert client.run_history("p", "import", stream="system", keys="gpu")["gpu"]["y"] == [9]
        assert client.delete("/api/v1/projects/flock/p/runs/import").status in (200, 204)
    server.call(store.flush())
    assert server.call(store.db.fetchval("SELECT count(*) FROM metric_points")) == 16
    assert server.call(store.db.fetchval("SELECT count(*) FROM series_chunks")) == 0


def test_failed_append_rolls_back_new_series_and_retries_once(point_server: FlockServer) -> None:
    server = point_server
    store = server.store
    with closing(server.client()) as api:
        api.create_run("p", "r")
        server.call(store.db.execute("ALTER TABLE history ADD CHECK (data <> 'reject')"))
        rows = ['{"_step":1,"loss":2}', "reject"]
        payload = {"files": {"wandb-history.jsonl": {"offset": 0, "content": rows}}}
        with pytest.raises(asyncpg.CheckViolationError):
            server.call(store.file_stream("flock", "p", "r", payload))
        assert server.call(store.db.fetchval("SELECT count(*) FROM metric_points")) == 0
        assert server.call(store.db.fetchval("SELECT count(*) FROM run_metrics")) == 0
        assert server.call(store.db.fetchval("SELECT history_line_count FROM runs")) == 0
        rows[-1] = '{"_step":2,"loss":3}'
        for _ in range(2):
            server.call(store.file_stream("flock", "p", "r", payload))
        assert api.run_history("p", "r", keys="loss")["loss"] == {"x": [1, 2], "y": [2, 3]}


def test_demo_seed_and_reset(point_database: str) -> None:
    async def check() -> None:
        conn = await asyncpg.connect(point_database)
        try:
            for reset in (False, True):
                stats = await simulate(
                    point_database, scale=0.001, seed=9, reset=reset, log=lambda _: None
                )
                assert (
                    await conn.fetchval("SELECT count(*) FROM metric_points") == stats["points"] > 0
                )
                assert await conn.fetchval("SELECT count(*) FROM series_chunks") == 0
        finally:
            await conn.close()

    asyncio.run(check())


def test_history_can_plot_against_a_known_empty_axis(point_server: FlockServer) -> None:
    with closing(point_server.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": 0, "loss": 2}])
        # Seeding a sparse metric may register its key before it has any samples.
        point_server.call(
            point_server.store.db.execute(
                "INSERT INTO run_metrics (run_pk, stream, key) "
                "SELECT pk, 'history', 'tokens' FROM runs WHERE name='r'"
            )
        )
        assert api.run_history("p", "r", keys="loss", x="tokens") == {"loss": {"x": [], "y": []}}
        assert api.run_history("p", "r", keys="loss", x="unknown") == {}


@pytest.mark.parametrize("point_database", ["timescale_native"], indirect=True)
def test_materialized_blocks_live_edges_and_late_run(
    point_server: FlockServer, make_flock: Flocks
) -> None:
    native = point_server
    ordinary = make_flock()
    rows = [
        {
            "_step": i * 2,
            "_runtime": i / 4,
            "_timestamp": 1.8e9 + i / 4,
            "loss": (1e12 if i in (255, 256, 8401) else np.nan if i % 7 == 0 else -float(i % 97)),
            **({"val": i % 11} if i % 13 == 0 else {}),
        }
        for i in range(16421)
    ]
    offset = 70_000
    with closing(native.client()) as a, closing(ordinary.client()) as b:
        for server, client in [(native, a), (ordinary, b)]:
            client.create_run("p", "first")
            client.stream("p", "first", rows)
            client.stream("p", "first", [{"_step": offset, "loss": -1e13}], offset=offset)
            server.call(server.store.flush())
        assert native.call(native.store.db.fetchval("SELECT count(*) FROM metric_blocks")) > 0
        assert (
            native.call(
                native.store.db.fetchval("""
            SELECT count(*) FROM timescaledb_information.chunks
            WHERE hypertable_name='metric_points' AND is_compressed
        """)
            )
            == 1
        )

        def same() -> None:
            left, right = a.workspace(max_points=32), b.workspace(max_points=32)
            for field in ("curves", "mappings", "envelopes", "metric_runs"):
                np.testing.assert_equal(left[field], right[field])
            assert a.run_history("p", "first", keys="loss", max_points=0) == b.run_history(
                "p", "first", keys="loss", max_points=0
            )
            sampled = a.run_history("p", "first", keys="loss", max_points=100)
            assert sampled == b.run_history("p", "first", keys="loss", max_points=100)
            assert max(sampled["loss"]["hi"]) == 1e12  # spikes between sampled points (D248)
            assert min(sampled["loss"]["lo"]) == -1e13

        same()
        for client in [a, b]:
            client.create_run("p", "late")
            # This stream starts inside a partition already compressed and materialized
            # for first. A late write must be visible before and after a refresh.
            client.stream("p", "late", rows[:4102])
        same()
        before = a.run_history("p", "late", keys="val")
        assert before == b.run_history("p", "late", keys="val")
        native.call(native.store.flush())
        assert a.run_history("p", "late", keys="val") == before
        same()
        retired = native.call(
            native.store.db.fetch(
                "SELECT series_id FROM run_metrics JOIN runs ON runs.pk=run_metrics.run_pk WHERE runs.name='first'"
            )
        )
        a.stream("p", "first", complete=0)
        assert a.delete("/api/v1/projects/flock/p/runs/first").status in (200, 204)
        native.call(native.store.flush())
        ids = [r[0] for r in retired]
        for table in ("metric_points", "metric_blocks"):
            assert not native.call(
                native.store.db.fetchval(
                    f"SELECT EXISTS (SELECT FROM {table} WHERE series_id=ANY($1))", ids
                )
            )
        assert a.run_history("p", "late", keys="val") == before
        native.call(native.store.db.execute("TRUNCATE runs CASCADE"))
        native.call(native.store.flush())
        assert native.call(native.store.db.fetchval("SELECT count(*) FROM metric_blocks")) == 0
