from __future__ import annotations

import functools
import hashlib
import itertools
import json
import pickle
from collections import Counter
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace
from typing import TYPE_CHECKING

import lance
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import torch

from flock.training.core.attention import AttentionInterface
from flock.training.core.datasets.samplers import BasicBatchSampler
from flock.training.core.datasets.utils import Batch, DatasetConfig, get_dataset
from flock.training.core.lr_scheduler import LRSchedulerConfig, LRScheduleSegment
from flock.training.core.models.olmo2 import Olmo2
from flock.training.core.optimizers import AdamWConfig
from flock.training.core.trainer import TrainerConfig
from flock.training.experiments.mix import (
    LabelMask,
    LabelRule,
    ManifestSource,
    MixConfig,
    MixManifest,
    MixSource,
    MixStream,
    MixStreamConfig,
    StreamTrainer,
    drop_rows,
    open_mix,
    open_stream,
    streaming,
)
from flock.training.experiments.mix.trainer import split_packed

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
    micro_batches: int = 1,
) -> list[list[str]]:
    """Read one rank's batches the way a `DataLoader` takes them from its workers in turn."""
    batches = mix.batches(
        batch_size=batch_size,
        seed=seed,
        rank=rank,
        world_size=world_size,
        workers=workers,
        skip=skip,
        micro_batches=micro_batches,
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


@pytest.mark.parametrize("world_size, micro_batches, workers", [(1, 2, 0), (1, 4, 2), (2, 2, 3)])
def test_micro_batches_join_the_batches_of_the_wider_runs_ranks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    world_size: int,
    micro_batches: int,
    workers: int,
) -> None:
    mix = two_source_stream(tmp_path, block_rows=5)
    wide = world_size * micro_batches
    for rank in range(world_size):
        options = {"rank": rank, "world_size": world_size, "workers": workers, "batch_size": 2}
        joined = rank_batches(mix, monkeypatch, micro_batches=micro_batches, **options)
        parts = [
            rank_batches(
                mix,
                monkeypatch,
                rank=rank * micro_batches + part,
                world_size=wide,
                workers=workers,
                batch_size=2,
            )
            for part in range(micro_batches)
        ]
        assert joined == [list(itertools.chain(*batches)) for batches in zip(*parts, strict=True)]
        assert len(joined) == mix.steps(batch_size=2, world_size=wide, workers=workers)
        for skip in (1, len(joined) - 1):
            resumed = rank_batches(
                mix, monkeypatch, micro_batches=micro_batches, skip=skip, **options
            )
            assert resumed == joined[skip:]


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


def test_balancing_ranks_needs_packed_documents(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)
    trainer = stream_trainer(mix, config, tokenizer, tmp_path, workers=0)
    with pytest.raises(ValueError, match="pack_sequences"):
        StreamTrainer(
            config=trainer.config,
            model=Olmo2(config),
            tokenizer=tokenizer,
            mix=mix,
            balance_ranks=True,
        )


def test_a_manifest_without_masks_keeps_the_digest_it_had_before_masks() -> None:
    manifest = MixManifest.pin(
        (
            ManifestSource(uri="a", version=3, rows=10, passes=2, tokens={"llama@1": 90}),
            ManifestSource(uri="b", tag="clean", version=1, rows=5, tokens={"llama@1": 15}),
        ),
        counts="receipts",
    )
    # As computed by the code before label masks; 375's manifest of record depends on it.
    assert manifest.digest == "c06354d39445c2e7be93dcb1111c73e1eae23700b7c81c321f385fc123f54b59"


WORDS = "abcd"


