import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import asyncpg
import numpy as np
import pytest

from app.api.scripts.seed_demo import simulate
from app.api.src.api.dashboard import Piece, Snapshot
from app.api.src.core import metric_points, metric_rollups
from app.api.src.core.history import History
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
    return make_flock(database_url=point_database, timescale_rollups=True)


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
    other = make_flock(reuse=point_server, timescale_rollups=True)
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
    native.store.settings.timescale_merge_refresh = True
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
        events = [{"_runtime": i / 4, "cpu": i % 19} for i in range(8192)]
        for server, client in [(native, a), (ordinary, b)]:
            client.create_run("p", "first")
            client.stream("p", "first", rows, events=events)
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

        def check_overviews() -> None:
            expected = native.call(
                native.store.db.fetch(
                    "SELECT time_bucket(8192,bucket),series_id,sum(n)::bigint,min(low),max(high) "
                    "FROM metric_blocks GROUP BY 1,2 ORDER BY 1,2"
                )
            )
            actual = native.call(
                native.store.db.fetch(
                    "SELECT bucket,series_id,n,low,high FROM metric_overviews ORDER BY 1,2"
                )
            )
            assert [tuple(row) for row in actual] == [tuple(row) for row in expected]

        check_overviews()
        for stream, axis, key in [("history", "_timestamp", "loss"), ("system", "_runtime", "cpu")]:
            start = 1.8e9 + 600 if stream == "history" else 600
            for lo in (start, start + 100):
                actual, expected = (
                    client.run_history(
                        "p",
                        "first",
                        stream=stream,
                        x=axis,
                        keys=key,
                        x_min=lo,
                        x_max=lo + 30,
                        max_points=32,
                    )
                    for client in (a, b)
                )
                assert actual == expected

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
        check_overviews()
        retired = native.call(
            native.store.db.fetch(
                "SELECT series_id FROM run_metrics JOIN runs ON runs.pk=run_metrics.run_pk WHERE runs.name='first'"
            )
        )
        a.stream("p", "first", complete=0)
        assert a.delete("/api/v1/projects/flock/p/runs/first").status in (200, 204)
        native.call(native.store.flush())
        ids = [r[0] for r in retired]
        for table in ("metric_points", "metric_blocks", "metric_overviews"):
            assert not native.call(
                native.store.db.fetchval(
                    f"SELECT EXISTS (SELECT FROM {table} WHERE series_id=ANY($1))", ids
                )
            )
        assert a.run_history("p", "late", keys="val") == before
        native.call(native.store.db.execute("TRUNCATE runs CASCADE"))
        native.call(native.store.flush())
        assert native.call(native.store.db.fetchval("SELECT count(*) FROM metric_blocks")) == 0
        check_overviews()


