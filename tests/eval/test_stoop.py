from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import torch

import flock.eval.model
from flock.eval.model import ScoringModel, folder_digest
from flock.eval.requests import Request, Sampling
from flock.eval.run import EvalConfig, evaluate
from flock.eval.stoop import StoopEngine

if TYPE_CHECKING:
    from collections.abc import Iterator

    from transformers import LlamaForCausalLM, PreTrainedTokenizerFast


@pytest.fixture
def binary(tmp_path: Path) -> Path:
    """An executable that runs the fake engine as `stoop-eval` would be run."""
    path = tmp_path / "stoop-eval"
    fake = Path(__file__).with_name("fake_stoop.py")
    path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
    path.chmod(0o755)
    return path


@pytest.fixture
def export(tmp_path: Path, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast) -> Path:
    """The tiny model as a local folder in the Hugging Face format."""
    folder = tmp_path / "export"
    lm.save_pretrained(folder)
    tokenizer.save_pretrained(folder)
    return folder


@pytest.fixture
def engine(tmp_path: Path, binary: Path, export: Path) -> Iterator[StoopEngine]:
    engine = StoopEngine(binary, export, 256, torch.device("cpu"), keep=tmp_path / "kept")
    yield engine
    engine.close()


def requests() -> list[Request]:
    # A context longer than the model's 128 positions loses tokens from the left on both paths.
    return [
        Request("Question: Which gas do plants take in?\nAnswer:", " carbon dioxide"),
        Request("", "玉山"),
        Request("The quick brown fox " * 60, " jumps over the lazy dog."),
        Request("臺灣最高的山是哪一座？", " 玉山"),
    ]


