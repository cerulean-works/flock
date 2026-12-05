from __future__ import annotations

import pickle
from collections import Counter
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace
from typing import TYPE_CHECKING

import lance
import pyarrow as pa
import pytest
import torch

from flock.training.core.datasets.samplers import BasicBatchSampler
from flock.training.core.datasets.utils import DatasetConfig, get_dataset
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models.olmo2 import Olmo2
from flock.training.core.optimizers import AdamWConfig
from flock.training.core.trainer import TrainerConfig
from flock.training.experiments.mix import (
    ManifestSource,
    MixConfig,
    MixManifest,
    MixSource,
    MixStream,
    MixStreamConfig,
    StreamTrainer,
    open_mix,
    open_stream,
    streaming,
)

if TYPE_CHECKING:
    from pathlib import Path

    from transformers import TokenizersBackend

    from flock.training.core.models.olmo2 import Olmo2Config


def test_mix_reads_each_row_once_per_pass_under_the_mix_column(tmp_path: Path) -> None:
    lance.write_dataset(pa.table({"text": ["a0", "a1", "a2"], "id": [0, 1, 2]}), tmp_path / "a")
    lance.write_dataset(pa.table({"content": ["b0", "b1"]}), tmp_path / "b")
    mix = open_mix(
        MixConfig(
            sources=(
                MixSource(dataset=DatasetConfig(uri=str(tmp_path / "a"), version=1), passes=2),
                MixSource(
                    dataset=DatasetConfig(uri=str(tmp_path / "b"), version=1), column="content"
                ),
            ),
            column="body",
        )
    )
    assert len(mix) == 8

    rows = mix.__getitems__(torch.randperm(8).tolist())
    assert Counter(row["body"] for row in rows) == {"a0": 2, "a1": 2, "a2": 2, "b0": 1, "b1": 1}
    # Rows come back in request order, carrying only the mix column.
    assert mix.__getitems__([7, 0, 4, 6, 3]) == [
        {"body": "b1"},
        {"body": "a0"},
        {"body": "a1"},
        {"body": "b0"},
        {"body": "a0"},
    ]
    assert mix[5] == {"body": "a2"}
    assert mix.__getitems__([]) == []
    for index in (-1, 8):
        with pytest.raises(IndexError):
            mix[index]


def test_mix_reads_pinned_versions_and_live_rows(tmp_path: Path) -> None:
    uri = str(tmp_path / "text")
    lance.write_dataset(pa.table({"text": ["v1-0", "v1-1"]}), uri)
    lance.write_dataset(pa.table({"text": ["v2-0"]}), uri, mode="append")
    lance.dataset(uri).delete("text = 'v1-0'")

    def read(version: int) -> list[str]:
        source = MixSource(dataset=DatasetConfig(uri=uri, version=version))
        mix = open_mix(MixConfig(sources=(source,)))
        return [row["text"] for row in mix.__getitems__(list(range(len(mix))))]

    assert read(1) == ["v1-0", "v1-1"]
    assert read(2) == ["v1-0", "v1-1", "v2-0"]
    assert read(3) == ["v1-1", "v2-0"]  # Version 3 deleted a row: indices cover live rows only.


def test_mix_reads_the_version_a_tag_named_when_opened(tmp_path: Path) -> None:
    uri = str(tmp_path / "text")
    lance.write_dataset(pa.table({"text": ["v1-0", "v1-1"]}), uri)
    lance.write_dataset(pa.table({"text": ["v2-0", "v2-1"]}), uri, mode="overwrite")
    lance.dataset(uri).tags.create("clean", 1)
    mix = open_mix(MixConfig(sources=(MixSource(dataset=DatasetConfig(uri=uri, version="clean")),)))
    lance.dataset(uri).tags.update("clean", 2)
    assert mix.__getitems__([0, 1]) == [{"text": "v1-0"}, {"text": "v1-1"}]


