"""A tracker run's outcomes files: written when it is logged, and compared with the answer its predictions give."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from flock.eval.diff import diff
from flock.eval.items import CELLS, items, margin
from flock.eval.outcomes import margins_by_cell, read_outcomes

from .toy import PROVENANCE, read_as_run, write_outcomes, write_run

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from flock.eval.results import WrittenResults

A: dict[str, tuple[str, list[bool] | None]] = {
    "t": ("h", [True, False, False, True]),
    "u": ("h", [True, True]),
}
B: dict[str, tuple[str, list[bool] | None]] = {
    "t": ("h", [True, True, False, False]),
    "u": ("h", [True, False]),
}


def pair(tmp_path: Path) -> list[str]:
    """Two runs of the same tasks with their outcomes files."""
    folders = [write_run(tmp_path / name, tasks) for name, tasks in (("a", A), ("b", B))]
    for folder in folders:
        write_outcomes(folder)
    return folders


def without_sizes(folder: str) -> WrittenResults:
    """The run as read from its predictions alone."""
    return dataclasses.replace(read_as_run(folder), sizes=None)


def recorded(folder: str) -> tuple[WrittenResults, list[str]]:
    """The run, and the names of the files read of it from here on."""
    run, read = read_as_run(folder), []

    def read_file(name: str) -> str | None:
        read.append(name)
        return run.read_file(name)

    return dataclasses.replace(run, read_file=read_file), read


def test_an_outcomes_file_holds_each_docs_id_outcome_and_margin_and_no_text(tmp_path: Path) -> None:
    folder = Path(pair(tmp_path)[0])

    text = (folder / "outcomes.json").read_text()

    data = json.loads(text)
    assert data["schema_version"] == 1
    task = data["tasks"][0]
    assert (task["task"], task["task_hash"], task["metric"]) == ("t", "h", "acc_raw")
    assert task["ids"] == ["d-0", "d-1", "d-2", "d-3"]
    assert task["correct"] == [True, False, False, True]
    assert task["margins"] == pytest.approx([1, -1, -1, 1])
    assert task["predictions_bytes"] == (folder / "predictions" / "t.jsonl").stat().st_size
    assert "Question" not in text
    assert not (folder / "private").exists()


def test_two_runs_with_outcomes_compare_as_their_predictions_do_without_reading_them(
    tmp_path: Path,
) -> None:
    folders = pair(tmp_path)
    (a, read_a), (b, read_b) = (recorded(folder) for folder in folders)

    found = diff(a, b)

    assert read_a == read_b == ["outcomes.json"]
    expected = diff(*(without_sizes(folder) for folder in folders))
    assert json.dumps(found.to_dict()) == json.dumps(expected.to_dict())


def test_one_run_without_outcomes_reads_both_runs_predictions(tmp_path: Path) -> None:
    folders = pair(tmp_path)
    (Path(folders[1]) / "outcomes.json").unlink()
    (a, read_a), (b, read_b) = (recorded(folder) for folder in folders)

    found = diff(a, b)

    assert read_a == ["outcomes.json", "predictions/t.jsonl", "predictions/u.jsonl"]
    assert read_b == ["predictions/t.jsonl", "predictions/u.jsonl"]
    assert found == diff(*(without_sizes(folder) for folder in folders))


def test_outcomes_of_other_docs_leave_the_answer_to_the_predictions(tmp_path: Path) -> None:
    a, b = pair(tmp_path)
    _edit(lambda task: task["ids"].reverse())(Path(a))
    assert "t" in read_outcomes(read_as_run(a))

    kept = diff(read_as_run(a), read_as_run(b))

    assert kept == diff(without_sizes(a), without_sizes(b))


def test_the_margins_by_cell_are_those_of_the_items_in_each_cell(tmp_path: Path) -> None:
    runs = [read_as_run(folder) for folder in pair(tmp_path)]
    a, b = (read_outcomes(run)["t"] for run in runs)

    cells = margins_by_cell(a, b)

    assert cells is not None
    assert set(cells) == set(CELLS)
    for keep in CELLS:
        listed = items(runs, "t", keep)
        assert cells[keep] == [(i.id, [margin(run, i.gold) for run in i.runs]) for i in listed]
        assert len(listed) == 1


def test_docs_of_another_text_have_no_margins_by_cell(tmp_path: Path) -> None:
    folders = pair(tmp_path)
    rows = Path(folders[1]) / "predictions" / "t.jsonl"
    rows.write_text(rows.read_text().replace("Question: t 0", "Question: t 9"))
    write_outcomes(folders[1])
    runs = [read_as_run(folder) for folder in folders]

    # The predictions are read instead, and refused with the reason.
    assert margins_by_cell(*(read_outcomes(run)["t"] for run in runs)) is None
    with pytest.raises(ValueError, match="d-0"):
        items(runs, "t", "both_right")


def _edit(change: Callable[[dict[str, Any]], object]) -> Callable[[Path], None]:
    """Changes the first task's entry of a run's outcomes file."""

    def edit(folder: Path) -> None:
        data = json.loads((folder / "outcomes.json").read_text())
        change(data["tasks"][0])
        (folder / "outcomes.json").write_text(json.dumps(data))

    return edit


def _replace_predictions(folder: Path) -> None:
    """Uploads the predictions again after the outcomes were written, at another size."""
    rows = folder / "predictions" / "t.jsonl"
    rows.write_text(rows.read_text().replace("-2.0]", "-5.25]"))


def _missing_predictions(folder: Path) -> None:
    """No predictions file, and an entry that says so."""
    (folder / "predictions" / "t.jsonl").unlink()
    _edit(lambda task: task.update(predictions_bytes=None))(folder)


def _move_to_private(folder: Path) -> None:
    """A public task's entry in the private file, which only some readers can read."""
    (folder / "private").mkdir()
    (folder / "outcomes.json").rename(folder / "private" / "outcomes.json")