def labelled(tmp_path: Path) -> tuple[str, list[str], np.ndarray, list[str], np.ndarray]:
    """A dataset of 30 letter rows with two deleted, its label table and its counts table.

    Returns the dataset, the kept texts, their scores (one null, as NaN), topics and tokens.
    """
    texts = [f"{WORDS[row % 4]} {WORDS[row // 4 % 4]}" for row in range(32)]
    uri = write(tmp_path / "data", [f"{t} {row}" for row, t in enumerate(texts)], rows_per_file=6)
    # Deleted rows make ordinals differ from physical offsets in two fragments.
    lance.dataset(uri).delete("text IN ('b a 1', 'c c 26')")
    kept = lance.dataset(uri).to_table()["text"].to_pylist()
    scores = np.linspace(0.0, 1.0, len(kept), dtype=np.float32)
    topics = [["Health", "Science", "Games"][row % 3] for row in range(len(kept))]
    tokens = np.arange(len(kept), dtype=np.int32) + 2

    labels = tmp_path / "labels"
    labels.mkdir()
    files = {}
    for part, low in enumerate(range(0, len(kept), 11)):
        high = min(low + 11, len(kept))
        name = f"{part:05d}.parquet"
        score = pa.array(scores[low:high]).to_pylist()
        if low == 0:
            score[3] = None
        pq.write_table(
            pa.table(
                {
                    "row": np.arange(low, high, dtype=np.int64),
                    "score": pa.array(score, pa.float32()),
                    "topic": topics[low:high],
                }
            ),
            labels / name,
        )
        files[name] = hashlib.sha256((labels / name).read_bytes()).hexdigest()
    (labels / "receipt.json").write_text(
        json.dumps({"copy": uri, "copy_version": 2, "files": files})
    )

    counts = tmp_path / "counts" / "fragments"
    counts.mkdir(parents=True)
    (counts.parent / "receipt.json").write_text(json.dumps({"local": uri, "local_version": 2}))
    for part, low in enumerate(range(0, len(kept), 7)):
        high = min(low + 7, len(kept))
        rows = np.arange(low, high, dtype=np.int64)
        pq.write_table(
            pa.table({"row": rows, "llama": tokens[low:high]}), counts / f"{part:05d}.parquet"
        )
    scores = scores.astype(np.float64)
    scores[3] = np.nan
    return uri, kept, scores, topics, tokens


def test_a_label_rule_keeps_exactly_the_rows_it_names(tmp_path: Path) -> None:
    uri, texts, scores, topics, _ = labelled(tmp_path)
    labels, exclude = str(tmp_path / "labels"), str(tmp_path / "score.npy")
    rule = LabelRule(column="score", op=">=", value=0.5)
    mask = LabelMask.resolve(uri, 2, labels, rule, exclude)

    kept = scores >= 0.5  # NaN, the null score, fails.
    assert not kept[3]
    dropped = np.load(exclude)
    assert dropped.dtype == np.int64
    assert dropped.tolist() == np.flatnonzero(~kept).tolist()
    assert (mask.rows, mask.kept) == (len(texts), int(kept.sum()))
    assert LabelMask.model_validate_json((tmp_path / "score.json").read_text()) == mask
    mask.check()

    clone = drop_rows(uri, 2, dropped, str(tmp_path / "clone"), reason="test")
    read = lance.dataset(str(tmp_path / "clone"), version=clone).to_table()["text"].to_pylist()
    assert read == [text for text, keep in zip(texts, kept, strict=True) if keep]
    assert lance.dataset(uri).version == 2  # The original is untouched.

    topic = LabelRule(column="topic", values=("Games", "Health"))
    LabelMask.resolve(uri, 2, labels, topic, str(tmp_path / "topic.npy"))
    # A rule on the ordinal itself reads the column once.
    LabelMask.resolve(uri, 2, labels, LabelRule(column="row", op="<", value=5), exclude)
    assert np.load(exclude).tolist() == list(range(5, len(texts)))
    named = [row for row, name in enumerate(topics) if name not in ("Games", "Health")]
    assert np.load(tmp_path / "topic.npy").tolist() == named
    # Integer labels beside a null keep their exact values.
    table = pa.table({"code": pa.array([2**53, 2**53 + 1, None], pa.int64())})
    # A kept value outside the column's type cannot break the rule, nor can an all-null column.
    small = pa.table({"code": pa.array([1, 2, None], pa.int8())})
    assert LabelRule(column="code", values=(300, 1)).keep(small).tolist() == [True, False, False]
    nulls = pa.table({"code": pa.nulls(2)})
    big = pa.table({"code": pa.array([2**53 + 1], pa.int64())})
    assert LabelRule(column="code", op=">", value=0).keep(big).tolist() == [True]
    assert LabelRule(column="code", values=(1,)).keep(nulls).tolist() == [False, False]
    assert LabelRule(column="code", values=(2**53 + 1,)).keep(table).tolist() == [
        False,
        True,
        False,
    ]
    # The null score fails `!=` too, though NaN differs from every number.
    LabelMask.resolve(uri, 2, labels, LabelRule(column="score", op="!=", value=9), exclude)
    assert np.load(exclude).tolist() == [3]
    # Every row dropped empties whole fragments.
    everything = LabelRule(column="score", op=">", value=2)
    LabelMask.resolve(uri, 2, labels, everything, str(tmp_path / "none.npy"))
    empty = drop_rows(uri, 2, np.load(tmp_path / "none.npy"), str(tmp_path / "empty"), "test")
    assert lance.dataset(str(tmp_path / "empty"), version=empty).count_rows() == 0

    with pytest.raises(ValueError, match="either op and value"):
        LabelRule(column="score", op=">=")
    with pytest.raises(ValueError, match="either op and value"):
        LabelRule(column="score", op=">=", value=1, values=("a",))
    with pytest.raises(ValueError, match="local"):
        LabelMask.resolve("s3://bucket/data", 2, labels, rule, exclude)
    with pytest.raises(ValueError, match="over"):
        LabelMask.resolve(uri, 2, labels, rule, str(tmp_path / "labels" / "receipt.npy"))
    # Version 1 holds other rows, so the receipt naming version 2 refuses it.
    with pytest.raises(ValueError, match="at version 2"):
        LabelMask.resolve(uri, 1, labels, rule, exclude)
    for bad in (
        np.array([4, 2]),
        np.array([2, 1], dtype=np.uint32),
        np.array([[1]]),
        np.array([0.5]),
    ):
        with pytest.raises(ValueError, match="ascending"):
            drop_rows(uri, 2, bad, str(tmp_path / "unsorted"), "test")
    # Narrow ordinals work past their own range of fragment starts.
    narrow = drop_rows(uri, 2, np.array([0, 1], dtype=np.uint8), str(tmp_path / "narrow"), "test")
    assert lance.dataset(str(tmp_path / "narrow"), version=narrow).count_rows() == 28
    # The keep form holds the rows the drop form drops, across fragments, and none or all of them.
    held = drop_rows(uri, 2, dropped, str(tmp_path / "held"), "test", keep=True)
    read = lance.dataset(str(tmp_path / "held"), version=held).to_table()["text"].to_pylist()
    assert read == [text for text, keep in zip(texts, kept, strict=True) if not keep]
    none = drop_rows(uri, 2, np.array([], dtype=np.int64), str(tmp_path / "held0"), "t", keep=True)
    assert lance.dataset(str(tmp_path / "held0"), version=none).count_rows() == 0
    every = np.arange(len(texts))
    whole = drop_rows(uri, 2, every, str(tmp_path / "held1"), "test", keep=True)
    assert lance.dataset(str(tmp_path / "held1"), version=whole).count_rows() == len(texts)
    with pytest.raises(ValueError, match="local path"):
        drop_rows(uri, 2, dropped, "s3://bucket/clone", "test")
    pq.write_table(pa.table({"row": [0]}), tmp_path / "labels" / "00000.parquet")
    with pytest.raises(ValueError, match="differs from its receipt"):
        LabelMask.resolve(uri, 2, labels, rule, exclude)


