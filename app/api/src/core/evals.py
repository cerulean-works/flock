"""Reading two eval runs' files for an item comparison (025, D185), and naming the tokens of
their per-token values (030)."""

import asyncio
import contextvars
import functools
import hashlib
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import islice
from pathlib import PurePosixPath

import httpx
from huggingface_hub import HfApi, constants, hf_hub_url
from huggingface_hub.utils import build_hf_headers
from tokenizers import Tokenizer

from app.api.src import telemetry
from app.api.src.core.history import SampledCache
from app.api.src.core.store import Run, Store
from flock.eval.outcomes import OUTCOMES, PRIVATE_OUTCOMES
from flock.eval.results import WrittenResults

log = telemetry.logger(__name__)

# Base Easy's biggest file is a few MiB, and a pair reads about 80 MiB in 222 files, so a
# comparison beyond these is refused rather than held or worked through.
FILE_BYTES = 64 << 20
PAIR_BYTES = 1 << 30
PAIR_FILES = 2000
# How far a comparison reads ahead of the task it is at: a pair of a large suite reads over a
# thousand files, and one at a time their round trips take longer than everything else.
READS_AHEAD = 16
BYTES_AHEAD = 64 << 20

# A run file in this folder is listed and served to the org's members only, whatever the
# project's visibility (D181): an eval's rows from a private dataset, for example.
PRIVATE_FOLDER = "private"


def members_only(name: str) -> bool:
    """Whether the run file ``name`` is under ``private/``, which outsiders reading a public project never see (D181)."""
    # Checked on the validated parts, as D152 does for the metadata file, so `./private/x` and
    # `private//x` count too. In any case: a local volume may be case-insensitive and serve
    # `Private/x` from the same folder.
    parts = Store.file_parts(name)
    return parts is not None and parts[0].casefold() == PRIVATE_FOLDER


@dataclass
class PairFiles:
    """The files of the two runs one comparison reads, within one budget: a file over 64 MiB,
    more than 1 GiB in all, or more than 2,000 lookups, found or not, raise ``ValueError``.
    ``read`` is called from the diff's own thread and reads on ``loop``."""

    store: Store
    loop: asyncio.AbstractEventLoop
    left: int = PAIR_BYTES
    lookups: int = PAIR_FILES
    # The files to be read next with their sizes, in order, and those whose read has started.
    planned: OrderedDict[tuple[int, str], tuple[Run, int]] = field(default_factory=OrderedDict)
    started: dict[tuple[int, str], tuple[Future[bytes | None], int]] = field(default_factory=dict)
    # The files asked for that weren't there.
    absent: set[tuple[int, str]] = field(default_factory=set)

    def read_ahead(self, files: Iterable[tuple[Run, str, int]]) -> None:
        """Start reading ``files`` (run, name, size) before they are asked for, in this order and a few at a time. The budget counts a file once ``read`` returns it."""
        for run, name, size in files:
            self.planned[run.pk, name] = (run, size)
        self._start_reads()

    def _start_reads(self) -> None:
        while self.planned and len(self.started) < READS_AHEAD:
            (pk, name), (run, size) = next(iter(self.planned.items()))
            held = sum(size for _, size in self.started.values())
            if self.started and held + size > BYTES_AHEAD:
                return
            del self.planned[pk, name]
            self.started[pk, name] = (self._fetch(run, name), size)

    def _fetch(self, run: Run, name: str) -> Future[bytes | None]:
        read = self.store.read_file(run, name, max_bytes=min(FILE_BYTES, self.left))
        return asyncio.run_coroutine_threadsafe(read, self.loop)

    def read(self, run: Run, name: str, readable: bool = True) -> str | None:
        """The run's file ``name`` as text, or None when the run has no such file or the caller
        may not read it (``readable`` false), which counts as a lookup all the same."""
        data = self.read_bytes(run, name, readable)
        return None if data is None else data.decode()

    def read_bytes(self, run: Run, name: str, readable: bool = True) -> bytes | None:
        """The run's file ``name`` as bytes (a per-token sidecar is Parquet), as ``read`` reads it."""
        # Outside the budget, so having one never refuses a pair its predictions would answer. A
        # comparison reads each run's two at most once.
        if name in (OUTCOMES, PRIVATE_OUTCOMES):
            if not readable:
                return None
            read = self.store.read_file(run, name, max_bytes=FILE_BYTES)
            return asyncio.run_coroutine_threadsafe(read, self.loop).result()
        self.lookups -= 1
        if self.lookups < 0:
            raise ValueError("the runs have more files than one comparison reads")
        if not readable:
            return None

        self.planned.pop((run.pk, name), None)
        ahead = self.started.pop((run.pk, name), None)
        data = (ahead[0] if ahead else self._fetch(run, name)).result()
        self._start_reads()
        if data is None:
            self.absent.add((run.pk, name))
            return None
        # Files read side by side each fit what was left when they started, not together.
        if len(data) > self.left:
            raise ValueError("the runs' files are more than one comparison reads")
        self.left -= len(data)
        return data

    def sizes(self, run: Run) -> dict[str, int]:
        """The size of each of the run's files by name, but for those too big to read here and those
        uploaded under two spellings of one path."""
        listed = self.store.list_files(run)
        files = asyncio.run_coroutine_threadsafe(listed, self.loop).result()
        # `a//b` and `a/b` are one stored file with a row each, so neither row's size is sure.
        spellings = Counter(PurePosixPath(name) for name, _, _ in files)
        return {
            name: size
            for name, size, _ in files
            if size <= FILE_BYTES and spellings[PurePosixPath(name)] == 1
        }

    def close(self) -> None:
        """Stop the reads nothing asked for, as when a comparison is refused halfway."""
        self.planned.clear()
        for future, _ in self.started.values():
            future.cancel()
        self.started.clear()


