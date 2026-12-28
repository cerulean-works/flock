"""Bounded compaction of curve chunks (design 044, D292): short tail chunks merge into blocks
of up to ``Store.BLOCK`` points, full blocks are never rewritten, and a finished run's tail
is sealed into one chunk."""

import asyncio
import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Any

import asyncpg
import numpy as np
import pytest

from app.api.src.core.history import Series
from app.api.src.core.store import Store
from tests.app.conftest import Client, Flocks, FlockServer
from tests.app.test_rewind import rewind

Chunk = tuple[int, Series]  # a chunk's first line and its points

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
        # 2048 + 2048 fill a block: the tail before them joins, so no short chunk stays first.
        ([3000, 2048, 2048], False, [(0, 3)]),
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


def stored(server: FlockServer, stream: str = "history", key: str = "loss") -> list[Chunk]:
    """The run's chunks of ``key``, decoded, after checking they don't overlap."""
    rows = server.call(
        server.store.db.fetch(
            "SELECT first_line, n, data FROM series_chunks WHERE stream = $1 AND key = $2 "
            "ORDER BY first_line",
            stream,
            key,
        )
    )
    found = [(first, Series.decode(bytes(data), n, first)) for first, n, data in rows]
    check_chunks(found)
    return found


def check_chunks(found: list[Chunk]) -> None:
    """No chunk is empty, and each one's lines rise, start at or after its first line and end
    before the next chunk's."""
    last = -1
    for first, part in found:
        assert part.n > 0
        assert last < first <= part.rows[0]
        assert (np.diff(part.rows) > 0).all()
        last = int(part.rows[-1])


def points(found: list[Chunk]) -> tuple[list[int], list[float]]:
    merged = Series.concat([part for _, part in found])
    return merged.rows.tolist(), merged.vals.tolist()


def run_pk(server: FlockServer, name: str = "r") -> int:
    return server.call(server.store.db.fetchval("SELECT pk FROM runs WHERE name = $1", name))


def uncompacted(server: FlockServer, name: str = "r") -> int:
    return server.call(
        server.store.db.fetchval("SELECT uncompacted FROM runs WHERE name = $1", name)
    )


@pytest.mark.parametrize("cut", [33, 35, 37, 38])
def test_a_rewind_inside_the_unmerged_tail(small: None, make_flock: Flocks, cut: int) -> None:
    """Lines past the last compaction are still one chunk per request: a rewind keeps the
    ones before the cut and the merges after it start from what's left."""
    flock = make_flock()
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(0, 32, 4):
            append(api, line, 4)
        flock.call(flock.store.flush())
        for line in range(32, 40):  # one line per request, not compacted yet
            append(api, line, 1)
        assert [n for _, n, _ in chunks(flock)] == [16, 16, *[1] * 8]
        body = rewind(api, "r", cut - 1)
        assert "errors" not in body, body
        assert [n for _, n, _ in chunks(flock)] == [16, 16, *[1] * (cut - 32)]
        assert loss(api)["x"] == list(range(cut))
        for i in range(10):  # the client goes on one past the old count
            api.stream("p", "r", [{"_step": cut + i, "loss": -float(i)}], offset=41 + i)
            flock.call(flock.store.flush())
        expected = [i / 7 for i in range(cut)] + [-float(i) for i in range(10)]
        assert points(stored(flock))[1] == expected
        api.stream("p", "r", complete=0)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == [16, 16, cut + 10 - 32]
        assert loss(api)["y"] == expected


