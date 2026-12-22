from __future__ import annotations

import dataclasses
import json
import os
import shutil
import stat
from typing import TYPE_CHECKING

import pytest
from click.testing import CliRunner

from flock.eval import cli, run
from flock.eval.model import ScoringModel
from flock.eval.run import EvalConfig, evaluate, merge_shards, shard_tasks
from flock.eval.tasks import Suite

from .toy import TASK, TEXT_TASK

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any


# Nine tasks of three kinds of scoring, so eight shards hold one task each but one, which holds
# two. `toy:rc` and `toy:bpb` take members from tasks the seconds below put on different shards.
TASKS = (
    TASK,
    dataclasses.replace(TASK, name="other", primary_metric="acc_raw"),
    *(dataclasses.replace(TASK, name=f"toy_{n}") for n in range(5)),
    TEXT_TASK,
    dataclasses.replace(TEXT_TASK, name="toy_text_2", window=16),
)
RC = Suite("toy:rc", TASKS[:5])
BPB = Suite("toy:bpb", (TASKS[0], TASKS[1], *TASKS[5:7]), metric="bpb")
TEXT = Suite("toy:text", (TASKS[7], TASKS[8]))
GROUP = Suite("toys", (RC, BPB, TEXT), scored=False)
SECONDS = {"toy": 9.0, "other": 8.0, "toy_0": 1.0, "toy_text": 3.0, "toy_text_2": 0.5}


@pytest.fixture(autouse=True)
def offline_suite(monkeypatch: pytest.MonkeyPatch, scorer: ScoringModel) -> None:
    for task in TASKS:
        monkeypatch.setitem(run.TASKS, task.name, task)
    for suite in (*GROUP.suites, GROUP):
        monkeypatch.setitem(run.SUITES, suite.name, suite)
    monkeypatch.setattr(ScoringModel, "from_pretrained", lambda *args, **kwargs: scorer)
    monkeypatch.setenv("FLOCK_COMMIT", "abc123")


def comparable(folder: Path) -> dict[str, Any]:
    """A run's results without what differs between two runs of one instrument: when and how it was started, and its clock."""
    data = json.loads((folder / "results.json").read_text())
    del data["provenance"]["created_at"], data["provenance"]["command"]
    for task in data["tasks"]:
        del task["seconds"], task["stages"], task["docs_per_second"]
    return data


@pytest.mark.parametrize("count", [1, 2, 8, 12])
def test_merged_shards_are_the_run_on_one_device_value_for_value(
    tmp_path: Path, count: int
) -> None:
    evaluate(EvalConfig(model="tiny@0", suites=("toys",), out=tmp_path / "serial"))

    folders = [tmp_path / f"shard-{i}" for i in range(1, count + 1)]
    for index, folder in enumerate(folders, start=1):
        shard = (index, count)
        evaluate(
            EvalConfig(model="tiny@0", suites=("toys",), out=folder, shard=shard, seconds=SECONDS)
        )
    merged = merge_shards(folders, tmp_path / "merged", suites=("toys",))

    sizes = sorted(len(json.loads((f / "results.json").read_text())["tasks"]) for f in folders)
    assert sum(sizes) == len(TASKS)
    if count == 8:
        assert sizes == [1, 1, 1, 1, 1, 1, 1, 2]
    if count == 12:
        assert sizes[0] == 0  # a shard with no task still writes its provenance
    assert [suite.suite for suite in merged.suites] == ["toy:rc", "toy:bpb", "toy:text", "toys"]
    assert comparable(tmp_path / "merged") == comparable(tmp_path / "serial")
    # Every predictions file and per-token file, byte for byte.
    serial = sorted(p.name for p in (tmp_path / "serial" / "predictions").iterdir())
    assert sorted(p.name for p in (tmp_path / "merged" / "predictions").iterdir()) == serial
    for name in serial:
        merged_bytes = (tmp_path / "merged" / "predictions" / name).read_bytes()
        assert merged_bytes == (tmp_path / "serial" / "predictions" / name).read_bytes(), name