@dataclass(frozen=True)
class EvalRun:
    """A run a comparison reads: ``source`` is its ``entity/project/id``, and an ``outsider``, a viewer from outside the organization, reads nothing under ``private/`` (D181)."""

    run: Run
    source: str
    outsider: bool

    def readable(self, name: str) -> bool:
        return not (self.outsider and members_only(name))


@dataclass
class EvalRuns:
    """The one or two eval runs a route reads, as eval reads tracker runs, sharing one ``PairFiles`` budget. ``sizes`` holds the size of each file they list, by the run's pk and the file's name."""

    runs: list[EvalRun]
    files: PairFiles
    sizes: dict[tuple[int, str], int] = field(default_factory=dict)

    async def key(self) -> str:
        """A name for everything a comparison of these runs is computed from: each run's files (names, sizes and times), so that any upload changes it, and whether the viewer reads it as an outsider. It also lists the files for ``read_ahead``."""
        listing = hashlib.sha256()
        for of in self.runs:
            listing.update(f"{of.source} {of.run.pk} {of.outsider}\n".encode())
            for file in await self.files.store.list_files(of.run):
                name, size, _ = file
                self.sizes[of.run.pk, name] = size
                listing.update(f"{file}\n".encode())
        return listing.hexdigest()

    def read(self) -> list[WrittenResults]:
        """Each run's ``results.json``, read side by side. Called from a comparison's thread, as all below."""
        # A route that keeps no answer never asked for the ``key``, so no size is known.
        self.files.read_ahead(
            (of.run, "results.json", self.sizes.get((of.run.pk, "results.json"), 0))
            for of in self.runs
        )
        try:
            return self._written()
        except BaseException:
            self.close()  # one run's file is missing or damaged: the other's isn't needed
            raise

    def _written(self) -> list[WrittenResults]:
        written = []
        for of in self.runs:

            def text(name: str, of: EvalRun = of) -> str | None:
                return self.files.read(of.run, name, of.readable(name))

            def data(name: str, of: EvalRun = of) -> bytes | None:
                return self.files.read_bytes(of.run, name, of.readable(name))

            # As a tracker run (`run:`), so a private dataset's task is read from `private/`.
            sizes = functools.partial(self.files.sizes, of.run)
            written.append(WrittenResults.read(f"run:{of.source}", text, data, sizes))
        return written

    def have_outcomes(self) -> bool:
        """Whether every run lists an outcomes file the viewer may read, from which a comparison takes a task instead of from its predictions. Known once ``key`` has listed the files."""
        return all(
            any(
                (of.run.pk, name) in self.sizes and of.readable(name)
                for name in (OUTCOMES, PRIVATE_OUTCOMES)
            )
            for of in self.runs
        )

    def read_ahead(self, written: list[WrittenResults], tasks: Iterable[str]) -> None:
        """Start reading the predictions of ``tasks``, which the comparison then asks for in this order. A task whose predictions a run doesn't list, or the viewer can't read, isn't read ahead: the comparison leaves it out."""
        planned = []
        # The comparison looks up a file or more for each task, so it is refused before any later one.
        for task in islice(tasks, PAIR_FILES):
            names = [results.predictions_file(task) for results in written]
            found = [
                (of.run, name, self.sizes[of.run.pk, name])
                for of, name in zip(self.runs, names, strict=True)
                if (of.run.pk, name) in self.sizes and of.readable(name)
            ]
            if len(found) == len(self.runs):
                planned += found
        self.files.read_ahead(planned)

    def whole(self) -> bool:
        """Whether every listed file read so far was there. One the S3 server lacks may come back without a new listing, so an answer made without it isn't kept."""
        return self.files.absent.isdisjoint(self.sizes)

    def close(self) -> None:
        """Stop the reads nothing asked for."""
        self.files.close()


