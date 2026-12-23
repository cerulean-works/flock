from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import shlex
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

import datasets
import pytest
import tokenizers
import torch
from click.testing import CliRunner
from sentencepiece import SentencePieceTrainer

from flock.eval import cli, metrics, run
from flock.eval.metrics import ChoiceScores
from flock.eval.model import ScoringModel
from flock.eval.provenance import Provenance
from flock.eval.requests import Request
from flock.eval.results import Results, SuiteResult, prediction_rows, write_predictions
from flock.eval.run import EvalConfig, evaluate, score_task
from flock.eval.tasks import Choice, MCDoc, MCRequests, Suite, cloze
from flock.eval.tokenizer import SentencePieceTokenizer

from .toy import PROMPT_PATHS, PROVENANCE, TASK, TEXT_TASK, task_result

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import Any

    from transformers import LlamaForCausalLM, PreTrainedTokenizerFast

    from flock.eval.model import Encoded, Scores


@pytest.fixture
def offline_model(monkeypatch: pytest.MonkeyPatch, scorer: ScoringModel) -> None:
    monkeypatch.setitem(run.TASKS, TASK.name, TASK)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setenv("FLOCK_COMMIT", "abc123")


def test_evaluate_writes_results_and_predictions(offline_model: None, tmp_path: Path) -> None:
    results = evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path))

    data = json.loads((tmp_path / "results.json").read_text())
    assert data["schema_version"] == 13
    assert data["provenance"]["model"] == "tiny@0"
    assert data["provenance"]["model_digest"] is None  # only a Flock version has one
    assert data["provenance"]["flock_commit"] == "abc123"
    assert data["provenance"]["command"] is None  # the Python API names no command
    assert data["provenance"]["dtype"] == "float32"
    assert data["provenance"]["max_length"] == 128
    assert data["provenance"]["add_bos"] is False
    assert data["provenance"]["attention"] == "sdpa"
    assert data["provenance"]["sdpa_backend"] is None  # no pin on the CPU
    assert data["provenance"]["tokenizers"] == tokenizers.__version__
    assert data["provenance"]["datasets"] == datasets.__version__
    [task] = data["tasks"]
    assert task["task"] == "toy"
    assert task["num_docs"] == 2
    assert task["task_hash"] == TASK.requests(*TASK.load()).hash
    assert task["dataset"] == dataclasses.asdict(TASK.dataset)
    assert list(task["metrics"]) == list(TASK.reported_metrics)
    assert all(0 <= task["metrics"][m] <= 1 for m in task["metrics"] if m.startswith("acc"))
    assert task["metrics"]["bpb"] > 0
    assert task["docs_per_second"] > 0
    assert task["truncation"] == {"requests": 0, "docs": 0, "max_tokens_cut": 0}
    assert results.tasks[0].metrics == task["metrics"]
    assert data["suites"] == []

    lines = (tmp_path / "predictions" / "toy.jsonl").read_text().splitlines()
    header, first, second = map(json.loads, lines)
    assert list(header) == ["prompt"]  # the text every context starts with, once
    assert (first["id"], first["gold"], len(first["logprob"])) == ("q-1", 0, 3)
    assert len(first["choices"]) == 3 and isinstance(first["question"], str)
    assert len(second["logprob_uncond"]) == 4
    # Each doc's outcome under the primary metric, which averages to its value.
    assert type(first["correct"]) is bool
    assert (first["correct"] + second["correct"]) / 2 == task["metrics"]["acc_per_char"]

    with pytest.raises(FileExistsError):  # a second run can't replace this one
        results.write(tmp_path)
    with pytest.raises(TypeError):  # a file can't claim another layout
        Results(results.provenance, [], schema_version=3)  # ty: ignore[unknown-argument]


