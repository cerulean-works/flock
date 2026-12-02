import asyncio
import os
import struct
import subprocess
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path

import asyncpg
import pytest

from app.api.src.core.store import Store
from app.api.src.db import curve_migration
from app.api.src.db.migrate import Migrations
from tests.app.conftest import Flocks, FlockServer


@pytest.fixture
def curves(make_flock: Flocks, monkeypatch: pytest.MonkeyPatch) -> FlockServer:
    """Drive one worker transaction at a time to exercise the boundaries of a rolling upgrade."""

    async def idle(store: Store) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Store, "_work_loop", idle)
    server = make_flock()
    db = server.store.db
    if not server.call(
        db.fetchval("SELECT EXISTS (SELECT FROM pg_available_extensions WHERE name='timescaledb')")
    ):
        pytest.skip("requires the TimescaleDB test image")
    return server


def test_resume_with_concurrent_writers(
    curves: FlockServer, make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = curves
    monkeypatch.setattr(curve_migration, "BATCH_LINES", 4)
    with closing(old.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"loss": i} for i in range(9)])
        api.stream("p", "r", [{"loss": -99}], offset=2)
    new = make_flock(reuse=old, timescale=True)
    db = new.store.db

    async def install() -> None:
        async with db.pool.acquire() as conn:
            await curve_migration.install(conn)

    new.call(install())
    assert new.call(db.fetchval(curve_migration.STATE)) == "copying"
    assert new.call(curve_migration.advance(db.pool)) == "progress"
    assert (
        new.call(db.fetchval("SELECT next_line FROM curve_migration_pending WHERE key='loss'")) == 4
    )
    new.stop()
    with closing(old.client()) as api:  # Only chunks on this still-running old replica.
        api.stream("p", "r", [{"loss": 11, "late": 7}], offset=11)
    restarted = make_flock(reuse=old, timescale=True)
    db = restarted.store.db
    assert (
        restarted.call(
            db.fetchval("SELECT next_line FROM curve_migration_pending WHERE key='loss'")
        )
        == 4
    )

    def ingest(i: int) -> None:
        server = old if i % 2 else restarted
        with closing(server.client()) as api:
            api.create_run("p", f"r{i}")
            api.stream("p", f"r{i}", [{"loss": i}], events=[{"gpu": i}])

    with ThreadPoolExecutor(max_workers=5) as workers:
        writes = [workers.submit(ingest, i) for i in range(8)]
        restarted.call(restarted.store.flush())
        for write in writes:
            write.result()
    restarted.call(restarted.store.flush())
    assert restarted.call(db.fetchval(curve_migration.STATE)) == "copying"
    assert restarted.call(db.fetchval("SELECT count(*) FROM curve_migration_pending")) == 0
    old.stop()
    restarted.call(restarted.store.flush())
    assert restarted.store.rollup_storage
    assert restarted.call(db.fetchval(curve_migration.STATE)) == "active"
    with closing(restarted.client()) as api:
        assert api.run_history("p", "r", keys="loss", x="loss")["loss"]["y"] == [*range(9), 11]
        api.stream("p", "r", [{"loss": 12}], offset=12)
        assert api.run_history("p", "r", keys="loss", x="loss")["loss"]["y"][-1] == 12
        for i in range(8):
            assert api.run_history("p", f"r{i}", stream="system", keys="gpu", x="gpu")["gpu"][
                "y"
            ] == [i]
        api.delete("/api/v1/projects/flock/p/runs/r1")
    restarted.call(restarted.store.flush())
    with pytest.raises(asyncpg.RaiseError, match="migration-aware"):
        restarted.call(db.execute("UPDATE series_chunks SET n=n WHERE key='loss'"))


