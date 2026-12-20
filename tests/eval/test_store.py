from __future__ import annotations

import copy
import dataclasses
import errno
import os
import stat
from typing import TYPE_CHECKING, Never

import datasets
import numpy as np
import pandas
import pytest

from flock.eval import hub, store
from flock.eval.model import ScoringModel
from flock.eval.run import score_task
from flock.eval.tasks import Dataset
from flock.eval.tokenizer import SentencePieceTokenizer

from .test_prepared import untimed
from .test_tokenizer import TEXTS, train
from .toy import TASK, TEXT_TASK

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from transformers import LlamaForCausalLM, PreTrainedTokenizerFast

    from flock.eval.tasks import Task


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A store of the test's own: every other test runs with none."""
    folder = tmp_path / "store"
    monkeypatch.setenv("FLOCK_EVAL_STORE", str(folder))
    return folder


def entries(folder: Path, kind: str) -> list[Path]:
    """The entries of one kind in the store, temporary files left out."""
    return sorted(path for path in (folder / kind).glob("*") if not path.name.startswith("."))


@pytest.mark.parametrize("task", [TASK, TEXT_TASK], ids=["multiple_choice", "perplexity"])
def test_a_run_from_the_store_scores_and_writes_what_a_run_without_it_does(
    scorer: ScoringModel,
    task: Task,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    without = score_task(scorer, task, out=tmp_path / "without")

    # The first run with a store tokenizes and keeps the ids; the second finds them all, so
    # the tokenizer is never called and the same ids reach the model in the same batches.
    monkeypatch.setenv("FLOCK_EVAL_STORE", str(tmp_path / "store"))
    missed = score_task(scorer, task, out=tmp_path / "missed")
    assert entries(tmp_path / "store", "token_ids")

    def refuse(*args: Any, **kwargs: Any) -> Never:
        raise AssertionError("a stored text was tokenized again")

    monkeypatch.setattr(type(scorer.tokenizer), "__call__", refuse)
    hit = score_task(scorer, task, out=tmp_path / "hit")

    assert untimed(missed) == untimed(without)
    assert untimed(hit) == untimed(without)
    file = f"predictions/{task.name}.jsonl"
    expected = (tmp_path / "without" / file).read_bytes()
    assert (tmp_path / "missed" / file).read_bytes() == expected
    assert (tmp_path / "hit" / file).read_bytes() == expected
    # Every stage is timed, from reading the dataset to scoring.
    assert set(hit.stages) <= {"load", "requests", "encode", "score"}
    assert {"load", "encode", "score"} <= set(hit.stages)
    assert hit.stages["score"] == hit.seconds


def test_ids_from_the_store_are_the_tokenizers_own_for_every_kind_of_text(
    scorer: ScoringModel, folder: Path
) -> None:
    # Multi-byte UTF-8, runs of spaces, newlines, a text that tokenizes to nothing, and the
    # same text twice: offsets in the stored file must split each one back out exactly.
    texts = [*TEXTS, "The quick brown fox", "<|endoftext|> as text"]
    expected = scorer.tokenizer(texts, add_special_tokens=False)["input_ids"]

    assert scorer.tokenize(texts) == expected
    assert scorer.tokenize(texts) == expected
    assert len(entries(folder, "token_ids")) == 1
    assert scorer.tokenize([]) == []


def test_a_sentencepiece_tokenizer_is_stored_like_any_other(
    lm: LlamaForCausalLM, tmp_path: Path, folder: Path
) -> None:
    tokenizer = SentencePieceTokenizer(train(tmp_path / "tokenizer.model"))
    scorer = ScoringModel(lm, tokenizer, name="sentencepiece@0")
    expected = tokenizer(TEXTS, add_special_tokens=False)["input_ids"]

    assert scorer.tokenize(TEXTS) == expected
    assert scorer.tokenize(TEXTS) == expected
    assert len(entries(folder, "token_ids")) == 1


def test_changed_texts_or_another_tokenizer_never_read_stored_ids(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast, tmp_path: Path, folder: Path
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0")
    scorer.tokenize(["a <|endoftext|> b", "Question: Which gas?"])

    # A task changed in any way changes some text it tokenizes, so it gets an entry of its own.
    scorer.tokenize(["a <|endoftext|> b", "Question: Which gas!"])
    assert len(entries(folder, "token_ids")) == 2

    # The same vocabulary, but its special tokens are split as text: other ids, another key.
    # Swapped on the same model, as a training loop would, so the key is worked out again.
    split = copy.deepcopy(tokenizer)
    split.split_special_tokens = True
    scorer.tokenizer = split
    expected = split(["a <|endoftext|> b"], add_special_tokens=False)["input_ids"]
    assert expected != tokenizer(["a <|endoftext|> b"], add_special_tokens=False)["input_ids"]
    assert scorer.tokenize(["a <|endoftext|> b"]) == expected

    # The setting changed in place on the same tokenizer is read again at each call too.
    split.split_special_tokens = False
    expected = tokenizer(["a <|endoftext|> b"], add_special_tokens=False)["input_ids"]
    assert scorer.tokenize(["a <|endoftext|> b"]) == expected
    assert len(entries(folder, "token_ids")) == 4

    # Another tokenizer altogether.
    scorer.tokenizer = SentencePieceTokenizer(train(tmp_path / "tokenizer.model"))
    scorer.tokenize(["a <|endoftext|> b"])
    assert len(entries(folder, "token_ids")) == 5


def test_a_tokenizer_with_no_definition_to_key_by_is_never_stored(
    scorer: ScoringModel, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tokenizer written in Python has no hash: its code could change its ids unseen.
    expected = scorer.tokenizer(TEXTS, add_special_tokens=False)["input_ids"]
    with monkeypatch.context() as patch:
        patch.setattr(ScoringModel, "tokenizer_hash", property(lambda self: None))
        assert scorer.tokenize(TEXTS) == expected
    assert entries(folder, "token_ids") == []

    # Nor does a class of someone's own: no package version follows a change to its code.
    scorer.tokenizer = copy.deepcopy(scorer.tokenizer)
    scorer.tokenizer.__class__ = type("Normalizing", (type(scorer.tokenizer),), {})
    assert scorer.tokenize(TEXTS) == expected
    assert entries(folder, "token_ids") == []


def cached(
    rows: list[dict[str, Any]], cache: Path, commit: str, configuration: str = "default"
) -> datasets.Dataset:
    """`rows` as `datasets.load_dataset` returns them: read from its cache, in folders named for the configuration and the commit they are from."""
    path = cache / str(len(list(cache.glob("*")))) / configuration / "0.0.0" / commit
    datasets.Dataset.from_list(rows).save_to_disk(path)
    return datasets.Dataset.load_from_disk(path)


def test_rows_are_read_once_per_pinned_split_and_every_load_gets_its_own(
    real_load: Callable[..., list[dict[str, Any]]],
    folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = []

    def load_dataset(*args: Any, split: str, revision: str, **kwargs: Any) -> datasets.Dataset:
        reads.append((revision, split))
        return cached([{"q": f"{split} 1"}, {"q": f"{split} 2"}], tmp_path / "cache", revision)

    monkeypatch.setattr(datasets, "load_dataset", load_dataset)
    dataset = Dataset("cerulean/toy", "0" * 40, None, "train+test", row_index=True)

    first = real_load(dataset)
    # A task's `to_doc` may change the rows it is given, so a change never reaches the store.
    first[0]["q"] = "changed"
    second = real_load(dataset)

    assert second == [
        {"q": "train 1", "index": 0},
        {"q": "train 2", "index": 1},
        {"q": "test 1", "index": 2},
        {"q": "test 2", "index": 3},
    ]
    assert reads == [("0" * 40, "train"), ("0" * 40, "test")]
    # The index is numbered at each load, so the stored rows don't hold it.
    assert real_load(dataclasses.replace(dataset, row_index=False))[0] == {"q": "train 1"}
    assert len(reads) == 2

    # A branch can move, so rows read at one are read again every time.
    branch = dataclasses.replace(dataset, revision="main", split="test")
    real_load(branch)
    real_load(branch)
    assert reads[2:] == [("main", "test"), ("main", "test")]
    assert len(entries(folder, "rows")) == 2

    # Another version of the code that decodes the rows reads them again.
    monkeypatch.setattr(pandas, "__version__", "next")
    real_load(dataclasses.replace(dataset, split="test"))
    assert reads[4:] == [("0" * 40, "test")]
    assert len(entries(folder, "rows")) == 3


def test_rows_of_another_commit_are_never_stored_as_the_pinned_ones(
    real_load: Callable[..., list[dict[str, Any]]],
    folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Offline, `datasets` answers with the newest cached commit, whichever was asked for.
    reads = []

    def load_dataset(*args: Any, revision: str, **kwargs: Any) -> datasets.Dataset:
        reads.append(revision)
        return cached([{"q": "from another commit"}], tmp_path / "cache", "1" * 40)

    monkeypatch.setattr(datasets, "load_dataset", load_dataset)
    dataset = Dataset("cerulean/toy", "0" * 40, None, "test")
    assert real_load(dataset) == real_load(dataset) == [{"q": "from another commit"}]
    assert len(reads) == 2
    assert entries(folder, "rows") == []

    # With no subset, another configuration cached at the pinned commit could be answered too.
    monkeypatch.setattr(
        datasets,
        "load_dataset",
        lambda *args, **kwargs: cached([{"q": "b"}], tmp_path / "cache", "0" * 40, "other"),
    )
    assert real_load(dataset) == [{"q": "b"}]
    assert entries(folder, "rows") == []

    # Rows held only in memory don't say where they came from either.
    monkeypatch.setattr(
        datasets, "load_dataset", lambda *args, **kwargs: datasets.Dataset.from_list([{"q": "a"}])
    )
    real_load(dataset)
    assert entries(folder, "rows") == []


def test_a_staged_copy_is_read_again_every_time(
    real_load: Callable[..., list[dict[str, Any]]],
    folder: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A copy can be pulled again under the same path with other rows, so none is stored.
    reads = []

    def staged_rows(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        reads.append(args)
        return [{"q": "staged"}]

    # Even when the store already holds the pin's rows from Hugging Face: a staged run reads
    # the staged copy, and fails if it is missing.
    monkeypatch.setattr(
        datasets,
        "load_dataset",
        lambda *args, **kwargs: cached([{"q": "hub"}], tmp_path / "cache", "0" * 40),
    )
    dataset = Dataset("cerulean/toy", "0" * 40, None, "test")
    assert real_load(dataset) == [{"q": "hub"}]
    assert len(entries(folder, "rows")) == 1

    monkeypatch.setenv("FLOCK_EVAL_HUB", str(tmp_path / "staged"))
    monkeypatch.setattr(hub, "staged_rows", staged_rows)
    assert real_load(dataset) == real_load(dataset) == [{"q": "staged"}]
    assert len(reads) == 2
    assert len(entries(folder, "rows")) == 1


def test_every_entry_and_folder_is_owner_only(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert store.root() == folder
    store.token_ids(folder, "tokenizer", ["a"], lambda texts: [[1]])
    store.rows(
        folder,
        ["cerulean/toy", "0" * 40, None, "test"],
        lambda: store.Rows([{"q": "a"}], storable=True),
    )

    for path in [folder, *folder.iterdir()]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    for kind in ("rows", "token_ids"):
        (entry,) = entries(folder, kind)
        assert stat.S_IMODE(entry.stat().st_mode) == 0o600

    # An entry someone else wrote is never read: a pickle could run their code, and ids would
    # be scored as the task's.
    someone = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: someone)
    with pytest.raises(PermissionError, match="writable only by you"):
        store.rows(
            folder, ["cerulean/toy", "0" * 40, None, "test"], lambda: store.Rows([], storable=True)
        )
    with pytest.raises(PermissionError, match="writable only by you"):
        store.token_ids(folder, "tokenizer", ["a"], lambda texts: [[1]])

    # Nor one others could have rewritten in place while the store was shared.
    monkeypatch.setattr(os, "getuid", lambda: someone - 1)
    (entry,) = entries(folder, "token_ids")
    entry.chmod(0o620)
    with pytest.raises(PermissionError, match="writable only by you"):
        store.token_ids(folder, "tokenizer", ["a"], lambda texts: [[1]])


def test_a_half_written_entry_is_never_read(
    scorer: ScoringModel, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A write that dies part way, as a killed job's would, leaves no entry under the final name
    # and no temporary file behind.
    def die(file: Any, **arrays: Any) -> Never:
        file.write(b"PK\x03\x04 half")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(np, "savez", die)
        with pytest.raises(KeyboardInterrupt):
            scorer.tokenize(TEXTS)
    assert list((folder / "token_ids").iterdir()) == []

    # Another run's temporary file, still being written beside the entry it will become, is
    # never mistaken for it.
    (folder / "token_ids" / ".another-run.npz.tmp").write_bytes(b"PK\x03\x04 half")
    expected = scorer.tokenizer(TEXTS, add_special_tokens=False)["input_ids"]
    assert scorer.tokenize(TEXTS) == expected
    assert scorer.tokenize(TEXTS) == expected
    assert len(entries(folder, "token_ids")) == 1


def test_a_full_disk_only_skips_storing(
    scorer: ScoringModel, folder: Path, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    def full(file: Any, **arrays: Any) -> Never:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(np, "savez", full)
    expected = scorer.tokenizer(TEXTS, add_special_tokens=False)["input_ids"]
    assert scorer.tokenize(TEXTS) == expected
    assert list((folder / "token_ids").iterdir()) == []
    assert "Couldn't store" in caplog.text


def test_the_store_is_used_only_when_asked_for_and_refuses_a_folder_others_could_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FLOCK_EVAL_STORE", raising=False)
    assert store.root() is None
    monkeypatch.setenv("FLOCK_EVAL_STORE", "")
    assert store.root() is None

    # Stored rows are pickles, which run code when read: only the user may have written them.
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o775)
    monkeypatch.setenv("FLOCK_EVAL_STORE", str(shared))
    with pytest.raises(PermissionError, match="writable only by you"):
        store.root()

    # An entry folder made shared before the store was is refused too, though the store isn't.
    os.chmod(shared, 0o700)
    (shared / "rows").mkdir()
    os.chmod(shared / "rows", 0o775)
    with pytest.raises(PermissionError, match="rows must be yours"):
        store.root()

    # A file or a broken link isn't a folder, and must not raise `FileExistsError`, on which the
    # Trainer skips its validation.
    (tmp_path / "file").write_text("")
    (tmp_path / "broken").symlink_to(tmp_path / "purged")
    for path in ("file", "broken", "broken/store"):
        monkeypatch.setenv("FLOCK_EVAL_STORE", str(tmp_path / path))
        with pytest.raises(NotADirectoryError):
            store.root()
