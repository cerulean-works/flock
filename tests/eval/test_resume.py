from __future__ import annotations

import dataclasses
import json
from typing import TYPE_CHECKING

import pytest
from click.testing import CliRunner

from flock.eval import cli, results, run
from flock.eval.model import ScoringModel
from flock.eval.results import Results
from flock.eval.run import EvalConfig, evaluate, merge_shards
from flock.eval.tasks import Dataset, Suite

from . import toy
from .toy import PROMPT_PATHS, TASK, TEXT_TASK

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any


# Every kind of task: choices with per-token values, sampled continuations, and perplexity.
GENERATIVE = next(task for task in PROMPT_PATHS if task.name == "toy:generative")
TASKS = (
    TASK,
    dataclasses.replace(GENERATIVE, name="toy_generative"),
    TEXT_TASK,
    dataclasses.replace(TASK, name="other"),
)
SUITE = Suite("toys", (TASK, TASKS[3]))
NAMES = tuple(task.name for task in TASKS)


@pytest.fixture(autouse=True)
def offline_run(monkeypatch: pytest.MonkeyPatch, scorer: ScoringModel) -> None:
    for task in TASKS:
        monkeypatch.setitem(run.TASKS, task.name, task)
    monkeypatch.setitem(run.SUITES, SUITE.name, SUITE)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setenv("FLOCK_COMMIT", "abc123")


def config(out: Path, **kwargs: Any) -> EvalConfig:
    whole = EvalConfig(model="tiny@0", tasks=NAMES, suites=("toys",), out=out)
    return dataclasses.replace(whole, **kwargs)