def test_the_engine_answers_as_the_pytorch_path(
    engine: StoopEngine, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    torch_path = ScoringModel(lm, tokenizer, name="tiny@0")
    on_engine = ScoringModel(engine, tokenizer, name="tiny@0")
    expected = torch_path.loglikelihood(requests(), tokens=True)
    scores = on_engine.loglikelihood(requests(), tokens=True)

    assert expected.tokens_cut[2] > 0
    torch.testing.assert_close(scores.logprob, expected.logprob, atol=1e-4, rtol=0)
    assert scores.is_greedy.tolist() == expected.is_greedy.tolist()
    assert scores.tokens_cut.tolist() == expected.tokens_cut.tolist()
    got, want = scores.continuation_tokens, expected.continuation_tokens
    assert got is not None and want is not None
    assert got.lengths == want.lengths
    assert got.token_ids.tolist() == want.token_ids.tolist()
    assert got.rank.tolist() == want.rank.tolist()
    for name in ("logprob", "entropy", "top1_logprob", "logprob_std"):
        torch.testing.assert_close(getattr(got, name), getattr(want, name), atol=1e-4, rtol=0)
    assert on_engine.attention == f"stoop-eval@{engine.digest[:12]}"
    assert on_engine.sdpa_backend is None


def test_rolling_windows_score_on_the_engine(
    engine: StoopEngine, lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    texts = ["The quick brown fox jumps over the lazy dog. " * 12, "繁體中文的評估。"]
    expected = ScoringModel(lm, tokenizer, name="tiny@0").rolling_loglikelihood(texts, 64)
    on_engine = ScoringModel(engine, tokenizer, name="tiny@0")
    scores = on_engine.rolling_loglikelihood(texts, 64)

    torch.testing.assert_close(scores.logprob, expected.logprob, atol=1e-3, rtol=0)
    assert scores.is_greedy.tolist() == expected.is_greedy.tolist()


def test_kept_files_stay_in_order(
    tmp_path: Path, engine: StoopEngine, tokenizer: PreTrainedTokenizerFast
) -> None:
    on_engine = ScoringModel(engine, tokenizer, name="tiny@0")
    on_engine.loglikelihood(requests()[:2])
    on_engine.loglikelihood(requests()[2:])

    assert sorted(path.name for path in (tmp_path / "kept").iterdir()) == [
        "000001.requests.safetensors",
        "000001.results.safetensors",
        "000002.requests.safetensors",
        "000002.results.safetensors",
    ]


def test_no_requests_never_reach_the_engine(engine: StoopEngine) -> None:
    logprob, is_greedy, values = engine.score([], [], tokens=True)

    assert logprob.shape == is_greedy.shape == (0,)
    assert values is not None and values.lengths == ()
    assert engine.calls == 0


def test_a_failed_request_raises(engine: StoopEngine) -> None:
    # A token id past the vocabulary fails in the engine, which answers on its line.
    with pytest.raises(RuntimeError, match="stoop-eval failed"):
        engine.score([[1, 10**6]], [1], tokens=False)


def test_an_engine_that_exits_at_once_raises(tmp_path: Path, export: Path) -> None:
    binary = tmp_path / "stoop-eval"
    binary.write_text("#!/bin/sh\nexit 1\n")
    binary.chmod(0o755)

    with pytest.raises(RuntimeError, match="before it was ready"):
        StoopEngine(binary, export, 256, torch.device("cpu"))


def test_the_engine_scores_local_folders_only(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="local folder only"):
        EvalConfig(model="org/model@main", tasks=("arc_easy",), engine=tmp_path / "stoop-eval")
    with pytest.raises(ValueError, match="give engine too"):
        EvalConfig(model="org/model@main", tasks=("arc_easy",), engine_keep=tmp_path)
    # Loaded directly too, before any hub is asked to resolve the id.
    for model_id in ("flock:acme/m@3", "org/model@main"):
        with pytest.raises(ValueError, match="local folder only"):
            ScoringModel.from_pretrained(model_id, engine=tmp_path / "stoop-eval", device="cuda")


def test_a_kept_folder_is_new_and_private(
    tmp_path: Path, binary: Path, engine: StoopEngine
) -> None:
    assert (tmp_path / "kept").stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError):
        StoopEngine(binary, tmp_path / "export", 256, torch.device("cpu"), keep=tmp_path / "kept")


def test_a_result_file_of_another_size_raises(tmp_path: Path, export: Path) -> None:
    # An engine that answers ok with one score whatever it was asked.
    script = tmp_path / "short.py"
    script.write_text(
        "import sys\n"
        "import numpy as np\n"
        "from safetensors.numpy import save_file\n"
        "print('ready', flush=True)\n"
        "for line in sys.stdin:\n"
        "    out = {'logprob': np.zeros(1, np.float32), 'is_greedy': np.zeros(1, np.int32)}\n"
        "    save_file(out, line.split('\\t')[1].strip(), {'format': 'stoop-eval-results/1'})\n"
        "    print('ok\\t0', flush=True)\n"
    )
    binary = tmp_path / "stoop-eval"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    binary.chmod(0o755)
    engine = StoopEngine(binary, export, 256, torch.device("cpu"))
    try:
        assert engine.score([[1, 2]], [1], tokens=False)[0].shape == (1,)
        with pytest.raises(RuntimeError, match="logprob isn't 2 values"):
            engine.score([[1, 2], [3, 4]], [1, 1], tokens=False)
    finally:
        engine.close()


def test_an_engine_run_is_bf16_on_cuda_and_never_generates(tmp_path: Path) -> None:
    binary = tmp_path / "stoop-eval"
    model = "local:/m@" + "0" * 64
    with pytest.raises(ValueError, match="bfloat16"):
        EvalConfig(model=model, tasks=("arc_easy",), engine=binary, dtype="float32")
    with pytest.raises(ValueError, match="on cuda"):
        EvalConfig(model=model, tasks=("arc_easy",), engine=binary, device="cpu")
    # Refused before the model loads, so the folder need not exist.
    with pytest.raises(ValueError, match="generate"):
        evaluate(EvalConfig(model=model, tasks=("gsm8k",), engine=binary, out=tmp_path / "out"))


def test_an_engine_run_loads_no_pytorch_weights(
    monkeypatch: pytest.MonkeyPatch, binary: Path, export: Path
) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("PyTorch loaded the weights")

    monkeypatch.setattr(flock.eval.model.AutoModelForCausalLM, "from_pretrained", refuse)
    # A CUDA device with no index sets nothing in the engine's environment, so the fake engine
    # starts on a machine with no GPU.
    model = ScoringModel.from_pretrained(
        f"local:{export}@{folder_digest(export)}", device="cuda", engine=binary
    )
    try:
        assert model.engine is not None
        assert (model.device.type, model.dtype, model.max_length) == ("cuda", torch.bfloat16, 128)
        assert model.attention == f"stoop-eval@{model.engine.digest[:12]}"
        with pytest.raises(TypeError, match="never generates"):
            model.generate([[1, 2]], Sampling(max_new_tokens=1, stops=()))
    finally:
        if model.engine is not None:
            model.engine.close()


def test_an_engine_is_closed_when_the_folder_changes_as_it_loads(
    monkeypatch: pytest.MonkeyPatch, binary: Path, export: Path
) -> None:
    digest = folder_digest(export)
    closed = []
    close = StoopEngine.close
    monkeypatch.setattr(StoopEngine, "close", lambda self: (closed.append(self), close(self)))
    # The first hash checks the folder before the engine starts; the second, after, sees it moved.
    hashes = iter([digest, "0" * 64])
    monkeypatch.setattr(flock.eval.model, "folder_digest", lambda folder: next(hashes))

    with pytest.raises(ValueError, match="changed while the engine loaded it"):
        ScoringModel.from_pretrained(f"local:{export}@{digest}", device="cuda", engine=binary)
    assert len(closed) == 1


def test_the_engine_refuses_what_it_cannot_score(binary: Path, export: Path) -> None:
    model = f"local:{export}@{folder_digest(export)}"
    with pytest.raises(ValueError, match="BF16 on cuda"):
        ScoringModel.from_pretrained(model, device="cpu", engine=binary)
    with pytest.raises(ValueError, match="BF16 on cuda"):
        ScoringModel.from_pretrained(model, device="cuda", dtype=torch.float32, engine=binary)