def masked_mix(tmp_path: Path, rule: LabelRule, name: str, passes: int = 1) -> MixManifest:
    uri = str(tmp_path / "data")
    mask = LabelMask.resolve(uri, 2, str(tmp_path / "labels"), rule, str(tmp_path / f"{name}.npy"))
    source = ManifestSource.masked(
        mask,
        dest=str(tmp_path / name),
        counts=str(tmp_path / "counts"),
        tokenizers={LLAMA: "llama", DEEPSEEK: "llama"},
        passes=passes,
    )
    return MixManifest.pin((source,), counts="counts")


def test_kept_targets_are_the_sum_over_kept_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, texts, scores, _, tokens = labelled(tmp_path)
    manifest = masked_mix(tmp_path, LabelRule(column="score", op="<", value=0.4), "low", passes=2)

    kept = scores < 0.4
    (source,) = manifest.sources
    assert source.rows == kept.sum()
    # Two tokenizers may share one counts column.
    assert source.tokens == dict.fromkeys((LLAMA, DEEPSEEK), int(tokens[kept].sum()))
    assert manifest.targets[LLAMA] == 2 * int((tokens[kept] + 1).sum())

    config = MixStreamConfig(sources=manifest.recipe, column="body")
    mix = open_stream(config, manifest=manifest)
    assert mix.manifest == manifest.digest
    rows = [text for batch in rank_batches(mix, monkeypatch) for text in batch]
    assert Counter(rows) == {text: 2 for text, keep in zip(texts, kept, strict=True) if keep}

    with pytest.raises(ValueError, match="counts 29 rows, the mask's labels 30"):
        bad = tmp_path / "short"
        (bad / "fragments").mkdir(parents=True)
        (bad / "receipt.json").write_bytes((tmp_path / "counts" / "receipt.json").read_bytes())
        frames = sorted((tmp_path / "counts" / "fragments").glob("*.parquet"))
        for path in frames[:-1]:
            (bad / "fragments" / path.name).write_bytes(path.read_bytes())
        last = pq.read_table(frames[-1])
        pq.write_table(last.slice(0, last.num_rows - 1), bad / "fragments" / frames[-1].name)
        assert source.mask is not None
        ManifestSource.masked(source.mask, str(tmp_path / "x"), str(bad), {LLAMA: "llama"})