@pytest.fixture
def kill(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Runs a config and kills it while it scores the task after its first `finished` ones, with that task's files half written."""

    def killed(config: EvalConfig, finished: int) -> None:
        score, scored = run.score_task, []

        def score_or_die(model: Any, task: Any, *args: Any, **kwargs: Any) -> Any:
            if len(scored) == finished:
                assert config.out is not None
                (config.out / "predictions").mkdir(exist_ok=True)
                for suffix in ("jsonl", "tokens.parquet"):
                    (config.out / "predictions" / f"{task.name}.{suffix}").write_text('{"id"')
                raise KeyboardInterrupt
            scored.append(task.name)
            return score(model, task, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(run, "score_task", score_or_die)
            with pytest.raises(KeyboardInterrupt):
                evaluate(config)

    return killed


def comparable(folder: Path) -> dict[str, Any]:
    """A run's results without its clock and what `resume` documents as its own."""
    data = json.loads((folder / "results.json").read_text())
    del data["provenance"]["created_at"], data["provenance"]["command"]
    for task in data["tasks"]:
        del task["seconds"], task["stages"], task["docs_per_second"]
    return data


def files(folder: Path) -> dict[str, bytes]:
    """The bytes of every file of a run but its results."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and path.name != "results.json"
    }


@pytest.mark.parametrize("finished", range(len(TASKS)))
def test_a_run_killed_at_any_task_and_resumed_is_the_uninterrupted_run(
    kill: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    finished: int,
) -> None:
    evaluate(config(tmp_path / "whole"))
    kill(config(tmp_path / "killed", command="first"), finished)
    # Unfinished runs never look finished.
    assert not (tmp_path / "killed" / "results.json").exists()
    partial = json.loads((tmp_path / "killed" / "partial.json").read_text())
    assert [task["task"] for task in partial["tasks"]] == list(NAMES[:finished])

    scored = []
    score = run.score_task

    def record(model: Any, task: Any, *args: Any, **kwargs: Any) -> Any:
        scored.append(task.name)
        return score(model, task, *args, **kwargs)

    monkeypatch.setattr(run, "score_task", record)
    evaluate(config(tmp_path / "killed", command="second", resume=True))

    assert scored == list(NAMES[finished:])
    assert comparable(tmp_path / "killed") == comparable(tmp_path / "whole")
    assert files(tmp_path / "killed") == files(tmp_path / "whole")
    provenance = json.loads((tmp_path / "killed" / "results.json").read_text())["provenance"]
    assert provenance["command"] == "second"
    if finished:
        assert provenance["created_at"] == partial["provenance"]["created_at"]


def test_a_run_can_be_killed_and_resumed_twice(kill: Callable[..., None], tmp_path: Path) -> None:
    evaluate(config(tmp_path / "whole"))
    kill(config(tmp_path / "killed"), 1)
    kill(config(tmp_path / "killed", resume=True), 1)  # one more task, so two are done
    partial = json.loads((tmp_path / "killed" / "partial.json").read_text())
    assert [task["task"] for task in partial["tasks"]] == list(NAMES[:2])

    evaluate(config(tmp_path / "killed", resume=True))

    assert comparable(tmp_path / "killed") == comparable(tmp_path / "whole")
    assert files(tmp_path / "killed") == files(tmp_path / "whole")


def test_a_run_killed_between_its_results_and_partial_json_is_finished(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    evaluate(config(tmp_path / "whole"))
    write = Results.write

    def write_and_die(whole: Results, out: Path) -> Path:
        write(whole, out)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Results, "write", write_and_die)
        with pytest.raises(KeyboardInterrupt):
            evaluate(config(tmp_path / "killed"))
    with pytest.raises(FileExistsError, match="holds a finished run"):
        evaluate(config(tmp_path / "killed", resume=True))

    assert comparable(tmp_path / "killed") == comparable(tmp_path / "whole")
    assert files(tmp_path / "killed") == files(tmp_path / "whole")  # no partial.json


def test_a_plain_rerun_never_touches_a_run_that_started_while_its_model_loaded(
    monkeypatch: pytest.MonkeyPatch, scorer: ScoringModel, tmp_path: Path
) -> None:
    before = {}

    def load(*args: Any, **kwargs: Any) -> ScoringModel:
        if not before:
            before["files"] = {}
            evaluate(config(tmp_path))  # the other process, start to end
            before["files"] = files(tmp_path)
        return scorer

    monkeypatch.setattr(ScoringModel, "from_pretrained", load)
    with pytest.raises(FileExistsError, match="in use by another run"):
        evaluate(config(tmp_path))
    assert files(tmp_path) == before["files"]


def test_results_json_is_never_half_a_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def die(file: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(results, "_to_disk", die)
    with pytest.raises(KeyboardInterrupt):
        Results(toy.PROVENANCE, []).write(tmp_path)

    assert not (tmp_path / "results.json").exists()


@pytest.mark.parametrize("resume", [True, False])
def test_a_run_that_finished_nothing_starts_over_whatever_changed(
    kill: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, resume: bool
) -> None:
    monkeypatch.setenv("FLOCK_COMMIT", "abc123-dirty")
    kill(config(tmp_path / "killed"), 0)
    if not resume:
        with pytest.raises(FileExistsError, match="holds an unfinished run"):
            evaluate(config(tmp_path / "killed"))
        # Killed while scoring, before it wrote predictions: a plain rerun is a new run.
        for path in (tmp_path / "killed" / "predictions").iterdir():
            path.unlink()
        (tmp_path / "killed" / "predictions").rmdir()
    monkeypatch.setenv("FLOCK_COMMIT", "def456")

    evaluate(config(tmp_path / "killed", resume=resume))
    evaluate(config(tmp_path / "whole"))

    assert comparable(tmp_path / "killed") == comparable(tmp_path / "whole")
    assert files(tmp_path / "killed") == files(tmp_path / "whole")


def test_resume_starts_a_run_in_a_new_or_empty_folder(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    evaluate(config(tmp_path / "whole"))
    for name in ("new", "empty"):
        evaluate(config(tmp_path / name, resume=True))
        assert comparable(tmp_path / name) == comparable(tmp_path / "whole")


def test_a_non_finite_metric_stays_null_when_resumed(
    kill: Callable[..., None], tmp_path: Path
) -> None:
    kill(config(tmp_path), 1)
    path = tmp_path / "partial.json"
    data = json.loads(path.read_text())
    data["tasks"][0]["metrics"]["bpb"] = None
    path.write_text(json.dumps(data))

    evaluate(config(tmp_path, resume=True))

    data = json.loads((tmp_path / "results.json").read_text())
    assert data["tasks"][0]["metrics"]["bpb"] is None


def test_a_run_killed_while_first_writing_partial_json_starts_again(tmp_path: Path) -> None:
    evaluate(config(tmp_path / "whole"))
    (tmp_path / "killed").mkdir()
    (tmp_path / "killed" / "partial.json.tmp").write_text('{"prov')

    evaluate(config(tmp_path / "killed", resume=True))

    assert comparable(tmp_path / "killed") == comparable(tmp_path / "whole")
    assert files(tmp_path / "killed") == files(tmp_path / "whole")


def test_a_task_left_out_when_resuming_leaves_no_files_and_merges_from_its_own_run(
    kill: Callable[..., None], tmp_path: Path
) -> None:
    evaluate(config(tmp_path / "whole", suites=()))
    kill(config(tmp_path / "rest", suites=()), 1)  # dies writing the second task
    rest = (NAMES[0], *NAMES[2:])
    evaluate(config(tmp_path / "rest", tasks=rest, suites=(), resume=True))
    assert not (tmp_path / "rest" / "predictions" / f"{NAMES[1]}.jsonl").exists()

    evaluate(config(tmp_path / "long", tasks=NAMES[1:2], suites=()))
    # A stray file beside a folder's own never replaces the rows of the run that scored it.
    (tmp_path / "rest" / "predictions" / f"{NAMES[1]}.jsonl").write_text("stray")
    merge_shards([tmp_path / "long", tmp_path / "rest"], tmp_path / "merged", NAMES)

    assert comparable(tmp_path / "merged") == comparable(tmp_path / "whole")
    assert files(tmp_path / "merged") == files(tmp_path / "whole")


def test_shards_are_resumed_alone_and_merge(kill: Callable[..., None], tmp_path: Path) -> None:
    evaluate(config(tmp_path / "whole"))
    evaluate(config(tmp_path / "1", shard=(1, 2)))
    kill(config(tmp_path / "2", shard=(2, 2)), 1)
    with pytest.raises(FileNotFoundError):
        merge_shards([tmp_path / "1", tmp_path / "2"], tmp_path / "early", NAMES, ("toys",))

    evaluate(config(tmp_path / "2", shard=(2, 2), resume=True))
    merge_shards([tmp_path / "1", tmp_path / "2"], tmp_path / "merged", NAMES, ("toys",))

    assert comparable(tmp_path / "merged") == comparable(tmp_path / "whole")


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"tasks": NAMES[1:]}, "but this run starts with"),
        ({"limit": 1}, "scored with limit None, now 1"),
        ({"tokens": False}, r"toy\.tokens\.parquet is there"),
    ],
)
def test_resume_refuses_another_run(
    kill: Callable[..., None], tmp_path: Path, kwargs: dict[str, Any], match: str
) -> None:
    kill(config(tmp_path), 2)
    before = files(tmp_path)

    with pytest.raises(ValueError, match=match):
        evaluate(config(tmp_path, resume=True, **kwargs))
    assert files(tmp_path) == before  # a refusal changes nothing


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model", "other@0"),
        ("model_digest", "d" * 64),
        ("dtype", "bfloat16"),
        ("batch_tokens", 7),
        ("add_bos", True),
        ("sdpa_backend", "MATH"),
        ("flock_commit", "def456"),
        ("device", "NVIDIA H200"),
        ("torch", "0.0"),
    ],
)
def test_resume_refuses_another_instrument(
    kill: Callable[..., None], tmp_path: Path, field: str, value: Any
) -> None:
    kill(config(tmp_path), 2)
    path = tmp_path / "partial.json"
    data = json.loads(path.read_text())
    data["provenance"][field] = value
    path.write_text(json.dumps(data))
    before = files(tmp_path)

    with pytest.raises(ValueError, match=f"it ran with {field} "):
        evaluate(config(tmp_path, resume=True))
    assert files(tmp_path) == before


@pytest.mark.parametrize("commit", ["unknown", "abc123-dirty"])
def test_resume_refuses_a_commit_that_doesnt_name_the_code(
    kill: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, commit: str
) -> None:
    monkeypatch.setenv("FLOCK_COMMIT", commit)
    kill(config(tmp_path), 1)

    with pytest.raises(ValueError, match="doesn't name the code"):
        evaluate(config(tmp_path, resume=True))


def test_resume_refuses_a_finished_task_whose_rows_changed(
    kill: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kill(config(tmp_path), 1)
    monkeypatch.setattr(Dataset, "load", lambda *args: toy.load(*args)[:-1])

    with pytest.raises(ValueError, match="toy has task hash"):
        evaluate(config(tmp_path, resume=True))


def test_resume_refuses_a_finished_task_without_its_predictions(
    kill: Callable[..., None], tmp_path: Path
) -> None:
    kill(config(tmp_path), 1)
    (tmp_path / "predictions" / "toy.jsonl").unlink()

    with pytest.raises(ValueError, match=r"predictions/toy\.jsonl is missing"):
        evaluate(config(tmp_path, resume=True))


def test_only_resume_reuses_a_folder_and_never_a_finished_run(
    kill: Callable[..., None], tmp_path: Path
) -> None:
    kill(config(tmp_path / "killed"), 1)
    with pytest.raises(FileExistsError, match="holds an unfinished run"):
        evaluate(config(tmp_path / "killed"))

    evaluate(config(tmp_path / "whole"))
    with pytest.raises(FileExistsError, match="holds a finished run"):
        evaluate(config(tmp_path / "whole", resume=True))

    with pytest.raises(ValueError, match="resume needs out"):
        EvalConfig(model="tiny@0", tasks=("toy",), resume=True)


def test_the_command_line_resumes_a_run(kill: Callable[..., None], tmp_path: Path) -> None:
    kill(config(tmp_path), 2)
    args = ["run", "--model", "tiny@0", "--suite", "toys", "--out", str(tmp_path), "--resume"]
    for name in NAMES:
        args += ["--task", name]

    ran = CliRunner().invoke(cli.main, args)

    assert ran.exit_code == 0, ran.output
    data = json.loads((tmp_path / "results.json").read_text())
    assert [task["task"] for task in data["tasks"]] == list(NAMES)
    assert not (tmp_path / "partial.json").exists()