class KeptAnswers:
    """The answers of a comparison that reads many files, kept in ``cache`` under its ``name`` and a key naming all an answer was computed from (``EvalRuns.key``). Computed on ``pool``; two visitors asking for one at once share the computation, and one leaving doesn't stop it. Used from the event loop only."""

    def __init__(self, name: str, pool: ThreadPoolExecutor) -> None:
        self.name = name
        self.pool = pool
        self.running: dict[str, asyncio.Future[bytes]] = {}

    async def get(
        self,
        cache: SampledCache,
        key: str,
        compute: Callable[[], bytes],
        whole: Callable[[], bool] = lambda: True,
    ) -> bytes:
        """The answer kept under ``key``, or ``compute``'s, with the request's context, which the file reads it sends back to the event loop then have too. It is kept if ``whole`` says so once computed."""
        kept = cache.get((self.name, key))
        if kept is not cache.MISSING:
            return kept
        running = self.running.get(key)
        if running is None:
            context = contextvars.copy_context()
            loop = asyncio.get_running_loop()
            running = loop.run_in_executor(self.pool, context.run, compute)
            self.running[key] = running
            running.add_done_callback(functools.partial(self._keep, cache, key, whole))
        return await asyncio.shield(running)

    def _keep(
        self,
        cache: SampledCache,
        key: str,
        whole: Callable[[], bool],
        done: asyncio.Future[bytes],
    ) -> None:
        # Kept even when every visitor has left, so the next one finds it. An error never is.
        self.running.pop(key, None)
        if done.cancelled() or done.exception() is not None or not whole():
            return
        cache.put((self.name, key), done.result(), len(done.result()))


@functools.lru_cache(maxsize=8)
def _tokenizer(name: str, revision: str | None) -> Tokenizer:
    """The tokenizer ``name`` from the Hub at ``revision``, the last few kept once fetched: the API
    decodes one doc's tokens at a time, and a fetch costs a round trip. Fetched into memory, never
    the disk, and refused past ``FILE_BYTES``: the name comes from an uploaded run.

    Only a repo anyone can see is read: the server's own token, if it has one, then opens a gated
    one such as Llama's, never a private one a viewer couldn't read."""
    if constants.HF_HUB_OFFLINE:
        raise ValueError("the Hub is offline here")
    with telemetry.span("fetch tokenizer", tokenizer=name):
        # Asked without a token: a private repo answers as if it didn't exist.
        # Bounded, as the fetch below is (httpx's 5 s), so a stalled Hub leaves the tokens unnamed.
        if HfApi().model_info(name, revision=revision, token=False, timeout=10).private:
            raise ValueError(f"{name} isn't a public repo")
        url = hf_hub_url(name, "tokenizer.json", revision=revision)
        data = bytearray()
        with httpx.stream("GET", url, headers=build_hf_headers(), follow_redirects=True) as answer:
            answer.raise_for_status()
            for chunk in answer.iter_bytes():
                data += chunk
                if len(data) > FILE_BYTES:
                    raise ValueError(f"{name}'s tokenizer.json is over {FILE_BYTES >> 20} MiB")
    return Tokenizer.from_str(data.decode())


def token_texts(
    tokenizer: str, revision: str | None, ids: list[list[int]], choices: list[str]
) -> list[list[str]]:
    """Each choice's continuation token ids as text, a piece per token, decoded with the run's
    tokenizer (``tokenizer.json`` from the Hub at ``revision``). A token that ends inside a
    character has an empty piece; the character goes to the token that completes it.

    Raises:
        ValueError: if the tokenizer can't be fetched, or its pieces don't give back each
            choice's text, so the ids weren't made by it."""
    # Each token's text costs a decode of its prefix, so a long choice costs its length squared;
    # multiple-choice continuations are a few dozen tokens. Checked before any fetch.
    longest = max((len(choice_ids) for choice_ids in ids), default=0)
    if longest > 256:
        raise ValueError(f"a choice of {longest} tokens is too long to name them")
    try:
        decoder = _tokenizer(tokenizer, revision)
    # Whatever stops the fetch (a local path, a gated or missing repo, no network) leaves the
    # values without text, not the doc unread.
    except Exception as exc:
        # The type alone: the Hub redirects to signed URLs, which httpx's messages quote.
        log.info("could not read a tokenizer", tokenizer=tokenizer, error=type(exc).__name__)
        raise ValueError(f"no tokenizer {tokenizer} to name the tokens: {exc}") from exc
    texts = []
    for choice_ids, choice in zip(ids, choices, strict=True):
        # Decoded a prefix at a time: a byte-level token alone can hold half a character, which
        # decodes to U+FFFD until the token that completes it.
        pieces, done = [], ""
        for end in range(1, len(choice_ids) + 1):
            now = decoder.decode(choice_ids[:end], skip_special_tokens=False)
            if now.endswith("\ufffd") or not now.startswith(done):
                pieces.append("")
                continue
            pieces.append(now[len(done) :])
            done = now
        # Whitespace at the ends aside (SentencePiece drops a leading space when decoding), the
        # pieces are the choice.
        if "".join(pieces).strip() != choice.strip():
            raise ValueError(f"{tokenizer} doesn't give back the text of {choice.strip()!r}")
        texts.append(pieces)
    return texts