def test_plain_runs_of_a_suites_tasks_merge_into_the_suite(tmp_path: Path) -> None:
    evaluate(EvalConfig(model="tiny@0", suites=("toys",), out=tmp_path / "whole"))
    names = [task.name for task in TASKS]
    evaluate(EvalConfig(model="tiny@0", tasks=(names[3],), out=tmp_path / "long"))
    rest = tuple(name for name in names if name != names[3])
    evaluate(EvalConfig(model="tiny@0", tasks=rest, out=tmp_path / "rest"))

    merge_shards([tmp_path / "rest", tmp_path / "long"], tmp_path / "merged", suites=("toys",))

    assert comparable(tmp_path / "merged") == comparable(tmp_path / "whole")


def test_a_private_tasks_rows_are_never_open_to_others_while_merging(
    two_shards: list[Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for folder in two_shards:
        for path in (folder / "predictions").iterdir():
            path.chmod(0o600)
    modes = []
    copy = shutil.copyfileobj

    def record(source: Any, target: Any) -> None:
        modes.append(stat.S_IMODE(os.fstat(target.fileno()).st_mode))
        copy(source, target)

    monkeypatch.setattr(shutil, "copyfileobj", record)
    merge_shards(two_shards, tmp_path / "merged", suites=("toys",))

    assert modes and set(modes) == {0o600}


def test_suite_members_land_on_different_shards() -> None:
    first, second = shard_tasks(TASKS, 2, SECONDS)

    assert "toy" in [task.name for task in first]
    assert "other" in [task.name for task in second]


def test_a_shard_scores_its_tasks_and_no_suite(tmp_path: Path) -> None:
    config = EvalConfig(
        model="tiny@0", suites=("toys",), out=tmp_path, shard=(2, 2), seconds=SECONDS
    )
    results = evaluate(config)

    assert [task.task for task in results.tasks] == [
        t.name for t in shard_tasks(TASKS, 2, SECONDS)[1]
    ]
    assert results.suites == []


def test_shards_follow_the_longest_task_first_and_keep_the_run_order() -> None:
    tasks = [dataclasses.replace(TASK, name=name) for name in "abcde"]
    seconds = {"a": 1.0, "b": 7.0, "c": 4.0, "d": 3.0, "e": 2.0}

    shards = shard_tasks(tasks, 2, seconds)

    # b (7) to the first shard, c (4) to the second, d (3) to the second (7 against 4), then e
    # (2) to the first (7 against 7, the lower shard), and a (1) to the second (9 against 7).
    assert [[task.name for task in shard] for shard in shards] == [["b", "e"], ["a", "c", "d"]]


def test_a_task_without_seconds_weighs_the_mean_of_those_with_them() -> None:
    tasks = [dataclasses.replace(TASK, name=name) for name in "abc"]

    # c weighs (6 + 2) / 2 = 4, so it joins b (2), not a (6).
    shards = shard_tasks(tasks, 2, {"a": 6.0, "b": 2.0})

    assert [[task.name for task in shard] for shard in shards] == [["a"], ["b", "c"]]
    # With no seconds at all every task weighs 1, so shards split by count.
    assert [len(shard) for shard in shard_tasks(tasks, 2, {})] == [2, 1]


def test_shard_tasks_refuses_no_shard() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        shard_tasks(TASKS, 0, {})


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"shard": (0, 2)}, "1 <= i <= n"),
        ({"shard": (3, 2)}, "1 <= i <= n"),
        ({"seconds": {"toy": 1.0}}, "give shard too"),
        ({"shard": (1, 2), "seconds": {"toy": True}}, "numbers of at least 0"),
        ({"shard": (1, 2), "seconds": {"toy": -1.0}}, "numbers of at least 0"),
        ({"shard": (1, 2), "seconds": {"toy": float("nan")}}, "numbers of at least 0"),
        ({"shard": (1, 2), "wandb_project": "evals"}, "isn't logged"),
    ],
)
def test_a_config_refuses_a_shard_it_cant_run(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        EvalConfig(model="tiny@0", suites=("toys",), **kwargs)


@pytest.fixture
def two_shards(tmp_path: Path) -> list[Path]:
    folders = [tmp_path / "shard-1", tmp_path / "shard-2"]
    for index, folder in enumerate(folders, start=1):
        evaluate(EvalConfig(model="tiny@0", suites=("toys",), out=folder, shard=(index, 2)))
    return folders


def test_merge_refuses_shards_of_different_instruments(
    two_shards: list[Path], tmp_path: Path
) -> None:
    path = two_shards[1] / "results.json"
    data = json.loads(path.read_text())
    data["provenance"]["flock_commit"] = "def456"
    path.write_text(json.dumps(data))

    with pytest.raises(ValueError, match=r"differ in provenance \['flock_commit'\]"):
        merge_shards(two_shards, tmp_path / "merged", suites=("toys",))
    assert not (tmp_path / "merged").exists()


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [("limit", 1, "different limits"), ("schema_version", 11, "schema 11")],
)
def test_merge_refuses_shards_no_single_run_writes(
    two_shards: list[Path], tmp_path: Path, field: str, value: int, match: str
) -> None:
    path = two_shards[1] / "results.json"
    data = json.loads(path.read_text())
    if field == "limit":
        data["tasks"][0]["limit"] = value
    else:
        data["schema_version"] = value
    path.write_text(json.dumps(data))

    with pytest.raises(ValueError, match=match):
        merge_shards(two_shards, tmp_path / "merged", suites=("toys",))
    assert not (tmp_path / "merged").exists()