def test_mix_survives_pickling_for_spawned_workers(tmp_path: Path) -> None:
    lance.write_dataset(pa.table({"text": ["a", "b"]}), tmp_path / "text")
    source = MixSource(dataset=DatasetConfig(uri=str(tmp_path / "text"), version=1), passes=2)
    mix = open_mix(MixConfig(sources=(source,)))
    assert pickle.loads(pickle.dumps(mix)).__getitems__([3, 0]) == [{"text": "b"}, {"text": "a"}]


def test_resumed_mix_batches_match_the_tail_of_an_uncut_run(tmp_path: Path) -> None:
    lance.write_dataset(pa.table({"text": [f"a{row}" for row in range(5)]}), tmp_path / "a")
    lance.write_dataset(pa.table({"text": [f"b{row}" for row in range(3)]}), tmp_path / "b")
    mix = open_mix(
        MixConfig(
            sources=(
                MixSource(dataset=DatasetConfig(uri=str(tmp_path / "a"), version=1)),
                MixSource(dataset=DatasetConfig(uri=str(tmp_path / "b"), version=1), passes=3),
            )
        )
    )
    uncut = [
        mix.__getitems__(batch)
        for batch in BasicBatchSampler(batch_size=3, dataset_size=len(mix), seed=5)
    ]
    # Batches mix both sources, so every cursor resumes across a source boundary.
    assert {row["text"][0] for row in uncut[0] + uncut[1]} == {"a", "b"}
    for cursor in range(len(uncut) + 1):
        sampler = BasicBatchSampler(
            batch_size=3, dataset_size=len(mix), seed=5, batch_cursor=cursor
        )
        assert [mix.__getitems__(batch) for batch in sampler] == uncut[cursor:]


def test_one_source_mix_reads_exactly_like_its_dataset(tmp_path: Path) -> None:
    uri = str(tmp_path / "text")
    lance.write_dataset(pa.table({"text": ["a b", "b c", "c a", "a"]}), uri)
    config = DatasetConfig(uri=uri, version=1)
    plain = get_dataset(config)
    mix = open_mix(MixConfig(sources=(MixSource(dataset=config),)))
    assert len(mix) == len(plain) == 4
    indices = [2, 0, 3, 1, 2]
    assert mix.__getitems__(indices) == plain.__getitems__(indices)


def test_invalid_mixes_are_rejected() -> None:
    with pytest.raises(ValueError, match="passes"):
        MixSource(dataset=DatasetConfig(uri="/offline/text.lance", version=1), passes=0)
    with pytest.raises(ValueError, match="at least one source"):
        MixConfig(sources=())


def write(path: Path, texts: list[str], column: str = "text", rows_per_file: int = 7) -> str:
    lance.write_dataset(pa.table({column: texts}), path, max_rows_per_file=rows_per_file)
    return str(path)


def two_source_stream(tmp_path: Path, block_rows: int = 8) -> MixStream:
    """Two sources over several fragments: `a` with deleted rows, `b` read twice from `content`."""
    a = write(tmp_path / "a", [f"a{row}" for row in range(40)])
    lance.dataset(a).delete("text IN ('a3', 'a4', 'a20')")
    b = write(tmp_path / "b", [f"b{row}" for row in range(13)], column="content", rows_per_file=5)
    return open_stream(
        MixStreamConfig(
            sources=(
                MixSource(dataset=DatasetConfig(uri=a, version=2)),
                MixSource(dataset=DatasetConfig(uri=b, version=1), passes=2, column="content"),
            ),
            column="body",
            block_rows=block_rows,
        )
    )


LLAMA, DEEPSEEK = "llama@1", "deepseek@1"