@pytest.mark.parametrize(("value", "line"), [(0.0, 0), (9.0, 42)])
def test_verification_blocks_mismatch(
    curves: FlockServer, make_flock: Flocks, value: float, line: int
) -> None:
    with closing(curves.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"loss": -0.0}])
    curves.stop()
    server = make_flock(reuse=curves, timescale=True)
    db = server.store.db

    async def install() -> None:
        async with db.pool.acquire() as conn:
            await curve_migration.install(conn)

    server.call(install())
    server.call(
        db.execute(
            "INSERT INTO metric_points SELECT series_id,$1,$2 FROM run_metrics WHERE key='loss'",
            line,
            value,
        )
    )
    with pytest.raises(ValueError, match=f"parity failed.*line {line}"):
        server.call(server.store.flush())
    assert not server.store.point_storage
    assert server.call(db.fetchval(curve_migration.STATE)) == "copying"
    assert server.call(db.fetchval("SELECT count(*) FROM curve_migration_pending")) == 1
    with closing(server.client()) as api:
        assert api.run_history("p", "r", keys="loss", x="loss")["loss"]["y"] == [-0.0]
        api.stream("p", "r", [{"loss": 1}], offset=1)
    server.call(db.execute("DELETE FROM metric_points WHERE line=$1", line))
    server.call(server.store.flush())
    assert server.store.rollup_storage
    assert (
        server.call(
            db.fetchval("SELECT encode(float8send(value),'hex') FROM metric_points WHERE line=0")
        )
        == "8000000000000000"
    )


def test_preserves_float_bits(curves: FlockServer, make_flock: Flocks) -> None:
    # Signed zero, a subnormal, infinities and two NaNs with different payloads.
    bits = [
        0x8000000000000000,
        1,
        0x7FF0000000000000,
        0xFFF0000000000000,
        0x7FF8000000000042,
        0x7FF0000000000001,
    ]
    with closing(curves.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"loss": 1} for _ in bits])
    curves.call(
        curves.store.db.execute(
            "UPDATE series_chunks SET data=$1 WHERE key='loss'",
            struct.pack(f"<{len(bits)}Q", *bits),
        )
    )
    curves.stop()
    server = make_flock(reuse=curves, timescale=True)
    server.call(server.store.flush())
    assert server.store.rollup_storage
    rows = server.call(
        server.store.db.fetch("SELECT line,float8send(value) FROM metric_points ORDER BY line")
    )
    assert [(line, int.from_bytes(value, "big")) for line, value in rows] == list(enumerate(bits))