def test_a_changed_mask_label_table_or_rule_is_refused(tmp_path: Path) -> None:
    labelled(tmp_path)
    manifest = masked_mix(tmp_path, LabelRule(column="score", op=">=", value=0.5), "high")
    config = MixStreamConfig(sources=manifest.recipe)
    open_stream(config, manifest=manifest)

    # A rule edited in the manifest no longer matches the record beside the mask.
    edited = manifest.model_dump(mode="json")
    edited["sources"][0]["mask"]["rule"]["value"] = 0.6
    with pytest.raises(ValueError, match="records another mask"):
        open_stream(config, manifest=MixManifest.model_validate(edited))

    exclude = tmp_path / "high.npy"
    original = exclude.read_bytes()
    np.save(exclude, np.load(exclude)[1:])
    with pytest.raises(ValueError, match="high.npy changed"):
        open_stream(config, manifest=manifest)
    exclude.write_bytes(original)

    # Another mask keeping as many rows passes every count, but did not build this clone.
    other = LabelMask.resolve(
        str(tmp_path / "data"),
        2,
        str(tmp_path / "labels"),
        LabelRule(column="score", op="<", value=0.52),
        str(tmp_path / "other.npy"),
    )
    assert other.kept == manifest.sources[0].rows
    edited = manifest.model_dump(mode="json")
    edited["sources"][0]["mask"] = other.model_dump(mode="json")
    with pytest.raises(ValueError, match="not built by this mask"):
        open_stream(config, manifest=MixManifest.model_validate(edited))

    with pytest.raises(ValueError, match="counts .* at version 3"):
        receipt = tmp_path / "counts" / "receipt.json"
        receipt.write_text(json.dumps({"local": str(tmp_path / "data"), "local_version": 3}))
        ManifestSource.masked(
            other, str(tmp_path / "y"), str(tmp_path / "counts"), {LLAMA: "llama"}
        )

    receipt = tmp_path / "labels" / "receipt.json"
    receipt.write_text(receipt.read_text() + " ")
    with pytest.raises(ValueError, match="receipt.json changed"):
        open_stream(config, manifest=manifest)