def test_manifest_shares_come_exactly_from_counts_and_passes(tmp_path: Path) -> None:
    manifest = MixManifest.pin(
        (
            ManifestSource(uri="a", version=3, rows=10, passes=2, tokens={LLAMA: 90, DEEPSEEK: 70}),
            ManifestSource(
                uri="b", tag="clean", version=1, rows=5, tokens={LLAMA: 15, DEEPSEEK: 25}
            ),
        ),
        counts="receipts",
    )
    # A row of n tokens gives n + 1 targets, read `passes` times.
    assert manifest.targets == {LLAMA: 2 * 100 + 20, DEEPSEEK: 2 * 80 + 30}
    assert manifest.shares[LLAMA] == (200 / 220, 20 / 220)
    for shares in manifest.shares.values():
        assert sum(shares) == pytest.approx(1)
    assert manifest.recipe == (
        MixSource(dataset=DatasetConfig(uri="a", version=3), passes=2),
        MixSource(dataset=DatasetConfig(uri="b", version="clean")),
    )

    path = tmp_path / "manifest.json"
    path.write_text(manifest.model_dump_json(indent=1))
    loaded = MixManifest.load(path)
    assert loaded == manifest
    assert loaded.digest == manifest.digest
    edited = manifest.model_dump(mode="json")
    # Key order does not change the digest; any value does.
    assert MixManifest.model_validate(dict(reversed(edited.items()))).digest == manifest.digest
    assert MixManifest.pin(manifest.sources, counts="other").digest != manifest.digest

    edited["shares"][LLAMA] = [0.5, 0.5]
    with pytest.raises(ValueError, match="differ from what its sources give"):
        MixManifest.model_validate(edited)
    with pytest.raises(ValueError, match="at least one source"):
        MixManifest.pin((), counts="receipts")
    with pytest.raises(ValueError, match="no targets"):
        MixManifest.pin((ManifestSource(uri="a", version=1, rows=0, tokens={LLAMA: 0}),), "c")
    for tokens in ({}, {LLAMA: -5}):
        with pytest.raises(ValueError, match="tokens"):
            ManifestSource(uri="a", version=1, rows=10, tokens=tokens)
    with pytest.raises(ValueError, match="same tokenizers"):
        MixManifest.pin(
            (
                ManifestSource(uri="a", version=1, rows=1, tokens={LLAMA: 1}),
                ManifestSource(uri="b", version=1, rows=1, tokens={DEEPSEEK: 1}),
            ),
            counts="receipts",
        )


def test_a_manifest_refuses_a_moved_tag_changed_rows_or_another_recipe(tmp_path: Path) -> None:
    uri = write(tmp_path / "text", [f"t{row}" for row in range(9)])
    lance.dataset(uri).tags.create("clean", 1)

    def pinned(rows: int = 9, passes: int = 1) -> MixManifest:
        source = ManifestSource(
            uri=uri, tag="clean", version=1, rows=rows, passes=passes, tokens={LLAMA: 9}
        )
        return MixManifest.pin((source,), counts="receipts")

    manifest = pinned()
    mix = open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest)
    assert len(mix) == 9
    assert mix.manifest == manifest.digest
    assert open_stream(MixStreamConfig(sources=manifest.recipe)).manifest is None

    with pytest.raises(ValueError, match="manifest pins version 1 with 10"):
        open_stream(MixStreamConfig(sources=pinned(rows=10).recipe), manifest=pinned(rows=10))
    with pytest.raises(ValueError, match="differ from the manifest"):
        open_stream(MixStreamConfig(sources=pinned(passes=2).recipe), manifest=manifest)

    # A manifest whose counts were changed in place no longer matches its own totals.
    stale = pinned()
    stale.sources[0].tokens[LLAMA] = 1
    with pytest.raises(ValueError, match="differ from what its sources give"):
        open_stream(MixStreamConfig(sources=stale.recipe), manifest=stale)

    lance.dataset(uri).delete("text = 't0'")
    lance.dataset(uri).tags.update("clean", 2)
    with pytest.raises(ValueError, match="opens version 2 with 8 kept rows"):
        open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest)


def rank_batches(
    mix: MixStream,
    monkeypatch: pytest.MonkeyPatch,
    *,
    rank: int = 0,
    world_size: int = 1,
    workers: int = 0,
    batch_size: int = 1,
    seed: int = 0,
    skip: int = 0,
) -> list[list[str]]:
    """Read one rank's batches the way a `DataLoader` takes them from its workers in turn."""
    batches = mix.batches(
        batch_size=batch_size,
        seed=seed,
        rank=rank,
        world_size=world_size,
        workers=workers,
        skip=skip,
    )
    per_worker = []
    for worker in range(max(workers, 1)):
        info = SimpleNamespace(id=worker, num_workers=workers) if workers else None
        monkeypatch.setattr(streaming, "get_worker_info", lambda info=info: info)
        per_worker.append([[row["body"] for row in batch] for batch in batches])
    merged = []
    for index in range(max(len(rows) for rows in per_worker)):
        merged.extend(rows[index] for rows in per_worker if index < len(rows))
    assert len(merged) == len(batches)
    return merged