def test_rollback_and_resume(curves: FlockServer, make_flock: Flocks) -> None:
    with closing(curves.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": 0, "loss": 3}])
    curves.stop()
    native = make_flock(reuse=curves, timescale=True)
    native.call(native.store.flush())
    assert native.store.rollup_storage
    with closing(native.client()) as api:
        api.stream("p", "r", [{"_step": 1, "loss": 2}], offset=1)
    native.stop()

    async def pause() -> None:
        conn = await asyncpg.connect(curves.database_url)
        try:
            async with conn.transaction():
                await conn.execute("UPDATE meta SET value='paused' WHERE key='curve_storage'")
                await conn.execute("TRUNCATE metric_rollup_progress")
        finally:
            await conn.close()

    asyncio.run(pause())
    rollback = make_flock(reuse=native)
    with closing(rollback.client()) as api:
        assert not rollback.store.point_storage
        assert api.run_history("p", "r", keys="loss")["loss"]["y"] == [3, 2]
        rollback.store.mirror_curves = False  # The previous release only writes packed chunks.
        api.stream("p", "r", [{"_step": 2, "loss": 1}], offset=2)
    rollback.stop()
    resumed = make_flock(reuse=native, timescale=True)
    resumed.call(
        resumed.store.db.execute("UPDATE meta SET value='copying' WHERE key='curve_storage'")
    )
    resumed.call(resumed.store.flush())
    assert resumed.store.rollup_storage
    with closing(resumed.client()) as api:
        assert api.run_history("p", "r", keys="loss")["loss"]["y"] == [3, 2, 1]


@contextmanager
def database_volume(image: str, volume: str) -> Generator[str]:
    def docker(*args: str) -> str:
        return subprocess.check_output(["docker", *args], text=True).strip()

    container = docker(
        "run",
        "-d",
        "-e",
        "POSTGRES_USER=flock",
        "-e",
        "POSTGRES_PASSWORD=flock",
        "-v",
        f"{volume}:/var/lib/postgresql",
        "-p",
        "127.0.0.1::5432",
        image,
    )
    try:
        port = docker("port", container, "5432/tcp").split(":")[-1]
        for _ in range(120):
            if (
                subprocess.run(
                    ["docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "flock"],
                    check=False,
                    capture_output=True,
                ).returncode
                == 0
            ):
                break
            time.sleep(0.25)
        else:
            pytest.fail(docker("logs", container))
        yield f"postgresql://flock:flock@127.0.0.1:{port}/flock"
    finally:
        docker("stop", container)
        docker("rm", container)


def test_existing_postgres_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    image = os.environ.get("FLOCK_UPGRADE_TEST_IMAGE")
    if not image:
        pytest.skip("set FLOCK_UPGRADE_TEST_IMAGE to the built deployment image")
    volume = subprocess.check_output(["docker", "volume", "create"], text=True).strip()
    try:
        with database_volume("postgres:18.4", volume) as url, monkeypatch.context() as patch:
            previous_files = [p for p in Migrations().files() if int(p.name[:4]) < 31]
            patch.setattr(Migrations, "files", lambda self: previous_files)
            old = FlockServer(url, tmp_path)
            try:
                with closing(old.client()) as api:
                    api.create_run("p", "r")
                    api.stream(
                        "p", "r", [{"_step": i, "loss": i / 3} for i in range(1100)], complete=0
                    )
                    before = api.workspace(max_points=32)
                locale = old.call(
                    old.store.db.fetchval(
                        "SELECT datcollate FROM pg_database WHERE datname=current_database()"
                    )
                )
            finally:
                old.stop()
        with database_volume(image, volume) as url:
            server = FlockServer(
                url, tmp_path, api_key=old.api_key, token=old.token, timescale=True
            )
            try:
                db = server.store.db
                deadline = time.monotonic() + 40
                while not server.store.rollup_storage and time.monotonic() < deadline:
                    time.sleep(0.1)
                assert server.store.rollup_storage
                assert (
                    server.call(
                        db.fetchval(
                            "SELECT extversion FROM pg_extension WHERE extname='timescaledb'"
                        )
                    )
                    == "2.32.1"
                )
                assert (
                    server.call(
                        db.fetchval(
                            "SELECT datcollate FROM pg_database WHERE datname=current_database()"
                        )
                    )
                    == locale
                )
                with closing(server.client()) as api:
                    after = api.workspace(max_points=32)
                    for key in ("curves", "mappings", "envelopes"):
                        assert after[key] == before[key]
                    api.stream("p", "r", [{"_step": 1100, "loss": -1}], offset=1100)
                    assert api.run_history("p", "r", keys="loss", x="loss")["loss"]["y"][-1] == -1
            finally:
                server.stop()
    finally:
        subprocess.run(["docker", "volume", "rm", volume], check=True)


def test_rewind_while_copying_keeps_points_and_chunks_equal(
    curves: FlockServer, make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(curve_migration, "BATCH_LINES", 4)
    with closing(curves.client()) as api:
        api.create_run("p", "r")
        api.stream("p", "r", [{"_step": i, "loss": i} for i in range(9)])
    curves.stop()
    installer = make_flock(reuse=curves, timescale=True)

    async def install() -> None:
        async with installer.store.db.pool.acquire() as conn:
            await curve_migration.install(conn)

    installer.call(install())
    installer.stop()
    server = make_flock(reuse=curves, timescale=True)  # writes both layouts from the start
    db = server.store.db
    assert server.call(curve_migration.advance(db.pool)) == "progress"  # lines 0 to 3 copied
    with closing(server.client()) as api:
        variables = {"runName": "r", "project": "p", "metricName": "_step", "metricValue": 1}
        body = api.graphql(
            """mutation RewindRun($runName: String!, $project: String, $metricName: String!,
                                  $metricValue: Float!) {
                 rewindRun(input: {runName: $runName, projectName: $project,
                                   metricName: $metricName, metricValue: $metricValue}) {
                   rewoundRun { historyLineCount }
                 }
               }""",
            variables,
        ).json()
        assert body["data"]["rewindRun"]["rewoundRun"]["historyLineCount"] == 10
        api.stream("p", "r", [{"_step": 2, "loss": -2}, {"_step": 3, "loss": -3}], offset=10)
    # Activation verifies every copied line against the chunks.
    server.call(server.store.flush())
    assert server.call(db.fetchval(curve_migration.STATE)) == "active"
    with closing(server.client()) as api:
        loss = api.run_history("p", "r", keys="loss", max_points=0)["loss"]
        assert (loss["x"], loss["y"]) == ([0, 1, 2, 3], [0.0, 1.0, -2.0, -3.0])
