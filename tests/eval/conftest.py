from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest
import torch
from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast

from flock.eval import results, run
from flock.eval.model import ScoringModel
from flock.eval.run import EvalConfig, evaluate
from flock.eval.tasks import Dataset
from flock.eval.tasks.perplexity import _docs_by_domain

from . import toy

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Any


CORPUS = [
    "Question: Which gas do plants take in?\nAnswer: carbon dioxide",
    "Question: 臺灣最高的山是哪一座？\nAnswer: 玉山",
    "The quick brown fox jumps over the lazy dog. 繁體中文的評估。",
]


@pytest.fixture(scope="session", autouse=True)
def one_thread() -> Iterator[None]:
    """Tiny models run fastest on one CPU thread; more threads only contend."""
    threads = torch.get_num_threads()
    torch.set_num_threads(1)
    yield
    torch.set_num_threads(threads)


@pytest.fixture(scope="session")
def tokenizer() -> PreTrainedTokenizerFast:
    """A byte-level BPE tokenizer trained on a tiny corpus, with no BOS (like Qwen's)."""
    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(
        vocab_size=300,
        special_tokens=["<|endoftext|>", "<|pad|>"],
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
    )
    tok.train_from_iterator(CORPUS, trainer)
    return PreTrainedTokenizerFast(
        tokenizer_object=tok, eos_token="<|endoftext|>", pad_token="<|pad|>"
    )


@pytest.fixture(scope="session")
def lm(tokenizer: PreTrainedTokenizerFast) -> LlamaForCausalLM:
    torch.manual_seed(0)
    config = LlamaConfig(
        vocab_size=len(tokenizer),
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=2,
        max_position_embeddings=128,
        # Llama's defaults name ids 1 and 2, which are ordinary tokens here; decoding stops at
        # the generation config's end-of-sequence id.
        bos_token_id=None,
        eos_token_id=tokenizer.eos_token_id,
    )
    return LlamaForCausalLM(config).eval()


@pytest.fixture
def scorer(lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast) -> ScoringModel:
    return ScoringModel(lm, tokenizer, name="tiny@0")


@pytest.fixture
def offline_model(monkeypatch: pytest.MonkeyPatch, scorer: ScoringModel) -> None:
    """A run of `toy.TASK` finds the task by name, scores the tiny model whatever its id, and reads a clean commit."""
    monkeypatch.setitem(run.TASKS, toy.TASK.name, toy.TASK)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setenv("FLOCK_COMMIT", "abc123")


@pytest.fixture(scope="session")
def scored_once(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str, EvalConfig], Path]:
    """Scores a config the first time a test asks for `name` and returns that run's folder every time, for tests that only read it."""
    folders: dict[str, Path] = {}

    def score(name: str, config: EvalConfig) -> Path:
        if name not in folders:
            out = tmp_path_factory.mktemp(name)
            evaluate(dataclasses.replace(config, out=out))
            folders[name] = out
        return folders[name]

    return score


@pytest.fixture
def two_runs(
    monkeypatch: pytest.MonkeyPatch,
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
    scored_once: Callable[[str, EvalConfig], Path],
) -> list[Path]:
    """The folders of two tiny models' runs of every prompt path, for tests that only read them."""
    torch.manual_seed(1)
    pair = {"tiny@0": lm, "tiny@1": LlamaForCausalLM(lm.config).eval()}
    monkeypatch.setattr(
        ScoringModel,
        "from_pretrained",
        lambda name, **kwargs: ScoringModel(pair[name], tokenizer, name=name),
    )
    for task in toy.PROMPT_PATHS:
        monkeypatch.setitem(run.TASKS, task.name, task)
    names = tuple(task.name for task in toy.PROMPT_PATHS)
    # `toy:generative_code` runs the tiny models' text as programs, which fail harmlessly.
    return [
        scored_once(f"every-path-{name}", EvalConfig(model=name, tasks=names, run_code=True))
        for name in pair
    ]


@pytest.fixture(autouse=True)
def offline_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every task in every eval test reads `toy.ROWS` by split instead of downloading. A test that loads another task must patch `Dataset.load` with rows in that task's format."""
    monkeypatch.setattr(Dataset, "load", toy.load)
    # A developer's own staging root must not send `real_load` tests to staged copies.
    monkeypatch.delenv("FLOCK_EVAL_HUB", raising=False)
    # Nor may a test read a developer's stored rows or token ids, or write its own there. A test
    # of the store gives it a folder of its own.
    monkeypatch.delenv("FLOCK_EVAL_STORE", raising=False)
    # Perplexity tasks keep the last split they loaded. Cleared so a test that patches
    # `Dataset.load` again never reads another test's rows.
    _docs_by_domain.cache_clear()


@pytest.fixture(autouse=True)
def no_disk_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Results and predictions aren't flushed to disk: no test cuts the power, and a thousand flushes slow the tests of other workers that time a server on the same disk."""
    monkeypatch.setattr(results, "_to_disk", lambda file: None)


@pytest.fixture(scope="session")
def real_load() -> Callable[..., list[dict[str, Any]]]:
    """The real `Dataset.load`, for tests of loading itself. Session scope: pytest builds it before the function-scoped `offline_rows` patches the method, and no patch outlives its test."""
    return Dataset.load


@pytest.fixture
def rows_by_split() -> Iterator[dict[str, list[dict[str, Any]]]]:
    """A split-to-rows table that `Dataset.load` reads instead of the Hub while the test runs."""
    rows: dict[str, list[dict[str, Any]]] = {}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Dataset, "load", lambda dataset, split=None: rows[split or dataset.split])
        yield rows