@pytest.mark.parametrize(
    "damage",
    [
        _edit(lambda task: task.update(task_hash="other")),
        _edit(lambda task: task.update(metric="acc_per_char")),
        _edit(lambda task: task.update(correct=[True] * 4)),
        _edit(lambda task: task.update(correct=[1, 0, 0, 1])),
        _edit(lambda task: task.update(ids=["d-0"] * 4)),
        _edit(lambda task: task.update(ids=[0, 1, 2, 3])),
        _edit(lambda task: task["margins"].pop()),
        _edit(lambda task: task.update(margins=[float("nan")] * 4)),
        _edit(lambda task: task.pop("text_hash")),
        _edit(lambda task: task.update(ids="abcd")),
        _replace_predictions,
        _missing_predictions,
        _move_to_private,
    ],
)
def test_outcomes_that_dont_fit_the_run_are_left_out(
    tmp_path: Path, damage: Callable[[Path], None]
) -> None:
    folder = pair(tmp_path)[0]
    assert "t" in read_outcomes(read_as_run(folder))

    damage(Path(folder))

    assert "t" not in read_outcomes(read_as_run(folder))


def test_a_private_tasks_entry_in_the_public_file_is_never_read(tmp_path: Path) -> None:
    folder = Path(write_run(tmp_path / "a", A))
    results = json.loads((folder / "results.json").read_text())
    results["tasks"][0]["dataset"]["private"] = True
    (folder / "results.json").write_text(json.dumps(results))
    (folder / "private" / "predictions").mkdir(parents=True)
    rows = folder / "predictions" / "t.jsonl"
    rows.rename(folder / "private" / "predictions" / "t.jsonl")
    write_outcomes(str(folder))
    assert set(read_outcomes(read_as_run(str(folder)))) == {"t", "u"}

    # As anyone who can write to the run may upload it: an outsider reads the public file.
    (folder / "private" / "outcomes.json").rename(folder / "outcomes.json")

    assert read_outcomes(read_as_run(str(folder))) == {}


def test_rows_older_than_schema_11_are_read_whatever_file_the_run_has(tmp_path: Path) -> None:
    folder = Path(pair(tmp_path)[0])
    results = json.loads((folder / "results.json").read_text())
    (folder / "results.json").write_text(json.dumps(results | {"schema_version": 10}))

    assert read_outcomes(read_as_run(str(folder))) == {}


def test_a_whole_file_of_another_version_is_not_read(tmp_path: Path) -> None:
    folder = Path(pair(tmp_path)[0])
    outcomes = json.loads((folder / "outcomes.json").read_text())
    assert set(read_outcomes(read_as_run(str(folder)))) == {"t", "u"}

    (folder / "outcomes.json").write_text(json.dumps(outcomes | {"schema_version": 2}))

    assert read_outcomes(read_as_run(str(folder))) == {}


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", '{"a": 1}', pytest.param("[" * 200_000, id="nested")],
)
def test_a_damaged_file_is_no_outcomes(tmp_path: Path, text: str) -> None:
    folder = pair(tmp_path)[0]
    (Path(folder) / "outcomes.json").write_text(text)

    assert read_outcomes(read_as_run(folder)) == {}


def test_a_task_whose_items_are_refused_has_no_entry(tmp_path: Path) -> None:
    folder = write_run(tmp_path / "a", A)
    rows = Path(folder) / "predictions" / "t.jsonl"
    rows.write_text(rows.read_text().replace('"correct": true', '"correct": false'))
    write_outcomes(folder)
    old = write_run(tmp_path / "old", A, PROVENANCE, schema=9)
    write_outcomes(old)

    assert list(read_outcomes(read_as_run(folder))) == ["u"]
    # Rows before schema 11 hold no text, so no task has an entry and the run has no file.
    assert not (Path(old) / "outcomes.json").exists()
