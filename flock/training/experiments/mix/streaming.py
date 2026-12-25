import logging
import time
from bisect import bisect_right
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cached_property
from itertools import islice
from threading import Event

import lance
import numpy as np
from torch.utils.data import IterableDataset, get_worker_info

from flock.hub import s3
from flock.training.experiments.mix.manifest import MixManifest
from flock.training.experiments.mix.recipe import MixSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class MixStreamConfig:
    """Stream several pinned Lance datasets as one shuffled sequence, reading fragments in order.

    Where [`MixConfig`] reads rows at random positions, this reads each fragment front to back, which object storage serves far faster. Each pass over a source visits its fragments in a new seeded order, every source ends with the run, and rows are shuffled within blocks of `block_rows` (as MosaicML Streaming's `shuffle_block_size`, whose default floor is 262,144).

    Args:
        sources (`tuple[MixSource, ...]`): Non-empty sources.
        column (`str`, *optional*, defaults to `"text"`): Key under which each row returns its text.
        block_rows (`int`, *optional*, defaults to `262144`): Rows each loader stream shuffles together.
        fragment_lanes (`int`, *optional*, defaults to `16`): Places in each source a stream reads side by side, so a block's rows of a source come from that many stretches of the pass (most often that many fragments), each read front to back.
    """

    sources: tuple[MixSource, ...]
    column: str = "text"
    block_rows: int = 1 << 18
    fragment_lanes: int = 16

    def __post_init__(self) -> None:
        if not self.sources:
            raise ValueError("a mix needs at least one source")
        if self.block_rows < 1:
            raise ValueError(f"block_rows must be at least 1, got {self.block_rows}")
        if self.fragment_lanes < 1:
            raise ValueError(f"fragment_lanes must be at least 1, got {self.fragment_lanes}")


@dataclass(frozen=True, kw_only=True)
class StreamSource:
    """Locate one source of a streamed mix and the kept rows of each of its fragments.

    Args:
        uri (`str`): Local path or Lance object-storage URI.
        version (`str` or `int`): Lance version number or tag.
        column (`str`): The source's text column.
        passes (`int`): Times each kept row is read.
        fragment_ids (`np.ndarray`): Lance fragment ids, in stored order.
        fragment_rows (`np.ndarray`): Kept (not deleted) rows of each fragment.
    """

    uri: str
    version: str | int
    column: str
    passes: int
    fragment_ids: np.ndarray
    fragment_rows: np.ndarray

    @cached_property
    def rows(self) -> int:
        """Kept rows in one pass."""
        return int(self.fragment_rows.sum())


