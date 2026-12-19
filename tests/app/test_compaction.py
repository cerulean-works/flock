"""Bounded compaction of curve chunks (design 044, D292): short tail chunks merge into blocks
of up to ``Store.BLOCK`` points, full blocks are never rewritten, and a finished run's tail
is sealed into one chunk."""

import asyncio
from contextlib import closing
from typing import Any

import asyncpg
import pytest

from app.api.src.core.store import Store
from tests.app.conftest import Client, Flocks, FlockServer
from tests.app.test_rewind import rewind

# Points each statement writes into series_chunks, kept by a test-only trigger.
LOG_WRITES = """
    CREATE TABLE chunk_writes (points bigint NOT NULL);
    CREATE FUNCTION log_chunk_writes() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO chunk_writes SELECT coalesce(sum(n), 0) FROM written;
        RETURN NULL;
    END $$;
    CREATE TRIGGER log_chunk_inserts AFTER INSERT ON series_chunks
        REFERENCING NEW TABLE AS written FOR EACH STATEMENT EXECUTE FUNCTION log_chunk_writes();
    CREATE TRIGGER log_chunk_updates AFTER UPDATE ON series_chunks
        REFERENCING NEW TABLE AS written FOR EACH STATEMENT EXECUTE FUNCTION log_chunk_writes();
"""


@pytest.mark.parametrize(
    ("sizes", "seal", "expected"),
    [
        ([1] * 64, False, [(0, 64)]),  # a binary counter: 64 ones are one chunk of 64
        ([64, *[1] * 64], False, [(0, 65)]),  # then 64 more join it
        ([64, *[1] * 32], False, [(1, 33)]),  # 32 don't
        ([100, 50, 1], False, []),  # falling sizes stay
        ([100, 50, 1], True, [(0, 3)]),  # unless the run finished
        ([4096, 10, 10], False, [(1, 3)]),  # a full block never merges
        ([5000, 3, 4096, 2, 2], True, [(3, 5)]),
        ([2, 3, 4096, 1], False, [(0, 2)]),  # a tail before a full block merges whole
        ([2000, 3000], False, [(0, 2)]),  # 5000 points: a block and 904 left
        ([3000, 2000], False, []),
        ([4000, 96, 1, 1], False, [(2, 4)]),  # 1 + 1 = 2 stays below 96
        ([], True, []),
    ],
)
def test_merges(sizes: list[int], seal: bool, expected: list[tuple[int, int]]) -> None:
    assert Store.merges(sizes, seal) == expected


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blocks of 16 points, an active run compacted every 2 requests, and no background
    rounds: each test compacts with ``flush``, so chunk boundaries don't depend on timing."""

    async def wait(store: Store) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Store, "BLOCK", 16)
    monkeypatch.setattr(Store, "COMPACT_AFTER", 2)
    monkeypatch.setattr(Store, "_work_loop", wait)


def chunks(server: FlockServer, key: str = "loss") -> list[tuple[int, int, int]]:
    """``(first_line, n, xmin)`` of each of the run's chunks of ``key``, in line order."""
    rows = server.call(
        server.store.db.fetch(
            "SELECT first_line, n, xmin::text::bigint FROM series_chunks "
            "WHERE key = $1 ORDER BY first_line",
            key,
        )
    )
    return [tuple(row) for row in rows]


def log_writes(server: FlockServer) -> None:
    async def run() -> None:
        conn = await asyncpg.connect(server.database_url)
        try:
            await conn.execute(LOG_WRITES)
        finally:
            await conn.close()

    asyncio.run(run())


def written(server: FlockServer) -> int:
    return server.call(server.store.db.fetchval("SELECT sum(points) FROM chunk_writes"))


def append(api: Client, first: int, count: int, **extra: Any) -> None:
    rows = [{"_step": i, "loss": i / 7} for i in range(first, first + count)]
    api.stream("p", "r", rows, offset=first, **extra)


def loss(api: Client) -> dict:
    return api.run_history("p", "r", keys="loss", max_points=0)["loss"]


def test_active_runs_fill_blocks_and_never_rewrite_them(small: None, flock: FlockServer) -> None:
    log_writes(flock)
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(100):  # one line per request, as a slow logger sends them
            append(api, line, 1)
            flock.call(flock.store.flush())
        found = chunks(flock)
        sizes = [n for _, n, _ in found]
        assert sizes[:6] == [16] * 6 and sum(sizes) == 100
        tail = sizes[6:]
        assert tail == sorted(tail, reverse=True) and len(set(tail)) == len(tail)
        assert loss(api)["x"] == list(range(100))
        # Each of the two series' points (_step and loss) is written once on ingest and
        # log2(16 / 2) + 1 = 4 times while its block fills: 692 points in all, far from the
        # 2 * 50 * 51 rewriting the whole series every second request took.
        assert written(flock) <= 2 * 100 * (1 + 4)
        blocks = found[:6]
        for line in range(100, 130):
            append(api, line, 1)
            flock.call(flock.store.flush())
        assert chunks(flock)[:6] == blocks  # the same rows, never rewritten
        assert loss(api)["x"] == list(range(130))