@pytest.mark.parametrize("world_size, workers", [(1, 0), (1, 3), (2, 2), (3, 1)])
def test_ranks_and_workers_read_every_kept_row_once_per_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world_size: int, workers: int
) -> None:
    mix = two_source_stream(tmp_path)
    assert len(mix) == 37 + 2 * 13
    rows = []
    for rank in range(world_size):
        batches = rank_batches(mix, monkeypatch, rank=rank, world_size=world_size, workers=workers)
        rows += [text for batch in batches for text in batch]

    expected = Counter({f"a{row}": 1 for row in range(40) if row not in (3, 4, 20)})
    expected.update({f"b{row}": 2 for row in range(13)})
    assert not Counter(rows) - expected  # No row is read more often than its passes.
    # Every stream stops with the shortest one, whose slice of each pass may be a row short.
    streams = world_size * max(workers, 1)
    steps = mix.steps(batch_size=1, world_size=world_size, workers=workers)
    assert len(rows) == streams * steps // max(workers, 1)
    assert len(mix) - len(rows) < streams * 3
    if streams == 1:
        assert Counter(rows) == expected


def test_ranks_take_equal_steps_and_drop_only_the_partial_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mix = two_source_stream(tmp_path)
    steps = mix.steps(batch_size=4, world_size=2, workers=2)
    rows = []
    for rank in range(2):
        batches = rank_batches(mix, monkeypatch, rank=rank, world_size=2, workers=2, batch_size=4)
        assert len(batches) == steps
        assert all(len(batch) == 4 for batch in batches)
        rows += [text for batch in batches for text in batch]

    # Four streams of 15 or 16 rows hold three whole batches each; 63 - 48 rows are dropped.
    assert steps == 6
    assert len(rows) == 48
    assert max(Counter(rows).values()) <= 2


def test_blocks_hold_each_sources_share_and_sources_end_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = write(tmp_path / "a", [f"a{row}" for row in range(60)])
    b = write(tmp_path / "b", [f"b{row}" for row in range(30)])
    mix = open_stream(
        MixStreamConfig(
            sources=(
                MixSource(dataset=DatasetConfig(uri=a, version=1)),
                MixSource(dataset=DatasetConfig(uri=b, version=1)),
            ),
            column="body",
            block_rows=10,
        )
    )
    rows = [batch[0] for batch in rank_batches(mix, monkeypatch)]
    for start in range(0, 90, 10):
        shares = Counter(text[0] for text in rows[start : start + 10])
        assert shares["a"] in (6, 7) and shares["b"] in (3, 4)
    # The last block still holds both sources.
    assert {text[0] for text in rows[80:]} == {"a", "b"}


def test_passes_read_fragments_front_to_back_in_a_new_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = write(tmp_path / "text", [f"{row:02d}" for row in range(30)], rows_per_file=5)
    mix = open_stream(
        MixStreamConfig(
            sources=(MixSource(dataset=DatasetConfig(uri=uri, version=1), passes=2),),
            column="body",
            block_rows=1,  # One-row blocks leave the read order unshuffled.
            fragment_lanes=1,
        )
    )
    rows = [int(batch[0]) for batch in rank_batches(mix, monkeypatch, seed=3)]
    first, second = rows[:30], rows[30:]
    assert sorted(first) == sorted(second) == list(range(30))
    assert first != second
    for read in (first, second):
        fragments = [read[start : start + 5] for start in range(0, 30, 5)]
        assert all(part == list(range(part[0], part[0] + 5)) for part in fragments)
        assert [part[0] for part in fragments] != list(range(0, 30, 5))