@pytest.mark.parametrize("point_database", ["timescale_native"], indirect=True)
def test_zoom_reads_matching_blocks_and_sparse_neighbours(point_server: FlockServer) -> None:
    store = point_server.store
    with closing(point_server.client()) as api:
        runs = []
        for name in ("ordered", "reset", "missing"):
            api.create_run("p", name)
            rows = [
                {
                    "_step": (i // 2 + 0.5) if name != "reset" or i != 16_380 else 50,
                    "loss": 10.0 if i % 5 else -1e4,
                    **({"eval": i + 1.0} if i in (10, 16_380) else {}),
                }
                for i in range(16_400)
            ]
            if name == "missing":
                del rows[10]["_step"]
            api.stream("p", name, rows)
            run = point_server.call(store.get_run("flock", "p", name))
            assert run is not None
            runs.append(run)
        point_server.call(store.flush())
        full = point_server.call(store.histories(runs, ["loss", "eval", "_step"]))

        def dashboard_piece(hist: History, key: str, span: tuple[float, float]) -> bytes:
            return Piece.encode(Snapshot._piece(Snapshot._within(hist.curve(key), span), 32, False))

        for span in [(3072.0, 3300.0), (0.0, 0.0), (8189.0, float("inf")), (-50.0, -1.0)]:
            zoom = point_server.call(store.histories(runs, ["loss", "eval", "_step"], x_range=span))
            for i, (hist, reference) in enumerate(zip(zoom, full, strict=True)):
                for key in ("loss", "eval"):
                    assert dashboard_piece(hist, key, span) == dashboard_piece(reference, key, span)
                    curve = hist.sample(key, max_points=32, x_range=span)
                    expected = reference.sample(key, max_points=32, x_range=span)
                    np.testing.assert_equal(curve, expected)
                if i == 0 and span[0] == 3072.0:
                    assert 0 < hist.series["loss"].n < 5 * metric_rollups.WIDTH
        # Even with neighbours thousands of lines apart, only their axis blocks are needed.
        span = (3072.0, 3300.0)
        (warm,) = point_server.call(
            store.histories(runs[:1], ["loss", "eval", "_step"], x_range=span)
        )
        assert 0 < warm.series["_step"].n < 7 * metric_rollups.WIDTH
        assert dashboard_piece(warm, "eval", span) == dashboard_piece(full[0], "eval", span)
        assert point_server.call(
            store.db.fetchval("SELECT stop FROM metric_zoom_axes WHERE run_pk=$1", runs[0].pk)
        ) == len(rows)
        # A backwards step after the verified prefix changes the chart to its mask behavior.
        api.stream("p", "ordered", [{"_step": 3123, "loss": 1e6}], offset=len(rows))
        updated = point_server.call(store.get_run("flock", "p", "ordered"))
        assert updated is not None
        (grown,) = point_server.call(store.histories([updated], ["loss", "_step"], x_range=span))
        (reference,) = point_server.call(store.histories([updated], ["loss", "_step"]))
        assert dashboard_piece(grown, "loss", span) == dashboard_piece(reference, "loss", span)
        assert grown.series["loss"].vals[-1] == 1e6

        snapshot = api.workspace(
            path="workspace/curves", runs="ordered", points=32, keys="eval", x_min=3072, x_max=3300
        )
        assert snapshot["curves"][("ordered", "eval")][1] == [11, 16381]
        assert api.run_history("p", "ordered", keys="eval", x_min=3072, x_max=3300)["eval"][
            "y"
        ] == [11, 16381]


@pytest.mark.parametrize("point_database", ["timescale_native"], indirect=True)
def test_expand_backfills_an_existing_rollup_database(
    point_server: FlockServer, make_flock: Flocks
) -> None:
    with closing(point_server.client()) as api:
        api.create_run("p", "existing")
        api.stream("p", "existing", [{"_step": i, "loss": -i} for i in range(9000)], complete=0)
    point_server.call(point_server.store.flush())
    point_server.stop()

    # Restore the previous release's schema while keeping its points, blocks and progress.
    async def previous_schema() -> None:
        conn = await asyncpg.connect(point_server.database_url)
        try:
            await conn.execute("""
                DROP MATERIALIZED VIEW metric_overviews;
                DROP FUNCTION install_metric_overviews();
                DROP TRIGGER forget_rewound_zoom_axis ON runs;
                DROP FUNCTION forget_rewound_zoom_axis();
                DROP TABLE metric_zoom_axes;
                DELETE FROM schema_migrations WHERE version='0033_metric_overviews';
            """)
        finally:
            await conn.close()

    asyncio.run(previous_schema())
    upgraded = make_flock(reuse=point_server, timescale_rollups=True)
    upgraded.call(upgraded.store.flush())
    rows = upgraded.call(
        upgraded.store.db.fetch("""
        SELECT o.bucket,o.n,o.low,o.high FROM metric_overviews o JOIN run_metrics USING (series_id)
        WHERE key='loss' ORDER BY bucket
    """)
    )
    assert [tuple(row) for row in rows] == [(0, 8192, -8191.0, 0.0)]


@pytest.mark.parametrize("point_database", ["timescale_native"], indirect=True)
def test_rollups_off_reads_exact_raw_points(point_database: str, make_flock: Flocks) -> None:
    raw = make_flock(database_url=point_database)
    rows = [{"_step": i, "loss": np.nan if i % 7 == 0 else -i / 3} for i in range(9000)]
    with closing(raw.client()) as a:
        a.create_run("p", "r")
        a.stream("p", "r", rows, complete=0)
        raw.call(raw.store.flush())
        for table in ("metric_blocks", "metric_rollup_progress"):
            assert raw.call(raw.store.db.fetchval(f"SELECT count(*) FROM {table}")) == 0
        before = a.run_history("p", "r", keys="loss")
    rolled = make_flock(reuse=raw, timescale_rollups=True)
    with closing(rolled.client()) as b:
        rolled.call(rolled.store.flush())
        assert rolled.call(rolled.store.db.fetchval("SELECT count(*) FROM metric_blocks")) > 0
        np.testing.assert_equal(b.run_history("p", "r", keys="loss"), before)


def test_rollup_refresh_follows_the_setting_and_backs_off(
    flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs without TimescaleDB, so CI covers the gate: the worker refreshes only with
    ``timescale_rollups``, and waits after a refresh the statement timeout cancelled."""
    store = flock.store
    calls = []

    async def maintain(*args: object, **kwargs: object) -> None:
        calls.append(kwargs)
        if store.settings.statement_timeout == 0:
            raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")

    monkeypatch.setattr(metric_rollups, "maintain", maintain)
    monkeypatch.setattr(store, "rollup_storage", True)
    flock.call(store.work())
    assert not calls
    monkeypatch.setattr(store.settings, "timescale_rollups", True)
    flock.call(store.work())
    assert calls
    monkeypatch.setattr(store.settings, "statement_timeout", 0)  # the fake now cancels
    flock.call(store.work())
    cancelled = len(calls)
    assert store._rollups_backoff == 60
    for _ in range(3):
        flock.call(store.work())
    assert len(calls) == cancelled
    monkeypatch.setattr(store, "_rollups_resume", 0.0)
    flock.call(store.work())
    assert store._rollups_backoff == 120