def test_merge_refuses_a_task_in_two_shards(two_shards: list[Path], tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="in two shards"):
        merge_shards([*two_shards, two_shards[0]], tmp_path / "merged", suites=("toys",))


def test_merge_refuses_shards_that_miss_a_task_or_hold_another(
    two_shards: list[Path], tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="miss the run's tasks"):
        merge_shards(two_shards[:1], tmp_path / "merged", suites=("toys",))
    # The same shards are not a run of one suite under it.
    with pytest.raises(ValueError, match="hold others"):
        merge_shards(two_shards, tmp_path / "merged", suites=("toy:rc",))


def test_merge_refuses_an_out_that_holds_a_run(two_shards: list[Path]) -> None:
    with pytest.raises(FileExistsError):
        merge_shards(two_shards, two_shards[0], suites=("toys",))


def test_the_command_line_runs_shards_and_merges_them(tmp_path: Path) -> None:
    balance = tmp_path / "seconds.json"
    balance.write_text(json.dumps(SECONDS))
    for index in (1, 2):
        out = str(tmp_path / f"shard-{index}")
        args = ["run", "--model", "tiny@0", "--suite", "toys", "--out", out]
        args += ["--shard", f"{index}/2", "--balance", str(balance)]
        ran = CliRunner().invoke(cli.main, args)
        assert ran.exit_code == 0, ran.output

    shards = [str(tmp_path / "shard-1"), str(tmp_path / "shard-2")]
    merged = CliRunner().invoke(
        cli.main, ["merge", *shards, "--suite", "toys", "--out", str(tmp_path / "merged")]
    )
    assert merged.exit_code == 0, merged.output
    assert "toys" in merged.output
    data = json.loads((tmp_path / "merged" / "results.json").read_text())
    first = json.loads((tmp_path / "shard-1" / "results.json").read_text())
    assert data["provenance"]["command"] == first["provenance"]["command"]
    assert len(data["tasks"]) == len(TASKS)


@pytest.mark.parametrize("shard", ["2", "2/", "a/8", "-1/8"])
def test_the_command_line_refuses_a_shard_not_written_i_of_n(shard: str, tmp_path: Path) -> None:
    args = ["run", "--model", "tiny@0", "--suite", "toys", "--out", str(tmp_path), "--shard", shard]
    ran = CliRunner().invoke(cli.main, args)

    assert ran.exit_code == 2
    assert "expected I/N" in ran.output
