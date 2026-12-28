"""A tracker run's outcomes files: what comparing two runs needs of their predictions, without the text."""

import json
import math
from dataclasses import dataclass

from flock.eval.results import TaskResult, WrittenResults, predictions_name

# On a tracker run, beside `results.json`. The tasks on private datasets have one of their own under
# `private/`, as their predictions do: a doc's id can say what a private dataset holds.
OUTCOMES = "outcomes.json"
PRIVATE_OUTCOMES = f"private/{OUTCOMES}"


@dataclass(frozen=True, slots=True)
class TaskOutcomes:
    """
    One accuracy task's docs in a run, as an outcomes file has them: `ids`, `correct` and `margins` hold one entry per doc, in the order of the prediction rows.

    Args:
        task (`str`):
            The task's registry name.
        task_hash (`str`):
            The hash it was scored under.
        metric (`str`):
            Its primary metric, which `correct` and `margins` follow.
        predictions_bytes (`int`):
            The size of the predictions file this was read from, so a file uploaded over it is noticed.
        text_hash (`str`):
            sha256 of every doc's text, gold and examples shown. Two runs' docs are the same questions when it is equal.
        ids (`list[str]`):
            Each doc's id.
        correct (`list[bool]`):
            Whether the run got the doc right.
        margins (`list[float | None]`):
            Each doc's [`~eval.items.margin`].
    """

    task: str
    task_hash: str
    metric: str
    predictions_bytes: int
    text_hash: str
    ids: list[str]
    correct: list[bool]
    margins: list[float | None]


def shows_accuracy(result: TaskResult, right: int) -> bool:
    """Whether `right` docs of the task's `num_docs`, which must not be 0, is the accuracy `result` has."""
    # The accuracy is an FP32 mean of 0s and 1s: the sum is exact below 2**24 docs, and the
    # division rounds once, so it lies within about 1e-7 of the rows' share. A missing or
    # non-finite accuracy can't vouch for the rows.
    accuracy = result.metrics.get(result.primary_metric, math.nan)
    return math.isfinite(accuracy) and abs(right / result.num_docs - accuracy) <= 1e-6


def read_outcomes(run: WrittenResults) -> dict[str, TaskOutcomes]:
    """
    Returns the tasks of a tracker run whose outcomes can stand in for their predictions, by name.

    A task is left out, so that its predictions are read instead, when the run has no outcomes file for it, the file is damaged or of another version, or it doesn't fit the task's results and the size of its predictions file. No task is returned for a run without `sizes`, or before schema 11, whose predictions hold no text to have made the file from.
    """
    if run.sizes is None or run.schema_version < 11:
        return {}
    results = {result.task: result for result in run.tasks}
    if len(results) != len(run.tasks):  # an entry can't say which result it is for
        return {}
    sizes = run.sizes()

    found = {}
    for name in (OUTCOMES, PRIVATE_OUTCOMES):
        if name not in sizes:
            continue
        # Never an error: the predictions hold all of this, and say what is wrong with a run.
        try:
            text = run.read_file(name)
            if text is None:  # private, to a reader from outside the organization
                continue
            data = json.loads(text)
            if data["schema_version"] != 1:
                continue
            for entry in data["tasks"]:
                task = TaskOutcomes(**entry)
                result = results.get(task.task)
                if result is None or not _fits(task, result):
                    continue
                # Only from the file its dataset's privacy puts it in: a private task in the public
                # file would reach every reader of a public project.
                if name != (PRIVATE_OUTCOMES if result.dataset.private else OUTCOMES):
                    continue
                # Not `run.predictions_file`, which looks through every task: an uploaded file may
                # hold a great many.
                rows = predictions_name(task.task)
                if result.dataset.private:
                    rows = f"private/{rows}"
                if sizes.get(rows) == task.predictions_bytes:
                    found[task.task] = task
        # The last two are for JSON nested too deep and a number too large for a float.
        except ValueError, KeyError, TypeError, RecursionError, OverflowError:
            continue
    return found


def _fits(task: TaskOutcomes, result: TaskResult) -> bool:
    """Whether `task` holds one well-formed entry per doc of `result`, scored the same way and as often right."""
    return (
        (task.task_hash, task.metric) == (result.task_hash, result.primary_metric)
        and type(task.predictions_bytes) is int
        and type(task.text_hash) is str
        and all(type(docs) is list for docs in (task.ids, task.correct, task.margins))
        and len(task.ids) == len(task.correct) == len(task.margins) == result.num_docs > 0
        and all(type(doc) is str for doc in task.ids)
        and len(set(task.ids)) == len(task.ids)
        and all(type(right) is bool for right in task.correct)
        and all(m is None or (type(m) is float and math.isfinite(m)) for m in task.margins)
        and shows_accuracy(result, sum(task.correct))
    )


def margins_by_cell(
    a: TaskOutcomes, b: TaskOutcomes
) -> dict[str, list[tuple[str, list[float | None]]]] | None:
    """Returns the docs of a task two runs scored by their cell of the runs' diff ([`~eval.items.CELLS`]), each its id and both margins, in doc order, or `None` if the two don't hold the same docs scored the same way."""
    if (a.task_hash, a.metric, a.text_hash) != (b.task_hash, b.metric, b.text_hash):
        return None
    if a.ids != b.ids:
        return None

    cells = {"only_a": [], "only_b": [], "both_wrong": [], "both_right": []}
    docs = zip(a.ids, a.correct, b.correct, a.margins, b.margins, strict=True)
    for doc, right_a, right_b, margin_a, margin_b in docs:
        if right_a == right_b:
            cell = "both_right" if right_a else "both_wrong"
        else:
            cell = "only_a" if right_a else "only_b"
        cells[cell].append((doc, [margin_a, margin_b]))
    return cells
