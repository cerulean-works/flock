import json
from typing import Any

import httpx
import pytest

from flock.cli import api
from flock.eval.watch import INSTRUMENT, Missing, missing

HOST = "https://flock.test"
DIGEST = "d" * 64


class FakeFlock:
    """A Flock API with one leaderboard, a bank and projects of tagged training runs."""

    def __init__(self) -> None:
        self.boards = ["report"]
        self.projects: dict[str, str] = {"bank": "private", "pretrain": "private"}
        # A project's training runs, as `{run id: tags}`.
        self.runs: dict[str, dict[str, list[str]]] = {"pretrain": {"run-1": ["board:report"]}}
        # A training run's saved versions, by run id.
        self.made: dict[str, list[dict[str, Any]]] = {"run-1": [version(1, 100), version(2, 200)]}
        # Every eval run's config, by `project/run id`; the bank's are listed newest first.
        self.configs: dict[str, dict[str, Any]] = {
            "bank/new": {"suite_hashes": {"decide": "hash-2"}},
            "bank/old": {"suite_hashes": {"decide": "hash-1", "report:en": "hash-en"}},
        }
        # A training run's state when it is not finished.
        self.states: dict[str, str] = {}
        self.queries: list[dict[str, Any]] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1/")
        if path == "orgs/acme/leaderboard":
            return httpx.Response(200, json={"boards": [{"name": b} for b in self.boards]})
        if path == "projects":
            listed = [{"name": n, "visibility": v} for n, v in self.projects.items()]
            return httpx.Response(200, json={"projects": listed})
        _, _, project, _, *rest = path.split("/")
        if rest == ["query"]:
            query = json.loads(request.content)
            self.queries.append(query)
            if query["columns"] == []:
                ids = [key.partition("/")[2] for key in self.configs if key.startswith("bank/")]
                return httpx.Response(200, json={"ids": ids, "data": {}})
            asked = query["filter"]["$and"][0]["tags"]["$in"]
            runs = {
                run: tags
                for run, tags in self.runs.get(project, {}).items()
                if set(tags) & set(asked)
            }
            states = [self.states.get(run, "finished") for run in runs]
            found = {"ids": list(runs), "data": {"tags": list(runs.values()), "state": states}}
            return httpx.Response(200, json=found)
        if rest[1:] == ["models"]:
            return httpx.Response(200, json={"made": self.made.get(rest[0], []), "scored": []})
        if f"{project}/{rest[0]}" not in self.configs:
            return httpx.Response(404, json={"error": "no such run"})
        return httpx.Response(200, json={"config": self.configs[f"{project}/{rest[0]}"]})


def version(number: int, step: int | None, evals: tuple[str, ...] = ()) -> dict[str, Any]:
    """A saved version as Flock lists it under its run."""
    return {
        "model": "pretrain:sweeps/lr-3e-4",
        "number": number,
        "digest": f"{number}" + DIGEST[1:],
        "step": step,
        "evals": list(evals),
    }


def scored(number: int, **changed: Any) -> dict[str, Any]:
    """The config of an eval run of version `number` on `decide` at the bank's settings and hash."""
    config = {**INSTRUMENT, "model_digest": f"{number}" + DIGEST[1:], "leaderboards": ["report"]}
    return {**config, "suite_hashes": {"decide": "hash-2", "decide:part": "hash-part"}, **changed}


@pytest.fixture
def flock(monkeypatch: pytest.MonkeyPatch) -> FakeFlock:
    fake = FakeFlock()
    monkeypatch.setattr(api, "TRANSPORT", httpx.MockTransport(fake.answer))
    return fake


def watch() -> tuple[list[Missing], list[tuple[str, str]]]:
    client = api.Api(HOST, "flock-test")
    with client.client:
        return missing(client, "acme", "bank")


def test_a_tagged_run_gets_its_last_checkpoint_scored_once(flock: FakeFlock) -> None:
    found, skipped = watch()
    assert skipped == []
    [checkpoint] = found
    assert checkpoint.model == "flock:pretrain:sweeps/lr-3e-4@2"
    assert (checkpoint.step, checkpoint.run) == (200, "acme/pretrain/run-1")
    assert (checkpoint.project, checkpoint.suite) == ("pretrain", "auto")
    assert checkpoint.leaderboards == ("report",)
    # The tags asked for are the org's boards, and eval runs are never read as training runs.
    tagged = flock.queries[-1]["filter"]["$and"]
    assert tagged == [{"tags": {"$in": ["board:report"]}}, {"job_type": {"$ne": "eval"}}]

    # Once its eval run is linked, a second cycle finds nothing.
    flock.made["run-1"][1]["evals"] = ["acme/pretrain/eval-1"]
    flock.configs["pretrain/eval-1"] = scored(2)
    assert watch() == ([], [])


def test_a_run_without_a_board_tag_is_never_scored(flock: FakeFlock) -> None:
    flock.runs["pretrain"] = {"run-1": ["baseline"], "run-2": ["board:unknown", "eval:all"]}
    flock.made["run-2"] = [version(3, 10)]
    assert watch() == ([], [])