def test_a_finished_run_seals_its_tail(small: None, flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(0, 40, 2):
            append(api, line, 2)
        flock.call(flock.store.flush())
        append(api, 40, 3, complete=0)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [16, 16, 11]
        assert [first for first, _, _ in chunks(flock)] == [0, 16, 32]
        assert loss(api)["y"] == [i / 7 for i in range(43)]
        # A resumed run appends after its sealed tail, which merges again.
        api.stream("p", "r", [{"_step": 43, "loss": 1}], offset=43, complete=0)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [16, 16, 12]


@pytest.mark.parametrize("finish", ["file_stream", "upsert", "crash"])
def test_a_run_that_finishes_without_new_points_is_sealed(
    small: None, flock: FlockServer, finish: str
) -> None:
    """An active compaction can leave a tail of several chunks and reset the run's counter
    just before it finishes. Finishing alone still seals it."""
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(0, 12, 2):
            append(api, line, 2)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [8, 4]
        if finish == "file_stream":
            api.stream("p", "r", complete=0)
        elif finish == "upsert":
            body = api.graphql(
                """mutation U($name: String, $project: String, $state: String) {
                     upsertBucket(input: {name: $name, modelName: $project, state: $state}) {
                       bucket { id } } }""",
                {"name": "r", "project": "p", "state": "finished"},
            ).json()
            assert "errors" not in body, body
        else:
            flock.call(
                flock.store.db.execute("UPDATE runs SET heartbeat_at = now() - interval '1 day'")
            )
            flock.call(flock.store.mark_crashed_runs())
        assert flock.call(flock.store.db.fetchval("SELECT state FROM runs")) != "running"
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [12]


def test_a_large_chunk_from_before_stays_as_it_is(small: None, flock: FlockServer) -> None:
    """Chunks compacted whole by earlier releases count as full blocks: nothing reads or
    rewrites them, and the tail after them merges on its own."""
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        append(api, 0, 50)  # one request: one chunk of 50 points
        legacy = chunks(flock)
        for line in range(50, 60):
            append(api, line, 1)
        api.stream("p", "r", complete=0)
        flock.call(flock.store.flush())
        assert chunks(flock)[0] == legacy[0]
        assert [n for _, n, _ in chunks(flock)] == [50, 10]
        assert loss(api)["x"] == list(range(60))


def test_sparse_metrics_cut_blocks_at_their_own_lines(small: None, flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for first in range(0, 120, 10):
            rows = [{"_step": i, **({"val": -i} if i % 3 == 0 else {})} for i in range(10)]
            api.stream("p", "r", [{**row, "_step": first + i} for i, row in enumerate(rows)],
                       offset=first)  # fmt: skip
        api.stream("p", "r", complete=0)
        flock.call(flock.store.flush())
        found = chunks(flock, "val")
        assert [n for _, n, _ in found] == [16, 16, 16]
        assert [first for first, _, _ in found] == [0, 40, 80]  # each block's first line
        val = api.run_history("p", "r", keys="val", max_points=0)["val"]
        steps = [first + i for first in range(0, 120, 10) for i in range(0, 10, 3)]
        assert val["x"] == steps


@pytest.mark.parametrize("cut", [20, 16, 31])
def test_a_rewind_trims_the_block_it_falls_in(small: None, make_flock: Flocks, cut: int) -> None:
    flock = make_flock()
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(0, 40, 4):
            append(api, line, 4)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [16, 16, 8]
        body = rewind(api, "r", cut - 1)  # keeps lines up to cut - 1
        assert "errors" not in body, body
        kept = [n for _, n, _ in chunks(flock)]
        assert kept == [16, cut - 16] if cut > 16 else kept == [16]
        rows = [{"_step": cut + i, "loss": -float(i)} for i in range(30)]
        for i in range(0, 30, 3):
            api.stream("p", "r", rows[i : i + 3], offset=41 + i)
            flock.call(flock.store.flush())
        result = loss(api)
        assert result["x"] == list(range(cut + 30))
        assert result["y"] == [i / 7 for i in range(cut)] + [-float(i) for i in range(30)]
        sizes = [n for _, n, _ in chunks(flock)]
        assert sum(sizes) == cut + 30 and sizes[0] == 16