def test_predictions_recompute_every_metric_and_the_truncation(
    offline_model: None,
    monkeypatch: pytest.MonkeyPatch,
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
    tmp_path: Path,
) -> None:
    # A short `max_length` cuts the few-shot contexts, so the truncation counts aren't all 0.
    short = ScoringModel(lm, tokenizer, name="tiny@0", max_length=16)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: short)
    [task] = evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path)).tasks
    lines = (tmp_path / "predictions" / "toy.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines[1:]]  # after the header

    def accuracy(score: Callable[[dict[str, Any], int], float]) -> float:
        hits = 0
        for row in rows:
            scores = [score(row, i) for i in range(len(row["logprob"]))]
            hits += scores.index(max(scores)) == row["gold"]  # ties go to the first choice
        return hits / len(rows)

    def bpb(row: dict[str, Any], i: int) -> float:
        return -row["logprob"][i] / row["num_bytes"][i] / math.log(2)

    recomputed = {
        "acc_raw": accuracy(lambda row, i: row["logprob"][i]),
        "acc_per_token": accuracy(lambda row, i: row["logprob"][i] / row["num_tokens"][i]),
        "acc_per_char": accuracy(lambda row, i: row["logprob"][i] / row["num_chars"][i]),
        "acc_per_byte": accuracy(lambda row, i: -bpb(row, i)),
        "acc_uncond": accuracy(lambda row, i: row["logprob"][i] - row["logprob_uncond"][i]),
        "bpb": sum(bpb(row, row["gold"]) for row in rows) / len(rows),
    }
    assert recomputed == pytest.approx(task.metrics, abs=1e-6)
    # `correct` is the primary metric's pick, `acc_per_char`, doc by doc.
    for row in rows:
        per_char = [row["logprob"][i] / row["num_chars"][i] for i in range(len(row["logprob"]))]
        assert row["correct"] == (per_char.index(max(per_char)) == row["gold"])
        assert row["pick"] == per_char.index(max(per_char))

    cuts = [row["tokens_cut"] + row["tokens_cut_uncond"] for row in rows]
    assert task.truncation.requests == sum(sum(n > 0 for n in cut) for cut in cuts) > 0
    assert task.truncation.docs == sum(any(cut) for cut in cuts)
    assert task.truncation.max_tokens_cut == max(max(cut) for cut in cuts)


def resegmenting_scorer(
    lm: LlamaForCausalLM, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> ScoringModel:
    """A scorer on a SentencePiece tokenizer whose joined texts never start with their contexts."""
    SentencePieceTrainer.train(
        sentence_iterator=iter(["the quick brown fox", "jumps over the lazy dog"]),
        model_prefix=str(tmp_path / "sp"),
        vocab_size=30,
        hard_vocab_limit=False,
        num_threads=1,
    )
    tokenizer = SentencePieceTokenizer(tmp_path / "sp.model")
    processor = SimpleNamespace(encode=lambda texts: [[len(text) % 7, 1] for text in texts])
    monkeypatch.setattr(tokenizer, "processor", processor)
    return ScoringModel(lm, tokenizer, name="tiny@0", max_length=16)


def test_a_refused_request_fails_before_any_task_scores(
    offline_model: None, lm: LlamaForCausalLM, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scorer = resegmenting_scorer(lm, monkeypatch, tmp_path)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setattr(ScoringModel, "loglikelihood", None)  # scoring would fail on None
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="toy: the continuation changes the context's tokens"):
        evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=out))
    assert not (out / "predictions" / "toy.jsonl").exists()


def test_a_short_window_fails_before_any_task_is_tokenized(
    offline_model: None,
    lm: LlamaForCausalLM,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    resegmenting = resegmenting_scorer(lm, monkeypatch, tmp_path)
    short = ScoringModel(lm, resegmenting.tokenizer, name="tiny@0", max_length=4)
    assert short.checks_resegmentation
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: short)
    monkeypatch.setitem(run.TASKS, TEXT_TASK.name, TEXT_TASK)
    monkeypatch.setattr(
        run, "prepare_task", lambda *args: pytest.fail("tokenized before the check")
    )
    # The multiple-choice task comes first, so a check sharing its loop would tokenize it first.
    with pytest.raises(ValueError, match="window 8 is above tiny@0's max_length 4"):
        evaluate(EvalConfig(model="tiny@0", tasks=("toy", TEXT_TASK.name)))