def test_a_resume_under_another_rule_is_refused(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    labelled(tmp_path)
    mixes = []
    for name, value in (("half", 0.5), ("third", 0.3)):
        manifest = masked_mix(tmp_path, LabelRule(column="score", op=">=", value=value), name)
        mixes.append(open_stream(MixStreamConfig(sources=manifest.recipe), manifest=manifest))
    trainer = stream_trainer(mixes[0], config, tokenizer, tmp_path, workers=0)
    manager = trainer.checkpoint_manager
    assert manager is not None
    manager.save_model(0, trainer.model, training_state=trainer.state_dict(), blocking=True)
    saved = manager.load_checkpoint(trainer.output_dir / "checkpoint-0", trainer.model)
    trainer.validate_state_dict(saved)

    trainer.mix = mixes[1]
    with pytest.raises(ValueError, match="manifest"):
        trainer.validate_state_dict(saved)


def packed(lengths: list[int]) -> Batch:
    """A packed batch of documents of `lengths` tokens with distinct ids and targets."""
    width = sum(lengths)
    ids = torch.arange(width)[None] % 6
    return {
        "input_ids": ids,
        "attention_mask": torch.ones_like(ids, dtype=torch.bool),
        "labels": (ids + 1) % 6,
        "position_ids": torch.cat([torch.arange(n) for n in lengths])[None],
        "cu_seq_lens": torch.tensor([0, *itertools.accumulate(lengths)], dtype=torch.int32),
    }


def test_split_packed_cuts_whole_documents_near_equal_shares() -> None:
    batch = packed([3, 1, 4, 1, 5, 2])
    parts = split_packed(batch, 3)
    # 16 tokens: cuts at the boundaries nearest 5.3 and 10.7, which are 4 and 9.
    assert [part["input_ids"].shape[1] for part in parts] == [4, 5, 7]
    for key in ("input_ids", "attention_mask", "labels", "position_ids"):
        assert torch.equal(torch.cat([part[key] for part in parts], dim=1), batch[key])
    assert [part["cu_seq_lens"].tolist() for part in parts] == [[0, 3, 4], [0, 4, 5], [0, 5, 7]]
    assert all(part["cu_seq_lens"].dtype == torch.int32 for part in parts)
    # Every part keeps a document, even where the nearest boundaries coincide.
    assert [p["input_ids"].shape[1] for p in split_packed(packed([1, 1, 14]), 3)] == [1, 1, 14]


def test_split_packed_fills_parts_without_targets_and_refuses_an_unpacked_batch() -> None:
    # Too few documents, or the collator's batch with no targets: every rank still runs 3 parts.
    no_targets = packed([1])
    del no_targets["cu_seq_lens"]
    no_targets["labels"] = torch.full((1, 1), -100)
    cases: list[tuple[Batch, int]] = [(packed([2, 2]), 2), (no_targets, 0)]
    for batch, kept in cases:
        parts = split_packed(batch, 3)
        assert len(parts) == 3
        assert [int((p["labels"] != -100).sum()) for p in parts[kept:]] == [0] * (3 - kept)
        assert all(p["cu_seq_lens"].tolist() == [0, 1] for p in parts[kept:])
    unpacked = packed([2, 2])
    del unpacked["cu_seq_lens"]
    with pytest.raises(ValueError, match="packed"):
        split_packed(unpacked, 2)


def packed_stream_trainer(
    mix: MixStream,
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    micro_batches: int,
) -> StreamTrainer:
    base = stream_trainer(mix, config, tokenizer, tmp_path / str(micro_batches), workers=0)
    return StreamTrainer(
        # FP32, so the parts' sums match the whole batch's to rounding.
        config=base.config.model_copy(
            update={"pack_sequences": True, "model_dtype": torch.float32}
        ),
        model=Olmo2(replace(config, attn_implementation="packed-sdpa")),
        tokenizer=tokenizer,
        mix=mix,
        micro_batches=micro_batches,
    )


@pytest.fixture
def packed_sdpa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Accept packed batches on the CPU under a name the Trainer does not refuse."""
    mapping = AttentionInterface._global_mapping
    monkeypatch.setitem(mapping, "packed-sdpa", mapping["sdpa"])


@pytest.mark.usefixtures("packed_sdpa")
def test_a_micro_batched_update_has_the_whole_batchs_gradient_and_loss(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)
    batch = packed([3, 1, 4, 1, 5, 2])
    batch["labels"][0, [2, 7, 8]] = -100  # Parts hold unequal targets.
    trainers = [
        packed_stream_trainer(mix, config, tokenizer, tmp_path, micro_batches)
        for micro_batches in (1, 3)
    ]
    trainers[1].model.load_state_dict(trainers[0].model.state_dict())
    results = []
    for trainer in trainers:
        losses, tokens = trainer._forward_backward(batch)
        grads = [p.grad for p in trainer.model.parameters()]
        results.append((losses, tokens, grads))
    (whole_loss, whole_tokens, whole), (loss, tokens, parts) = results
    torch.testing.assert_close(loss, whole_loss)
    assert int(tokens) == int(whole_tokens) == 13
    for a, b in zip(parts, whole, strict=True):
        torch.testing.assert_close(a, b, atol=1e-6, rtol=1e-5)


@pytest.mark.usefixtures("packed_sdpa")
def test_micro_batches_read_and_train_the_wider_runs_rows(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)
    trainer = packed_stream_trainer(mix, config, tokenizer, tmp_path, micro_batches=2)
    # As two ranks: streams of 10 and 11 rows give five updates of two batches of two.
    assert trainer.total_steps == 5
    assert trainer.stream_contract["stream_micro_batches"] == 2
    assert (
        "stream_micro_batches"
        not in stream_trainer(mix, config, tokenizer, tmp_path / "one", workers=0).stream_contract
    )
    trainer.train()
    assert int(trainer.state.step.item()) == 5


def test_micro_batches_need_packed_documents_no_balancing_and_no_cuda_graphs(
    config: Olmo2Config,
    tokenizer: TokenizersBackend,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    mix = letters_mix(tmp_path)
    unpacked = stream_trainer(mix, config, tokenizer, tmp_path, workers=0).config
    trainer = functools.partial(
        StreamTrainer, model=Olmo2(config), tokenizer=tokenizer, mix=mix, micro_batches=2
    )
    with pytest.raises(ValueError, match="pack_sequences"):
        trainer(config=unpacked)
    packed_config = unpacked.model_copy(update={"pack_sequences": True})
    with pytest.raises(ValueError, match="cannot be combined"):
        trainer(config=packed_config, balance_ranks=True)
    graphs = packed_config.model_copy(update={"torch_compile_mode": "reduce-overhead"})
    with pytest.raises(ValueError, match="without CUDA graphs"):
        trainer(config=graphs)