def test_a_rewind_waits_for_a_compaction_of_its_run(
    small: None, make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A compaction holds its run's lock while it merges: a rewind that comes meanwhile
    waits, then trims the merged chunks rather than the ones they replaced."""
    flock = make_flock()
    entered, release = threading.Event(), threading.Event()
    merged = Store._merged

    def slow(cls: type[Store], *args: Any) -> Any:  # runs in a worker thread
        entered.set()
        assert release.wait(30)
        return merged(*args)

    monkeypatch.setattr(Store, "_merged", classmethod(slow))
    with closing(flock.client()) as api, closing(flock.client()) as other:
        api.create_run("p", "r")
        for line in range(40):
            append(api, line, 1)
        compaction = asyncio.run_coroutine_threadsafe(flock.store.compact(), flock.loop)
        assert entered.wait(30)
        with ThreadPoolExecutor(1) as pool:
            rewound = pool.submit(rewind, other, "r", 24)
            time.sleep(0.5)
            assert not rewound.done()  # waiting for the run's lock
            release.set()
            assert compaction.result(30) is True
            body = rewound.result(30)
        assert "errors" not in body, body
        assert [n for _, n, _ in chunks(flock)] == [16, 9]
        assert points(stored(flock)) == (list(range(25)), [i / 7 for i in range(25)])
        assert loss(api)["x"] == list(range(25))


def old_compact(server: FlockServer) -> None:
    """Compact the run as releases before D292 did: every series into one chunk."""

    async def run() -> None:
        conn = await asyncpg.connect(server.database_url)
        try:
            async with conn.transaction():
                found: dict[tuple[str, str], list[tuple[int, Series]]] = {}
                for stream, key, first, n, data in await conn.fetch(
                    "DELETE FROM series_chunks RETURNING stream, key, first_line, n, data"
                ):
                    found.setdefault((stream, key), []).append(
                        (first, Series.decode(data, n, first))
                    )
                for (stream, key), parts in found.items():
                    parts.sort(key=lambda part: part[0])
                    series = Series.concat([part for _, part in parts])
                    await conn.execute(
                        "INSERT INTO series_chunks (run_pk, stream, key, first_line, n, data) "
                        "SELECT pk, $1, $2, $3, $4, $5 FROM runs",
                        stream,
                        key,
                        parts[0][0],
                        series.n,
                        series.encode(parts[0][0]),
                    )
                await conn.execute("UPDATE runs SET uncompacted = 0")
        finally:
            await conn.close()

    asyncio.run(run())


@pytest.mark.parametrize(("before", "after"), [(46, [46, 16, 8]), (10, [16, 16, 16, 16, 6])])
def test_an_older_replicas_whole_series_merge_mid_run(
    small: None, flock: FlockServer, before: int, after: list[int]
) -> None:
    """During a rolling deploy a replica of the previous release may compact an active run
    into one chunk per series. A chunk that long is a full block; a shorter one is the
    start of the tail."""
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(before):
            append(api, line, 1)
            if line < 40:
                flock.call(flock.store.flush())
        old_compact(flock)
        assert [n for _, n, _ in chunks(flock)] == [before]
        first = chunks(flock)[0]
        for line in range(before, 70):
            append(api, line, 1)
            flock.call(flock.store.flush())
        if before >= Store.BLOCK:
            assert chunks(flock)[0] == first  # a full block, never rewritten
        api.stream("p", "r", complete=0)
        flock.call(flock.store.flush())
        assert [n for _, n, _ in chunks(flock)] == after
        assert points(stored(flock)) == (list(range(70)), [i / 7 for i in range(70)])


def test_system_metrics_compact_like_history(small: None, flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(40):
            api.stream("p", "r", events=[{"gpu": line / 3}], events_offset=line)
            flock.call(flock.store.flush())
        keys = flock.call(
            flock.store.db.fetch("SELECT DISTINCT key FROM series_chunks WHERE stream = 'system'")
        )
        gpu = [key for (key,) in keys if "gpu" in key]
        assert gpu, keys
        for (key,) in keys:
            sizes = [part.n for _, part in stored(flock, "system", key)]
            assert sizes[:2] == [16, 16] and sum(sizes) == 40
        api.stream("p", "r", complete=0)
        flock.call(flock.store.flush())
        for (key,) in keys:
            assert [part.n for _, part in stored(flock, "system", key)] == [16, 16, 8]
        assert points(stored(flock, "system", gpu[0]))[1] == [i / 3 for i in range(40)]


def test_a_run_is_compacted_once_and_its_counter_reset(small: None, flock: FlockServer) -> None:
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(10):
            append(api, line, 1)
        api.stream("p", "r", complete=0)
        assert uncompacted(flock) > 0
        assert flock.call(flock.store.compact()) is True
        assert flock.call(flock.store.compact()) is False
        assert uncompacted(flock) == 0
        assert [n for _, n, _ in chunks(flock)] == [10]


def test_a_large_compaction_continues_in_later_transactions(
    small: None, flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past ``COMPACT_BYTES`` a round stops after the series it has merged: the run keeps
    its counter and the next round goes on."""
    monkeypatch.setattr(Store, "COMPACT_BYTES", 1)  # one series a transaction
    with closing(flock.client()) as api:
        api.create_run("p", "r")
        for line in range(10):
            api.stream("p", "r", [{"_step": line, "loss": line / 7, "acc": -line}], offset=line)
        api.stream("p", "r", complete=0)
        assert flock.call(flock.store.compact()) is True
        assert uncompacted(flock) > 0
        merged = [key for key in ("_step", "acc", "loss") if len(chunks(flock, key)) == 1]
        assert len(merged) == 1
        assert flock.call(flock.store.compact()) is True
        assert flock.call(flock.store.compact()) is True
        assert uncompacted(flock) == 0
        assert flock.call(flock.store.compact()) is False
        for key in ("_step", "acc", "loss"):
            assert [n for _, n, _ in chunks(flock, key)] == [10]
        assert loss(api)["y"] == [i / 7 for i in range(10)]


def test_a_failing_run_doesnt_hold_up_the_others(
    small: None,
    flock: FlockServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with closing(flock.client()) as api:
        for name in ("r", "s"):
            api.create_run("p", name)
            for line in range(5):
                api.stream("p", name, [{"loss": line}], offset=line)
            api.stream("p", name, complete=0)
    bad = run_pk(flock, "r")
    compact_run = Store._compact_run

    async def failing(store: Store, conn: asyncpg.Connection, pk: int, seal: bool) -> None:
        if pk == bad:
            raise RuntimeError("an unreadable chunk")
        await compact_run(store, conn, pk, seal)

    monkeypatch.setattr(Store, "_compact_run", failing)
    with caplog.at_level("ERROR"):
        assert flock.call(flock.store.compact()) is True  # r fails
    assert "compacting a run failed" in caplog.text and f"run_pk={bad}" in caplog.text
    assert flock.call(flock.store.compact()) is True  # s still compacts
    assert flock.call(flock.store.compact()) is False  # r waits out COMPACT_RETRY
    counts = flock.call(flock.store.db.fetch("SELECT name, count(*) FROM series_chunks "
                                             "JOIN runs ON pk = run_pk GROUP BY name"))  # fmt: skip
    assert dict(counts) == {"r": 5, "s": 1}
    assert uncompacted(flock, "r") > 0 and uncompacted(flock, "s") == 0
    # Once the wait is over (and the cause fixed), it is tried again.
    monkeypatch.setattr(Store, "_compact_run", compact_run)
    flock.store._compaction_failed[bad] = 0.0
    assert flock.call(flock.store.compact()) is True
    assert uncompacted(flock, "r") == 0


def apply_merges(found: list[Chunk], seal: bool) -> list[Chunk]:
    """What a compaction makes of a series' chunks, stored and read back."""
    out, done = [], 0
    for start, stop in Store.merges([part.n for _, part in found], seal):
        out += found[done:start]
        merged = Series.concat([part for _, part in found[start:stop]])
        for first, part in Store.blocks(found[start][0], merged):
            out.append((first, Series.decode(part.encode(first), part.n, first)))
        done = stop
    return out + found[done:]


@pytest.mark.parametrize("seed", range(40))
def test_merges_keep_every_point_and_settle(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Random requests (dense and sparse, one line to several blocks), each round merged as
    a compaction would, with finished and resumed runs in between."""
    rng = np.random.default_rng(seed)
    block = int(rng.choice([4, 16, 64]))
    monkeypatch.setattr(Store, "BLOCK", block)
    found: list[Chunk] = []
    rows: list[int] = []
    vals: list[float] = []
    line = 0
    rounds = int(rng.integers(5, 40))
    for round_ in range(rounds):
        for _ in range(int(rng.integers(1, 8))):
            count = (
                int(rng.integers(1, 4)) if rng.random() < 0.7 else int(rng.integers(1, 3 * block))
            )
            gaps = rng.integers(1, 4, count) if rng.random() < 0.3 else np.ones(count, dtype=int)
            lines = line + np.cumsum(gaps) - 1
            values = rng.normal(size=count)
            found.append((line, Series(lines.astype("<i4"), values)))
            rows += lines.tolist()
            vals += values.tolist()
            line = int(lines[-1]) + 1
        seal = round_ == rounds - 1 or rng.random() < 0.15
        found = apply_merges(found, seal)
        check_chunks(found)
        assert points(found) == (rows, vals)
        assert Store.merges([part.n for _, part in found], seal) == []  # nothing left to do
        sizes = [part.n for _, part in found]
        if seal:  # at most one short chunk between full blocks
            assert not any(a < block and b < block for a, b in itertools.pairwise(sizes))
        else:  # a tail of falling sizes
            tail = sizes[max((i for i, n in enumerate(sizes) if n >= block), default=-1) + 1 :]
            assert tail == sorted(tail, reverse=True) and len(set(tail)) == len(tail)