def test_pass_remainders_rotate_over_streams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = write(tmp_path / "text", ["x0", "x1", "x2"])
    mix = open_stream(
        MixStreamConfig(
            sources=(MixSource(dataset=DatasetConfig(uri=uri, version=1), passes=100),),
            column="body",
        )
    )
    # Slices of 1 and 2 rows alternate, so neither stream is 100 rows shorter.
    assert [sum(map(sum, mix.lane_rows(stream, 2))) for stream in (0, 1)] == [150, 150]
    rows = [text for batch in rank_batches(mix, monkeypatch, workers=2) for text in batch]
    assert Counter(rows) == {"x0": 100, "x1": 100, "x2": 100}


def test_remainders_rotate_over_sources_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = tuple(
        MixSource(dataset=DatasetConfig(uri=write(tmp_path / f"s{k}", [f"s{k}"]), version=1))
        for k in range(4)
    )
    mix = open_stream(MixStreamConfig(sources=sources, column="body"))
    # Each one-row source gives its row to a different one of the four streams.
    assert mix.steps(batch_size=1, world_size=1, workers=4) == 4
    rows = [text for batch in rank_batches(mix, monkeypatch, workers=4) for text in batch]
    assert sorted(rows) == ["s0", "s1", "s2", "s3"]


def test_remainders_balance_streams_whatever_the_fragment_sizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = write(tmp_path / "text", [f"{row:02d}" for row in range(30)], rows_per_file=3)
    # Fragments of one and two rows in turn, which a rotation by fragment index would give
    # all to one stream.
    gone = [f"'{3 * k + j:02d}'" for k in range(10) for j in range(2 - k % 2)]
    lance.dataset(uri).delete(f"text IN ({', '.join(gone)})")
    mix = open_stream(
        MixStreamConfig(
            sources=(MixSource(dataset=DatasetConfig(uri=uri, version=2)),), column="body"
        )
    )
    assert sorted(sum(map(sum, mix.lane_rows(stream, 2))) for stream in (0, 1)) == [7, 8]
    rows = [text for batch in rank_batches(mix, monkeypatch, workers=2) for text in batch]
    assert len(rows) == 14 and len(set(rows)) == 14