@pytest.mark.parametrize(
    ("tags", "steps"),
    [
        (["eval:all"], [100, 200]),
        (["eval:step-100"], [100]),
        (["eval:step-100", "eval:step-200"], [100, 200]),
        ([], [200]),
    ],
)
def test_tags_ask_for_more_checkpoints(flock: FakeFlock, tags: list[str], steps: list[int]) -> None:
    flock.runs["pretrain"]["run-1"] += tags
    # A version saved outside training has no step and is never a checkpoint.
    flock.made["run-1"].append(version(9, None))
    found, skipped = watch()
    assert ([checkpoint.step for checkpoint in found], skipped) == (steps, [])


def test_a_suite_tag_names_the_suite_and_its_own_key(flock: FakeFlock) -> None:
    [by_size] = watch()[0]
    flock.runs["pretrain"]["run-1"].append("suite:report:zh")
    [named] = watch()[0]
    assert named.suite == "report:zh"
    assert named.key != by_size.key and ":" not in named.key

    # A `decide` row answers `auto`, never a suite the run named.
    flock.made["run-1"][1]["evals"] = ["acme/pretrain/eval-1"]
    flock.configs["pretrain/eval-1"] = scored(2)
    assert [checkpoint.suite for checkpoint in watch()[0]] == ["report:zh"]

    flock.runs["pretrain"]["run-1"].append("suite:decide")
    assert watch() == ([], [("acme/pretrain/run-1", "more than one suite tag")])


@pytest.mark.parametrize(
    "changed",
    [
        {"dtype": "float32"},
        {"batch_tokens": 32768},
        {"sdpa_backend": None},
        {"model_digest": "another"},
        # An older hash of the suite, and of a part the bank also holds.
        {"suite_hashes": {"decide": "hash-1"}},
        {"suite_hashes": {"decide": "hash-2", "report:en": "stale"}},
        # A row that holds neither suite `auto` chooses between.
        {"suite_hashes": {"report:en": "hash-en"}},
    ],
)
def test_only_a_row_at_the_banks_settings_and_hashes_counts(
    flock: FakeFlock, changed: dict[str, Any]
) -> None:
    flock.made["run-1"][1]["evals"] = ["acme/pretrain/eval-1"]
    flock.configs["pretrain/eval-1"] = scored(2, **changed)
    assert [checkpoint.step for checkpoint in watch()[0]] == [200]


def test_the_key_changes_only_with_the_files_the_suite_or_the_banks_hashes(
    flock: FakeFlock,
) -> None:
    flock.runs["pretrain"]["run-1"].append("eval:all")
    first, second = watch()[0]
    assert first.key != second.key
    assert watch()[0][0].key == first.key

    flock.configs["bank/new"]["suite_hashes"]["decide"] = "hash-3"
    assert watch()[0][0].key != first.key


def test_a_tagged_run_left_out_says_why(flock: FakeFlock) -> None:
    flock.projects["open"] = "public"
    flock.runs["open"] = {"run-2": ["board:report"]}
    flock.runs["pretrain"]["run-3"] = ["board:report"]
    flock.runs["pretrain"]["run-1"].append("eval:step-7")
    flock.runs["pretrain"]["run-4"] = ["board:report", "suite:../decide"]
    flock.runs["pretrain"]["run-5"] = ["board:report", "suite:report"]
    assert watch() == (
        [],
        [
            ("acme/pretrain/run-1", "no checkpoint it asks for is saved to Flock"),
            ("acme/pretrain/run-3", "no checkpoint it asks for is saved to Flock"),
            ("acme/pretrain/run-4", "its suite tag is not a suite's name"),
            ("acme/pretrain/run-5", "report needs generation: tag suite:report_no_generation"),
            ("acme/open/run-2", "its project is public, not private"),
        ],
    )


def test_a_linked_eval_run_that_cannot_be_read_counts_for_nothing(flock: FakeFlock) -> None:
    flock.made["run-1"][1]["evals"] = ["acme/pretrain/deleted"]
    found, skipped = watch()
    assert [checkpoint.step for checkpoint in found] == [200] and skipped == []


def test_a_refused_query_raises_with_flocks_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    refuse = httpx.MockTransport(lambda _: httpx.Response(403, json={"error": "not a member"}))
    monkeypatch.setattr(api, "TRANSPORT", refuse)
    with pytest.raises(ValueError, match="refused orgs/acme/leaderboard \\(not a member\\)"):
        watch()


def test_a_run_still_training_waits_for_its_end_unless_it_names_steps(flock: FakeFlock) -> None:
    flock.states["run-1"] = "running"
    assert watch() == (
        [],
        [("acme/pretrain/run-1", "still training: its last checkpoint is scored when it ends")],
    )
    flock.runs["pretrain"]["run-1"].append("eval:step-100")
    found, skipped = watch()
    assert [checkpoint.step for checkpoint in found] == [100] and skipped == []


@pytest.mark.parametrize(
    ("eval_run", "changed"),
    [
        ("acme/scratch/eval-1", {}),
        ("acme/pretrain/eval-1", {"leaderboards": []}),
        ("acme/pretrain/eval-1", {"command": "flock eval run --suite decide --limit 50"}),
        ("acme/pretrain/eval-1", {"add_bos": True}),
    ],
)
def test_only_a_full_row_beside_the_run_on_its_boards_counts(
    flock: FakeFlock, eval_run: str, changed: dict[str, Any]
) -> None:
    flock.made["run-1"][1]["evals"] = [eval_run]
    flock.configs[eval_run.partition("/")[2]] = scored(2, **changed)
    assert [checkpoint.step for checkpoint in watch()[0]] == [200]