def test_provenance_is_collected_before_scoring(
    offline_model: None, scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = []
    collect = Provenance.collect
    loglikelihood = scorer.loglikelihood
    monkeypatch.setattr(
        Provenance, "collect", lambda **kwargs: events.append("provenance") or collect(**kwargs)
    )
    monkeypatch.setattr(
        scorer,
        "loglikelihood",
        lambda *args, **kwargs: events.append("score") or loglikelihood(*args, **kwargs),
    )

    evaluate(EvalConfig(model="tiny@0", tasks=("toy",)))

    assert events == ["provenance", "score"]


def test_a_task_is_ranked_once_when_its_predictions_are_written(
    offline_model: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = []
    ranking_scores = metrics.ranking_scores

    def counted(scores: ChoiceScores) -> dict[str, torch.Tensor]:
        calls.append(scores)
        return ranking_scores(scores)

    monkeypatch.setattr(metrics, "ranking_scores", counted)
    monkeypatch.setattr(run, "ranking_scores", counted)

    evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path))

    assert len(calls) == 1


OTHER = dataclasses.replace(TASK, name="other", primary_metric="acc_raw")
RC = Suite("toy:rc", (TASK, OTHER))
BPB = Suite("toy:bpb", (TASK, OTHER), metric="bpb")
GROUP = Suite("toys", (RC, BPB), scored=False)


@pytest.fixture
def toy_suites(offline_model: None, monkeypatch: pytest.MonkeyPatch) -> None:
    for suite in GROUP.suites:
        monkeypatch.setitem(run.SUITES, suite.name, suite)


def test_a_local_folder_scores_under_the_id_digest_prints(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    lm: LlamaForCausalLM,
    tokenizer: PreTrainedTokenizerFast,
) -> None:
    monkeypatch.setitem(run.TASKS, TASK.name, TASK)
    lm.save_pretrained(tmp_path / "export")
    tokenizer.save_pretrained(tmp_path / "export")

    printed = CliRunner().invoke(cli.main, ["digest", str(tmp_path / "export")])
    assert printed.exit_code == 0, printed.output
    model_id = printed.output.strip()
    digest = model_id.rpartition("@")[2]
    for out in ("first", "second"):
        evaluate(EvalConfig(model=model_id, tasks=("toy",), out=tmp_path / out, device="cpu"))

    first, second = (
        json.loads((tmp_path / out / "results.json").read_text()) for out in ("first", "second")
    )
    assert first["provenance"]["model"] == second["provenance"]["model"] == f"local:{digest}"
    assert first["provenance"]["model_digest"] == digest


def test_evaluate_scores_suites_and_each_task_once(toy_suites: None, tmp_path: Path) -> None:
    results = evaluate(EvalConfig(model="tiny@0", tasks=("toy",), suites=("toys",), out=tmp_path))

    assert [task.task for task in results.tasks] == ["toy", "other"]
    toy, other = (task.metrics for task in results.tasks)
    data = json.loads((tmp_path / "results.json").read_text())
    hashes = {suite["suite"]: suite.pop("suite_hash") for suite in data["suites"]}
    assert data["suites"] == [
        {
            "suite": "toy:rc",
            "members": ["toy", "other"],
            "metric": None,
            "score": pytest.approx((toy["acc_per_char"] + other["acc_raw"]) / 2),
        },
        {
            "suite": "toy:bpb",
            "members": ["toy", "other"],
            "metric": "bpb",
            "score": pytest.approx((toy["bpb"] + other["bpb"]) / 2),
        },
        {"suite": "toys", "members": ["toy:rc", "toy:bpb"], "metric": None, "score": None},
    ]

    # The hash results.md defines, written out once.
    toy_hash, other_hash = (task.task_hash for task in results.tasks)
    rc = {
        "suite": "toy:rc",
        "metric": None,
        "scored": True,
        "members": [["toy", toy_hash], ["other", other_hash]],
    }
    assert hashes["toy:rc"] == hashlib.sha256(json.dumps(rc, sort_keys=True).encode()).hexdigest()