class MixStream:
    """Hold an opened [`MixStreamConfig`]: its sources' fragments and kept rows.

    `len` is the rows of all passes. [`StreamTrainer`] asks for `steps` and `batches`, which split the mix into one stream per rank and loader worker.

    Args:
        config (`MixStreamConfig`): Sources, passes, column and block size.
        sources (`list[StreamSource]`): Each source's fragments, in the config's order.
        manifest (`str`, *optional*): Digest of the [`MixManifest`] the sources were checked against.
    """

    def __init__(
        self, config: MixStreamConfig, sources: list[StreamSource], manifest: str | None = None
    ) -> None:
        self.config = config
        self.sources = sources
        self.manifest = manifest

    def __len__(self) -> int:
        return sum(source.passes * source.rows for source in self.sources)

    def stream_share(
        self, index: int, stream: int, streams: int, pass_: int
    ) -> tuple[np.ndarray, np.ndarray]:
        """One stream's part of every fragment of a source in one pass, in stored fragment order: the first row it reads in each fragment and how many.

        Each fragment is cut into `streams` stretches in stream order and every stream reads one, so a stream sees every fragment of the source. A fragment's rows past a multiple of `streams` lengthen the stretches of streams in turn, continuing over fragments, passes and earlier sources, so stream totals differ by at most one row whatever the fragment sizes.
        """
        source = self.sources[index]
        rows = source.fragment_rows
        extra = rows % streams
        # Rows past a multiple of `streams` before this pass's fragment `k`, over all streams.
        offset = sum(
            earlier.passes * int((earlier.fragment_rows % streams).sum())
            for earlier in self.sources[:index]
        )
        turn = (offset + pass_ * int(extra.sum()) + np.cumsum(extra) - extra) % streams
        # Fragment `k` lengthens streams `turn` to `turn + extra - 1` (mod `streams`); count
        # those before `stream` to find where its stretch starts.
        before = np.clip(np.minimum(stream, turn + extra) - turn, 0, None) + np.clip(
            np.minimum(stream, turn + extra - streams), 0, None
        )
        firsts = stream * (rows // streams) + before
        return firsts, rows // streams + ((stream - turn) % streams < extra)

    def lane_rows(self, stream: int, streams: int) -> list[list[int]]:
        """Rows one stream reads from each lane of each source: its part of every pass, cut into `fragment_lanes` stretches read side by side."""
        lanes = self.config.fragment_lanes
        rows = []
        for index, source in enumerate(self.sources):
            per_lane = [0] * lanes
            for pass_ in range(source.passes):
                size = int(self.stream_share(index, stream, streams, pass_)[1].sum())
                for lane in range(lanes):
                    per_lane[lane] += (lane + 1) * size // lanes - lane * size // lanes
            rows.append(per_lane)
        return rows

    def steps(self, batch_size: int, world_size: int, workers: int) -> int:
        """Return the batches each rank yields, and log the rows that fill no whole batch.

        Every stream yields as many batches as the smallest one holds, so all ranks take the same number of steps.

        Args:
            batch_size (`int`): Rows per rank per step.
            world_size (`int`): Ranks.
            workers (`int`): Loader workers per rank; `0` reads in the training process, as one stream.
        """
        per_rank = max(workers, 1)
        streams = world_size * per_rank
        batches = min(
            sum(map(sum, self.lane_rows(c, streams))) // batch_size for c in range(streams)
        )
        dropped = len(self) - streams * batches * batch_size
        logger.info(
            f"Mix stream: {streams} streams of {batches} batches; "
            f"{dropped} of {len(self)} rows fill no whole batch and are not read"
        )
        return per_rank * batches

    def batches(
        self,
        *,
        batch_size: int,
        seed: int,
        rank: int,
        world_size: int,
        workers: int,
        skip: int = 0,
        max_batches: int | None = None,
        micro_batches: int = 1,
    ) -> MixStreamBatches:
        """Return this rank's batches for a loader with `workers` workers.

        With `micro_batches` above one, each batch joins the batches of that many ranks of a run on `world_size * micro_batches` ranks, so fewer ranks read the same rows in the same updates.

        Args:
            batch_size (`int`): Rows per batch.
            seed (`int`): Seeds fragment orders and block shuffles.
            rank (`int`): This rank, in `[0, world_size)`.
            world_size (`int`): Ranks.
            workers (`int`): Loader workers of this rank; `0` reads in the training process.
            skip (`int`, *optional*, defaults to `0`): Batches of this rank already trained on.
            max_batches (`int`, *optional*): Stop after this many batches of this rank.
            micro_batches (`int`, *optional*, defaults to `1`): Ranks of the wider run each batch joins.
        """
        steps = self.steps(batch_size, world_size * micro_batches, workers)
        return MixStreamBatches(
            self,
            batch_size=batch_size,
            seed=seed,
            rank=rank,
            world_size=world_size,
            workers=workers,
            skip=skip,
            max_batches=steps if max_batches is None else min(max_batches, steps),
            micro_batches=micro_batches,
        )


class MixStreamBatches(IterableDataset[list[dict[str, str]]]):
    """Yield one rank's batches of a [`MixStream`], each a list of rows.

    Rank `r` with `W` workers owns streams `r * W` to `r * W + W - 1`. Its batch `k` is batch `k // W` of stream `r * W + k % W`. With `M` micro-batches the run reads as one on `M` times the ranks: rank `r` reads as ranks `r * M` to `r * M + M - 1` would, and its batch `k` joins their batches `k`, in rank order. A `DataLoader` with `batch_size=None` takes items from its workers in turn, from worker 0, so after skipping `skip` batches worker `w` reads stream `r * W + (w + skip) % W`. A stream reads its own stretch of every fragment of every source, pass by pass: each fragment is cut into one stretch per stream. A pass visits the stretches in a fragment order seeded by `(seed, source, pass)`, each stream starting at its own place in it (stream `s` of `S` at position `s * F // S` of `F` fragments), and reads each front to back, and the stream cuts that sequence into `fragment_lanes` parts (lanes) read side by side. The stream cuts its rows into blocks of about `block_rows`. A block holds each source's share of the stream in proportion to the rows that source has in it, taken from its lanes in turn, so every source ends with the stream, and its rows are shuffled with a generator seeded by `(seed, stream, block)`. A thread reads the next block while the current one is served. A resume rereads the block it stopped in.
    """

    def __init__(
        self,
        mix: MixStream,
        *,
        batch_size: int,
        seed: int,
        rank: int,
        world_size: int,
        workers: int,
        skip: int,
        max_batches: int,
        micro_batches: int = 1,
    ) -> None:
        if not 0 <= rank < world_size:
            raise ValueError(f"rank must lie in [0, {world_size}), got {rank}")
        if micro_batches < 1:
            raise ValueError(f"micro_batches must be at least 1, got {micro_batches}")
        self.mix = mix
        self.batch_size = batch_size
        # NumPy seeds must be nonnegative, while the Trainer's may be any integer.
        self.seed = seed % 2**64
        self.rank = rank
        self.world_size = world_size
        self.workers = workers
        self.micro_batches = micro_batches
        self.skip = skip
        self.max_batches = max_batches

    def __len__(self) -> int:
        return max(self.max_batches - self.skip, 0)

    def __iter__(self) -> Iterator[list[dict[str, str]]]:
        info = get_worker_info()
        worker, workers = (info.id, info.num_workers) if info is not None else (0, 1)
        if workers != max(self.workers, 1):
            raise RuntimeError(
                f"Mix stream was planned for {self.workers} loader workers, "
                f"but the loader runs {workers}"
            )
        # The loader takes its first batch from worker 0, so after `skip` batches worker
        # `worker` serves the rank's batches k with k % workers == lane.
        lane = (worker + self.skip) % workers
        streams = self.world_size * self.micro_batches * workers
        first = (self.skip - lane + workers - 1) // workers
        last = (self.max_batches - lane + workers - 1) // workers
        if first >= last:
            return
        # Micro-batch `part` reads as rank `rank * micro_batches + part` of the wider run would.
        parts = [
            self._stream_batches(
                (self.rank * self.micro_batches + part) * workers + lane, streams, first, last
            )
            for part in range(self.micro_batches)
        ]
        for batches in zip(*parts, strict=True):
            yield [row for batch in batches for row in batch]

    def _stream_batches(
        self, stream: int, streams: int, first: int, last: int
    ) -> Iterator[list[dict[str, str]]]:
        """Yield batches `first` to `last - 1` of stream `stream` of `streams`."""
        handles = [lance.dataset(s.uri, version=s.version) for s in self.mix.sources]
        lanes = self.mix.config.fragment_lanes
        # One reader per lane of each source, in source order.
        lane_rows = self.mix.lane_rows(stream, streams)
        source_rows = [sum(rows) for rows in lane_rows]
        total = sum(source_rows)
        block_rows = self.mix.config.block_rows

        # Block j holds rows [ends[j - 1], ends[j]) of each lane's sequence. A source first
        # gets an exact share of the stream's first min((j + 1) * block_rows, total) rows;
        # its lanes then take that count in turn, skipping lanes already read to the end,
        # so the lanes advance together and every count only grows with j.
        def ends(block: int) -> list[int]:
            if block < 0:
                return [0] * (lanes * len(source_rows))
            covered = min((block + 1) * block_rows, total)
            out = []
            for rows, count in zip(lane_rows, (r * covered // total for r in source_rows)):
                # The deepest level every lane reaches: count spread evenly, capped by length.
                level = (
                    bisect_right(
                        range(max(rows) + 1), count, key=lambda t: sum(min(r, t) for r in rows)
                    )
                    - 1
                )
                extra = count - sum(min(r, level) for r in rows)
                for r in rows:
                    longer = r > level
                    out.append(min(r, level) + int(longer and extra > 0))
                    extra -= int(longer)
            return out

        start_row = first * self.batch_size
        # Blocks end in increasing order, so the first one ending past `start_row` is found
        # by bisection.
        block = bisect_right(
            range(-(-total // block_rows)), start_row, key=lambda block: sum(ends(block))
        )
        starts = ends(block - 1)
        readers = [
            self._read_source(
                handles[index], index, stream, streams, lane, start=starts[index * lanes + lane]
            )
            for index in range(len(handles))
            for lane in range(lanes)
        ]

        stop = Event()

        def read_block(block: int) -> list[str]:
            texts: list[str] = []
            for reader, low, high in zip(readers, ends(block - 1), ends(block), strict=True):
                for text in islice(reader, high - low):
                    # Process exit joins this thread, so a closed loader stops it here.
                    if stop.is_set():
                        return []
                    texts.append(text)
            order = np.random.default_rng([self.seed, 1, stream, block]).permutation(len(texts))
            return [texts[i] for i in order]

        column = self.mix.config.column
        position = start_row - sum(ends(block - 1))
        end_row = last * self.batch_size
        remaining = end_row - start_row
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            pending = pool.submit(read_block, block)
            batch: list[dict[str, str]] = []
            while remaining:
                texts = pending.result()
                block += 1
                if sum(ends(block - 1)) < end_row:
                    pending = pool.submit(read_block, block)
                for text in islice(texts, position, position + remaining):
                    batch.append({column: text})
                    if len(batch) == self.batch_size:
                        yield batch
                        batch = []
                remaining -= min(len(texts) - position, remaining)
                position = 0
        finally:
            # A loader closed early must not wait for a block read it will never use.
            stop.set()
            pool.shutdown(wait=False, cancel_futures=True)

    def _read_source(
        self,
        handle: lance.LanceDataset,
        index: int,
        stream: int,
        streams: int,
        lane: int,
        start: int,
    ) -> Iterator[str]:
        """Yield one lane of one source for a stream from row `start` of it, pass by pass."""
        source = self.mix.sources[index]
        lanes = self.mix.config.fragment_lanes
        for pass_ in range(source.passes):
            firsts, sizes = self.mix.stream_share(index, stream, streams, pass_)
            # The stream reads its stretches in the pass's seeded fragment order, started at its
            # own place so that streams read different fragments at once; its lanes cut that
            # sequence into `lanes` consecutive parts.
            order = np.random.default_rng([self.seed, 0, index, pass_]).permutation(len(sizes))
            order = np.roll(order, -(stream * len(order) // streams))
            ends = np.cumsum(sizes[order])
            size = int(ends[-1]) if len(ends) else 0
            low, high = lane * size // lanes, (lane + 1) * size // lanes
            if start >= high - low:
                start -= high - low
                continue
            position = low + start
            start = 0
            while position < high:
                # `right` skips empty stretches, whose end equals the previous one's.
                slot = int(np.searchsorted(ends, position, side="right"))
                fragment_index = int(order[slot])
                stretch_start = int(ends[slot]) - int(sizes[fragment_index])
                limit = min(high, int(ends[slot])) - position
                fragment = handle.get_fragment(int(source.fragment_ids[fragment_index]))
                if fragment is None:
                    raise RuntimeError(f"{source.uri} has lost a planned fragment")
                # Object storage drops requests now and then, so a failed read is retried from
                # the row it reached, waiting 1, 2, 4 ... 60 s, about six minutes in all.
                done = 0
                for attempt in range(12):
                    try:
                        # Small batches and readahead: a worker holds every lane of every source.
                        for batch in fragment.to_batches(
                            columns=[source.column],
                            offset=int(firsts[fragment_index]) + position - stretch_start + done,
                            limit=limit - done,
                            batch_size=1024,
                            batch_readahead=2,
                        ):
                            texts = batch.column(0).to_pylist()
                            done += len(texts)
                            yield from texts
                        break
                    except (OSError, ValueError) as error:
                        if attempt == 11:
                            raise
                        logger.warning("Retrying a read of %s: %s", source.uri, error)
                        time.sleep(min(2**attempt, 60))
                position += limit


def open_stream(config: MixStreamConfig, manifest: MixManifest | None = None) -> MixStream:
    """Plan a streamed mix from its sources' manifests, with read-only `cerulean-labs` credentials for S3 storage.

    Each source's version (a tag included) is resolved to its number here, so every loader worker opens the fragments planned. Pass the result to [`StreamTrainer`].

    Args:
        config (`MixStreamConfig`): Sources, passes, column and block size.
        manifest ([`MixManifest`], *optional*): Counted recipe the sources must match: the same sources in order (`manifest.recipe`), each resolving to its pinned version and kept rows, and each label mask unchanged.

    Raises:
        `ValueError`: If `manifest` is given and the sources differ from it, a tag now names another version, a version holds other kept rows, or a source's label mask, label table or exclusion file changed.
    """
    if manifest is not None:
        # Validating again refuses a manifest whose count mappings were changed after it was built.
        manifest = MixManifest.model_validate(manifest.model_dump())
        if config.sources != manifest.recipe:
            raise ValueError("Mix sources differ from the manifest's recipe; use manifest.recipe")
    if any(s.dataset.uri.startswith(("s3://", "s3a://", "s3n://")) for s in config.sources):
        # Spawned workers inherit the native credential-process configuration.
        s3.get_process(org="cerulean-labs", read_only=True)
    sources = []
    for source in config.sources:
        handle = lance.dataset(source.dataset.uri, version=source.dataset.version)
        # Fragment metadata holds the kept rows, so planning reads only the manifest.
        fragments = [fragment.metadata for fragment in handle.get_fragments()]
        sources.append(
            StreamSource(
                uri=source.dataset.uri,
                version=handle.version,
                column=source.column,
                passes=source.passes,
                fragment_ids=np.array([f.id for f in fragments], dtype=np.int64),
                fragment_rows=np.array([f.num_rows for f in fragments], dtype=np.int64),
            )
        )
    if manifest is None:
        return MixStream(config, sources)

    # The counts hold only for the rows counted: a moved tag or rewritten version voids them.
    for pinned, opened in zip(manifest.sources, sources, strict=True):
        if (opened.version, opened.rows) != (pinned.version, pinned.rows):
            raise ValueError(
                f"{pinned.uri} at {pinned.tag or pinned.version} opens version {opened.version} "
                f"with {opened.rows} kept rows, but the manifest pins version {pinned.version} "
                f"with {pinned.rows}"
            )
        if pinned.mask is not None:
            pinned.mask.check(lance.dataset(opened.uri, version=opened.version))
    return MixStream(config, sources, manifest=manifest.digest)