def test_lanes_feed_a_block_from_several_fragments_each_read_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = write(tmp_path / "text", [f"{row:03d}" for row in range(160)], rows_per_file=10)
    rows = []
    for lanes in (1, 4):
        mix = open_stream(
            MixStreamConfig(
                sources=(MixSource(dataset=DatasetConfig(uri=uri, version=1), passes=2),),
                column="body",
                block_rows=8,
                fragment_lanes=lanes,
            )
        )
        rows.append([int(batch[0]) for batch in rank_batches(mix, monkeypatch, seed=3)])
    one, four = rows
    assert Counter(four) == Counter(one) == {row: 2 for row in range(160)}
    # A block of 8 rows comes from one or two fragments of 10 with one lane, from four with four.
    assert (
        max(len({row // 10 for row in one[start : start + 8]}) for start in range(0, 320, 8)) <= 2
    )
    assert (
        min(len({row // 10 for row in four[start : start + 8]}) for start in range(0, 320, 8)) == 4
    )
    # Each lane reads its stretch front to back: within a pass, a fragment's rows in one
    # block all come before its rows in any later block (the order inside a block is shuffled).
    for read in (four[:160], four[160:]):
        blocks = [read[start : start + 8] for start in range(0, 160, 8)]
        for fragment in range(16):
            seen = [[r for r in block if r // 10 == fragment] for block in blocks]
            seen = [rows for rows in seen if rows]
            rows = sorted(row for block in seen for row in block)
            assert rows == list(range(fragment * 10, fragment * 10 + 10))
            assert all(max(a) < min(b) for a, b in pairwise(seen))


def test_every_stream_reads_a_stretch_of_every_fragment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = write(tmp_path / "text", [f"{row:02d}" for row in range(40)], rows_per_file=10)
    mix = open_stream(
        MixStreamConfig(
            sources=(MixSource(dataset=DatasetConfig(uri=uri, version=1)),),
            column="body",
            fragment_lanes=1,
        )
    )
    batches = mix.batches(batch_size=1, seed=0, rank=0, world_size=1, workers=2)
    for worker in range(2):
        info = SimpleNamespace(id=worker, num_workers=2)
        monkeypatch.setattr(streaming, "get_worker_info", lambda info=info: info)
        rows = [int(batch[0]["body"]) for batch in batches]
        assert {row // 10 for row in rows} == {0, 1, 2, 3}
        assert len(rows) == 20  # Half of each fragment: five rows of each of the four.


def test_a_failed_read_resumes_from_the_row_it_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mix = two_source_stream(tmp_path)
    expected = rank_batches(mix, monkeypatch, workers=2)
    read = lance.fragment.LanceFragment.to_batches
    failures = iter(range(3))

    def flaky(fragment, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        batches = read(fragment, *args, **kwargs)
        if next(failures, None) is None:
            yield from batches
            return
        # Serve one row, then drop the connection.
        yield next(iter(batches)).slice(0, 1)
        raise OSError("connection reset")

    monkeypatch.setattr(lance.fragment.LanceFragment, "to_batches", flaky)
    monkeypatch.setattr(streaming.time, "sleep", lambda seconds: None)
    assert rank_batches(mix, monkeypatch, workers=2) == expected


def test_seed_fixes_the_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mix = two_source_stream(tmp_path)
    first = rank_batches(mix, monkeypatch, workers=2, batch_size=3, seed=1)
    assert rank_batches(mix, monkeypatch, workers=2, batch_size=3, seed=1) == first
    assert rank_batches(mix, monkeypatch, workers=2, batch_size=3, seed=2) != first
    # Any Trainer seed works, negative ones included.
    negative = rank_batches(mix, monkeypatch, workers=2, batch_size=3, seed=-1)
    assert negative == rank_batches(mix, monkeypatch, workers=2, batch_size=3, seed=-1)
    restored = pickle.loads(pickle.dumps(mix))
    assert rank_batches(restored, monkeypatch, workers=2, batch_size=3, seed=1) == first


@pytest.mark.parametrize("world_size, workers", [(1, 0), (2, 3)])
def test_resume_yields_the_tail_of_an_uncut_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, world_size: int, workers: int
) -> None:
    mix = two_source_stream(tmp_path, block_rows=5)
    for rank in range(world_size):
        options = {"rank": rank, "world_size": world_size, "workers": workers, "batch_size": 2}
        uncut = rank_batches(mix, monkeypatch, **options)
        for skip in range(len(uncut) + 1):
            assert rank_batches(mix, monkeypatch, skip=skip, **options) == uncut[skip:]


def test_a_loader_with_another_worker_count_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mix = two_source_stream(tmp_path)
    batches = mix.batches(batch_size=2, seed=0, rank=0, world_size=1, workers=2)
    monkeypatch.setattr(streaming, "get_worker_info", lambda: SimpleNamespace(id=0, num_workers=3))
    with pytest.raises(RuntimeError, match="2 loader workers"):
        next(iter(batches))


def test_tags_are_pinned_to_the_version_planned(tmp_path: Path) -> None:
    uri = write(tmp_path / "text", ["a", "b"])
    lance.dataset(uri).tags.create("clean", 1)
    mix = open_stream(
        MixStreamConfig(sources=(MixSource(dataset=DatasetConfig(uri=uri, version="clean")),))
    )
    assert mix.sources[0].version == 1
    assert len(mix) == 2


def test_invalid_streams_are_rejected() -> None:
    with pytest.raises(ValueError, match="at least one source"):
        MixStreamConfig(sources=())
    source = MixSource(dataset=DatasetConfig(uri="/offline/text.lance", version=1))
    with pytest.raises(ValueError, match="block_rows"):
        MixStreamConfig(sources=(source,), block_rows=0)
    with pytest.raises(ValueError, match="fragment_lanes"):
        MixStreamConfig(sources=(source,), fragment_lanes=0)


def stream_trainer(
    mix: MixStream,
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    workers: int,
) -> StreamTrainer:
    return StreamTrainer(
        config=TrainerConfig(
            run_name="mix-stream",
            input_column="text",
            batch_size=2,
            pack_sequences=False,
            optimizer_config=AdamWConfig(lr=0.01, betas=(0.9, 0.95)),
            lr_scheduler_config=LRSchedulerConfig(
                schedule=[LRScheduleSegment(start=0, end=1.0, start_ratio=1.0, end_ratio=0.1)]
            ),
            dataloader_num_workers=workers,
            dataloader_prefetch_factor=1 if workers else None,
            wandb_project="offline-test",
            wandb_mode="disabled",
            output_dir=str(tmp_path / "checkpoints"),
            save_steps=4,
        ),
        model=Olmo2(config),
        tokenizer=tokenizer,
        mix=mix,
    )


def letters_mix(tmp_path: Path, block_rows: int = 4) -> MixStream:
    words = "abcd"
    texts = [f"{words[row % 4]} {words[row // 4 % 4]}" for row in range(21)]
    uri = write(tmp_path / "letters", texts, rows_per_file=4)
    return open_stream(
        MixStreamConfig(
            sources=(MixSource(dataset=DatasetConfig(uri=uri, version=1)),),
            block_rows=block_rows,
        )
    )


def test_stream_trainer_resumes_mid_stream_and_keeps_its_loader_settings(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)
    trainer = stream_trainer(mix, config, tokenizer, tmp_path, workers=2)
    # Two streams of 10 and 11 rows give five batches of two each; one row is not read.
    assert trainer.total_steps == 10

    uncut = [batch["input_ids"] for batch in trainer._get_training_dataloader()]
    assert len(uncut) == 10
    for skip in (1, 4, 9):
        resumed = [batch["input_ids"] for batch in trainer._get_training_dataloader(skip)]
        assert all(torch.equal(a, b) for a, b in zip(resumed, uncut[skip:], strict=True))

    manager = trainer.checkpoint_manager
    assert manager is not None
    manager.save_model(0, trainer.model, training_state=trainer.state_dict(), blocking=True)
    checkpoint = trainer.output_dir / "checkpoint-0"

    def load() -> None:
        assert manager is not None
        trainer.load_state_dict(
            manager.load_checkpoint(
                checkpoint, trainer.model, validate_state=trainer.validate_state_dict
            )
        )

    load()  # The same settings resume.
    trainer.dataloader_num_workers = 1
    with pytest.raises(ValueError, match="loader workers"):
        load()
    trainer.dataloader_num_workers = 2
    trainer.mix = MixStream(replace(mix.config, block_rows=8), mix.sources)
    with pytest.raises(ValueError, match="block rows"):
        load()
    # Another column of the same rows keeps every count, but not the recipe.
    trainer.mix = MixStream(mix.config, [replace(mix.sources[0], column="other")])
    with pytest.raises(ValueError, match="recipe"):
        load()
    trainer.mix = MixStream(replace(mix.config, fragment_lanes=2), mix.sources)
    with pytest.raises(ValueError, match="lanes"):
        load()
    # The same rows under another manifest were counted as something else.
    trainer.mix = MixStream(mix.config, mix.sources, manifest="another manifest")
    with pytest.raises(ValueError, match="manifest"):
        load()
    trainer._init_wandb_tracker()
    assert trainer.run is not None
    assert trainer.run.config["mix_manifest"] == "another manifest"
    # A checkpoint from before lanes split the streams otherwise, so it is refused.
    state = trainer.state_dict()
    del state["config"]["stream_fragment_lanes"]
    trainer.mix = MixStream(replace(mix.config, fragment_lanes=1), mix.sources)
    with pytest.raises(ValueError, match="lanes"):
        trainer.validate_state_dict(state)


def test_stream_trainer_trains_every_planned_step(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    trainer = stream_trainer(letters_mix(tmp_path), config, tokenizer, tmp_path, workers=0)
    assert trainer.total_steps == 10  # One stream of 21 rows: ten batches of two.
    trainer.train()
    assert int(trainer.state.step.item()) == 10