def test_a_suite_hash_moves_with_any_hash_below_it(
    toy_suites: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def suite_hashes(**kwargs: Any) -> dict[str, str]:
        results = evaluate(EvalConfig(model="tiny@0", suites=("toys",), **kwargs))
        return {suite.suite: suite.suite_hash for suite in results.suites}

    before = suite_hashes()
    assert suite_hashes() == before
    assert before["toy:rc"] != before["toy:bpb"]  # same members, another metric

    # A limit changes both task hashes, so every suite above them moves.
    limited = suite_hashes(limit=1)
    assert all(limited[name] != before[name] for name in before)

    # One member suite changes: it and the group move, its sibling doesn't.
    bpb = Suite("toy:bpb", (TASK,), metric="bpb")
    monkeypatch.setitem(run.SUITES, "toys", Suite("toys", (RC, bpb), scored=False))
    after = suite_hashes()
    assert after["toy:rc"] == before["toy:rc"]
    assert after["toy:bpb"] != before["toy:bpb"]
    assert after["toys"] != before["toys"]

    # Only the metric differs: the hash still moves.
    rc_raw = Suite("toy:rc", (TASK, OTHER), metric="acc_raw")
    monkeypatch.setitem(run.SUITES, "toys", Suite("toys", (rc_raw, BPB), scored=False))
    assert suite_hashes()["toy:rc"] != before["toy:rc"]


def test_about_moves_no_task_or_suite_hash(
    toy_suites: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def hashes() -> dict[str, str]:
        results = evaluate(EvalConfig(model="tiny@0", suites=("toys",)))
        tasks = {task.task: task.task_hash for task in results.tasks}
        return tasks | {suite.suite: suite.suite_hash for suite in results.suites}

    before = hashes()
    # Every task and suite reworded: the sentence only tells a reader what each one is.
    task = dataclasses.replace(TASK, about="Reworded.")
    other = dataclasses.replace(OTHER, about="Reworded too.")
    rc = Suite("toy:rc", (task, other), about="A reworded suite.")
    bpb = Suite("toy:bpb", (task, other), metric="bpb", about="Another.")
    for suite in Suite("toys", (rc, bpb), scored=False, about="The group.").suites:
        monkeypatch.setitem(run.SUITES, suite.name, suite)
    assert hashes() == before


def test_evaluate_rejects_two_tasks_under_one_name(
    toy_suites: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(run.TASKS, "other", dataclasses.replace(OTHER, description="x"))
    with pytest.raises(ValueError, match="two different definitions are named other"):
        evaluate(EvalConfig(model="tiny@0", tasks=("other",), suites=("toy:rc",)))


def test_evaluate_rejects_a_suite_named_like_a_task(
    toy_suites: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(run.SUITES, "toys", Suite("toys", (Suite("toy", (TASK,)), RC)))
    with pytest.raises(ValueError, match=r"share the names \['toy'\]"):
        evaluate(EvalConfig(model="tiny@0", suites=("toys",)))


def test_evaluate_rejects_a_task_named_suites(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(run.TASKS, "suites", dataclasses.replace(TASK, name="suites"))
    with pytest.raises(ValueError, match="named suites"):
        evaluate(EvalConfig(model="tiny@0", tasks=("suites",)))


def test_evaluate_rejects_two_suites_under_one_name(
    toy_suites: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    clash = Suite("toy:rc", (TASK,))
    monkeypatch.setitem(run.SUITES, "other", Suite("other", (clash,)))
    with pytest.raises(ValueError, match="two different definitions are named toy:rc"):
        evaluate(EvalConfig(model="tiny@0", suites=("toys", "other")))


def test_prediction_rows_drop_padded_choices_and_carry_the_text(tmp_path: Path) -> None:
    shot = MCDoc(id="s", choices=cloze("1 + 1?", ("2",)), gold=0)
    docs = (
        MCDoc(id="a", choices=cloze("?", ("x", "y")), gold=1),
        # Each choice has its own context, as in Winogrande; and multi-byte text.
        MCDoc(
            id="b", choices=(Choice("貓", " 跑"), Choice("狗", " 跑"), Choice("鳥", " 跑")), gold=0
        ),
    )
    # Doc b is shown no example, so its row says which it saw. Each row's `prompt_hash` is its
    # first request's context.
    scored = tuple(Request(c.context, c.continuation) for doc in docs for c in doc.choices)
    requests = MCRequests(docs, scored, "hash", False, "Pick one.\n\n", (shot,), ((0,), ()))
    counts = torch.tensor([[1, 2, 0], [3, 4, 5]])
    scores = ChoiceScores(
        logprob=-counts.float(),
        num_tokens=counts,
        num_chars=counts + 10,
        num_bytes=counts + 20,
        valid=counts > 0,
        is_greedy=counts > 3,
        gold=torch.tensor([1, 0]),
        tokens_cut=counts + 30,
    )

    rows = prediction_rows(
        requests, scores, correct=torch.tensor([1.0, 0.0]), pick=torch.tensor([1, 2])
    )

    assert rows == [
        {
            "id": "a",
            "gold": 1,
            "correct": True,
            "pick": 1,
            "question": "Question: ?\nAnswer:",
            "choices": [" x", " y"],  # as scored, leading space included
            "logprob": [-1.0, -2.0],
            "num_tokens": [1, 2],
            "num_chars": [11, 12],
            "num_bytes": [21, 22],
            "is_greedy": [False, False],
            "tokens_cut": [31, 32],
            "prompt_hash": hashlib.sha256(b"Question: ?\nAnswer:").hexdigest(),
        },
        {
            "id": "b",
            "gold": 0,
            "correct": False,
            "pick": 2,
            "question": None,
            "contexts": ["貓", "狗", "鳥"],
            "choices": [" 跑", " 跑", " 跑"],
            "shots": [],
            "logprob": [-3.0, -4.0, -5.0],
            "num_tokens": [3, 4, 5],
            "num_chars": [13, 14, 15],
            "num_bytes": [23, 24, 25],
            "is_greedy": [False, True, True],
            "tokens_cut": [33, 34, 35],
            "prompt_hash": hashlib.sha256("貓".encode()).hexdigest(),
        },
    ]

    short = dataclasses.replace(requests, docs=docs[:1], shown=((0,),))
    with pytest.raises(ValueError, match="1 docs but scores for 2"):
        prediction_rows(short, scores)
    with pytest.raises(ValueError, match="2 docs but outcomes for 1"):
        prediction_rows(requests, scores, correct=torch.tensor([1.0]))
    with pytest.raises(ValueError, match="2 docs but picks for 1"):
        prediction_rows(requests, scores, pick=torch.tensor([1]))
    # Without an accuracy to follow, rows have no outcome and no pick.
    rows = prediction_rows(requests, scores)
    assert all("correct" not in row and "pick" not in row for row in rows)

    # The header holds the prompt once; the text is written as UTF-8, not escaped.
    path = tmp_path / "toy.jsonl"
    write_predictions(path, requests, scores)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0]) == {
        "prompt": {
            "description": "Pick one.\n\n",
            "shots": [{"id": "s", "text": "Question: 1 + 1?\nAnswer: 2"}],
        }
    }
    assert [json.loads(line) for line in lines[1:]] == rows
    assert "貓" in lines[2]

    # A file another run wrote while this one scored is refused at write time, not replaced.
    with pytest.raises(FileExistsError):
        write_predictions(path, requests, scores)


def test_a_private_tasks_predictions_are_readable_by_their_owner_only(
    scorer: ScoringModel, tmp_path: Path
) -> None:
    private = dataclasses.replace(TASK, dataset=dataclasses.replace(TASK.dataset, private=True))
    score_task(scorer, private, out=tmp_path)

    # They hold the dataset's text from schema 11 on. A public task's file keeps the umask's mode.
    assert (tmp_path / "predictions/toy.jsonl").stat().st_mode & 0o777 == 0o600


def test_score_task_refuses_an_existing_predictions_file(
    scorer: ScoringModel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    score_task(scorer, TASK, out=tmp_path)
    monkeypatch.setattr(scorer, "loglikelihood", None)  # scoring again would fail on None

    with pytest.raises(FileExistsError, match="Pass a new out directory"):
        score_task(scorer, TASK, out=tmp_path)


def test_a_task_timed_at_zero_seconds_has_no_throughput(
    offline_model: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only `run`'s clock stops: other libraries keep the real `time`.
    monkeypatch.setattr(run, "time", SimpleNamespace(perf_counter=lambda: 0.0))

    results = evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path))

    [task] = json.loads((tmp_path / "results.json").read_text())["tasks"]
    assert task["docs_per_second"] is None
    assert "docs/s" not in cli.format_results(results, verbose=True)


def test_score_task_does_not_depend_on_batching(scorer: ScoringModel) -> None:
    one_batch = score_task(scorer, TASK)
    scorer.batch_tokens = 1
    assert score_task(scorer, TASK).metrics == pytest.approx(one_batch.metrics, abs=1e-5)


def test_score_task_averages_greedy_match_over_gold_only_docs(
    scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gold_only = next(task for task in PROMPT_PATHS if task.name == "toy:gold_only")
    loglikelihood = scorer.loglikelihood

    def second_doc_greedy(
        requests: Sequence[Request], encoded: Sequence[Encoded] | None = None, **kwargs: Any
    ) -> Scores:
        scores = loglikelihood(requests, encoded, **kwargs)
        return dataclasses.replace(scores, is_greedy=torch.tensor([False, True]))

    monkeypatch.setattr(scorer, "loglikelihood", second_doc_greedy)
    result = score_task(scorer, gold_only, out=tmp_path)

    assert list(result.metrics) == ["acc_greedy", "bpb"]
    assert result.metrics["acc_greedy"] == 0.5  # one doc of two, read from its one request
    lines = (tmp_path / "predictions" / "toy:gold_only.jsonl").read_text().splitlines()[1:]
    assert [json.loads(line)["is_greedy"] for line in lines] == [[False], [True]]
    assert [json.loads(line)["correct"] for line in lines] == [False, True]  # acc_greedy's
    assert all("pick" not in json.loads(line) for line in lines)  # it ranks no choices


def test_a_task_read_first_by_bpb_writes_no_outcome(scorer: ScoringModel, tmp_path: Path) -> None:
    by_bpb = dataclasses.replace(TASK, primary_metric="bpb")
    score_task(scorer, by_bpb, out=tmp_path)

    lines = (tmp_path / "predictions" / "toy.jsonl").read_text().splitlines()[1:]
    assert all("correct" not in json.loads(line) for line in lines)
    assert all("pick" not in json.loads(line) for line in lines)


def test_score_task_reports_only_the_tasks_metrics(scorer: ScoringModel) -> None:
    gold_only = dataclasses.replace(TASK, metrics=("bpb",), primary_metric="bpb")
    assert list(score_task(scorer, gold_only).metrics) == ["bpb"]
    assert list(score_task(scorer, TASK).metrics) == list(TASK.reported_metrics)


def test_score_task_records_truncation(
    lm: LlamaForCausalLM, tokenizer: PreTrainedTokenizerFast
) -> None:
    scorer = ScoringModel(lm, tokenizer, name="tiny@0", max_length=16)
    built = TASK.requests(*TASK.load())
    conditional = sum(len(doc.choices) for doc in built.docs)
    # A window holds `max_length + 1` tokens: the model's input, then the last target.
    window = scorer.max_length + 1
    cuts = [max(0, sum(map(len, scorer.encode(r))) - window) for r in built.requests]
    # The few-shot contexts are cut, the short unconditional ones that follow them aren't.
    assert all(cuts[:conditional]) and not any(cuts[conditional:])

    truncation = score_task(scorer, TASK).truncation

    assert (truncation.requests, truncation.docs) == (conditional, len(built.docs))
    assert truncation.max_tokens_cut == max(cuts)


def test_evaluate_rejects_unknown_task_or_suite() -> None:
    with pytest.raises(KeyError, match="unknown tasks"):
        evaluate(EvalConfig(model="tiny@0", tasks=("nope",)))
    with pytest.raises(KeyError, match="unknown suites"):
        evaluate(EvalConfig(model="tiny@0", suites=("nope",)))


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({}, "at least one task or suite", id="nothing"),
        pytest.param({"tasks": ("toy", "toy")}, "tasks repeat", id="tasks"),
        pytest.param({"suites": ("toy", "toy")}, "suites repeat", id="suites"),
    ],
)
def test_eval_config_rejects_empty_or_repeated_names(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        EvalConfig(model="tiny@0", **kwargs)


def test_evaluate_refuses_a_non_empty_out(offline_model: None, tmp_path: Path) -> None:
    (tmp_path / "results.json").write_text("{}")
    with pytest.raises(FileExistsError, match="one directory holds one run"):
        evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path))
    with pytest.raises(FileExistsError):
        evaluate(EvalConfig(model="tiny@0", tasks=("toy",), out=tmp_path / "results.json"))


def test_eval_config_rejects_counts_below_one() -> None:
    with pytest.raises(ValueError, match="limit must be at least 1"):
        EvalConfig(model="tiny@0", tasks=("toy",), limit=0)
    with pytest.raises(ValueError, match="batch_tokens must be at least 1"):
        EvalConfig(model="tiny@0", tasks=("toy",), batch_tokens=0)


@pytest.mark.parametrize("flag", ["--limit", "--batch-tokens"])
def test_cli_rejects_counts_below_one(flag: str) -> None:
    argv = ["run", "--model", "m@0", "--task", "arc_easy", "--out", "o", flag, "0"]
    result = CliRunner().invoke(cli.main, argv)

    assert result.exit_code == 2
    assert "x>=1" in result.output


def test_cli_runs_and_prints_each_tasks_primary_metric(
    offline_model: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    argv = ["run", "--model", "tiny@0", "--task", "arc_easy", "--out", str(tmp_path)]
    # `--task` only accepts registered names, fixed when the CLI is imported, so the toy task
    # runs under the name `arc_easy`.
    monkeypatch.setitem(run.TASKS, "arc_easy", TASK)
    # The CLI records `sys.argv`, which `CliRunner` leaves alone, so it is set as the `flock`
    # script sees it.
    monkeypatch.setattr(sys, "argv", ["/venv/bin/flock", "eval", *argv])

    result = CliRunner().invoke(cli.main, argv, catch_exceptions=False)

    out = result.output.splitlines()
    assert out[0] == "model tiny@0  flock abc123"
    assert out[1].split()[2:] == ["acc_per_char", "docs", "2"]
    data = json.loads((tmp_path / "results.json").read_text())
    assert data["provenance"]["command"] == shlex.join(["flock", "eval", *argv])


def test_run_loads_the_weights_in_the_dtype_asked_for(
    offline_model: None, scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = []

    def from_pretrained(*args: Any, **kwargs: Any) -> ScoringModel:
        loaded.append(kwargs["dtype"])
        return scorer

    monkeypatch.setattr(ScoringModel, "from_pretrained", from_pretrained)
    monkeypatch.setitem(run.TASKS, "arc_easy", TASK)
    argv = ["run", "--model", "tiny@0", "--task", "arc_easy", "--out", str(tmp_path)]

    evaluate(EvalConfig(model="tiny@0", tasks=("arc_easy",)))
    CliRunner().invoke(cli.main, [*argv, "--dtype", "float32"], catch_exceptions=False)

    assert loaded == [torch.bfloat16, torch.float32]  # bfloat16 unless asked
    with pytest.raises(ValueError, match="dtype must be bfloat16 or float32"):
        EvalConfig(model="tiny@0", tasks=("arc_easy",), dtype="float16")  # ty: ignore[invalid-argument-type]


def test_run_passes_add_bos_to_the_model(
    offline_model: None, scorer: ScoringModel, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked = []

    def from_pretrained(*args: Any, **kwargs: Any) -> ScoringModel:
        asked.append(kwargs["add_bos"])
        return scorer

    monkeypatch.setattr(ScoringModel, "from_pretrained", from_pretrained)
    monkeypatch.setitem(run.TASKS, "arc_easy", TASK)
    argv = ["run", "--model", "tiny@0", "--task", "arc_easy", "--out", str(tmp_path)]

    evaluate(EvalConfig(model="tiny@0", tasks=("arc_easy",)))
    CliRunner().invoke(cli.main, [*argv, "--add-bos"], catch_exceptions=False)

    assert asked == [False, True]  # no BOS unless asked


def test_a_name_registered_after_the_choices_were_read_is_a_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = cli.LazyChoice(lambda: run.TASKS)
    assert TASK.name not in names.choices

    monkeypatch.setitem(run.TASKS, TASK.name, TASK)

    assert TASK.name in names.choices


def test_cli_needs_a_task_or_suite() -> None:
    result = CliRunner().invoke(cli.main, ["run", "--model", "m@0", "--out", "o"])

    assert result.exit_code == 2
    assert "at least one task or suite" in result.output


def test_cli_prints_suite_scores(
    toy_suites: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `--suite` only accepts names registered when the CLI was imported, so the toy group takes
    # a registered name.
    monkeypatch.setitem(run.SUITES, "base_easy", dataclasses.replace(GROUP, name="base_easy"))
    argv = ["run", "--model", "tiny@0", "--suite", "base_easy", "--out", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", ["/venv/bin/flock", "eval", *argv])

    result = CliRunner().invoke(cli.main, argv, catch_exceptions=False)

    out = [line.split() for line in result.output.splitlines()]
    assert out[1] == ["base_easy", "unscored", "primary", "members", "2"]
    assert out[2][0] == "toy:rc" and out[2][2:] == ["primary", "members", "2"]
    assert out[3][0] == "toy:bpb" and out[3][2:] == ["bpb", "members", "2"]
    assert len(out) == 4  # every task is in a scored suite

    verbose = ["run", "--model", "tiny@0", "--suite", "base_easy", "--verbose"]
    result = CliRunner().invoke(
        cli.main, [*verbose, "--out", str(tmp_path / "verbose")], catch_exceptions=False
    )

    assert result.output.splitlines()[-1] == "base_easy  unscored  (toy:rc, toy:bpb)"


def test_the_summary_prints_each_suite_before_its_members_then_tasks_outside_scored_suites() -> (
    None
):
    arc = task_result("arc_easy", {"acc_per_char": 0.75, "acc_raw": 0.5, "bpb": 1.25})
    mbpp = task_result("mbpp:bpb", {"bpb": 0.5}, seconds=0.0)
    # As `evaluate` orders them for `--suite base_easy --suite knowledge`: each after its members.
    suites = [
        SuiteResult("mmlu", "hash-mmlu", ["arc_easy"], None, 0.75),
        SuiteResult("base_easy:qa_rc", "hash-rc", ["mmlu", "arc_easy"], None, 0.75),
        SuiteResult("base_easy:qa_bpb", "hash-bpb", ["arc_easy", "mbpp:bpb"], "bpb", 0.875),
        SuiteResult("base_easy", "hash-be", ["base_easy:qa_rc", "base_easy:qa_bpb"], None, None),
        SuiteResult("knowledge", "hash-kn", ["mmlu"], None, 0.75),
    ]
    results = Results(PROVENANCE, [arc, mbpp], suites)

    assert cli.format_results(results).splitlines() == [
        "model tiny@0  flock abc123",
        "base_easy         unscored  primary  members 2",
        "base_easy:qa_rc   0.7500    primary  members 2",
        "mmlu              0.7500    primary  members 1",
        "base_easy:qa_bpb  0.8750    bpb  members 2",
        "knowledge         0.7500    primary  members 1",  # mmlu, held twice, prints once
    ]

    # Verbose is the full print: every metric, primary first, then the suites in results order.
    assert cli.format_results(results, verbose=True).splitlines() == [
        "model tiny@0  flock abc123",
        "arc_easy  docs 2  2.0 docs/s  hash hash-arc_eas",
        "  acc_per_char  0.7500",
        "  acc_raw       0.5000",
        "  bpb           1.2500",
        "mbpp:bpb  docs 2  hash hash-mbpp:bp",
        "  bpb  0.5000",
        "mmlu  0.7500  (arc_easy)",
        "base_easy:qa_rc  0.7500  (mmlu, arc_easy)",
        "base_easy:qa_bpb  0.8750  (arc_easy, mbpp:bpb)",
        "base_easy  unscored  (base_easy:qa_rc, base_easy:qa_bpb)",
        "knowledge  0.7500  (mmlu)",
    ]

    # Without tasks or suites only the header is left.
    assert cli.format_results(Results(PROVENANCE, [])) == "model tiny@0  flock abc123"

    # A run of tasks only has no suite lines.
    assert cli.format_results(Results(PROVENANCE, [mbpp])).splitlines()[1:] == [
        "mbpp:bpb  0.5000    bpb  docs 2"
    ]

    # A task given next to the suites, held by none of them, still prints.
    piqa = task_result("piqa", {"acc_raw": 0.25})
    assert cli.format_results(Results(PROVENANCE, [arc, mbpp, piqa], suites)).splitlines()[-1] == (
        "piqa              0.2500    acc_raw  docs 2"
    )
