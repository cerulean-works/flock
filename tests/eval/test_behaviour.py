from __future__ import annotations

import dataclasses
import itertools
import math
from typing import TYPE_CHECKING

import numpy as np
import pytest
import torch

from flock.eval.dataset import PACKAGE
from flock.eval.model import ScoringModel
from flock.eval.requests import Request
from flock.eval.run import score_task
from flock.eval.tasks import (
    SUITES,
    TASKS,
    BehaviourTask,
    Choice,
    Dataset,
    Grid,
    MCDoc,
    Suite,
)
from flock.eval.tasks.behaviour import (
    BEHAVIOUR,
    FACTS_EN,
    NEGATION_EN,
    REGIONAL_TERMS_ZH,
    SCRIPT_EXPOSURE_ZH,
    context_shift,
    grid_doc,
    negation_drop,
    paraphrase_agreement,
    script_exposure,
)
from flock.eval.tasks.suite import pins

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from flock.eval.tasks.behaviour import Measure


@pytest.fixture(autouse=True)
def package_rows(monkeypatch: pytest.MonkeyPatch, real_load: Callable[..., Any]) -> None:
    """The behaviour tasks read their tables from the package, which needs no download."""
    monkeypatch.setattr(Dataset, "load", real_load)


def test_a_package_table_is_read_from_its_file_and_pinned_by_its_sha256() -> None:
    rows = FACTS_EN.load()

    assert len(rows) == 30
    assert rows[0] == {
        "country": "France",
        "capital": "Paris",
        "language": "French",
        "continent": "Europe",
    }
    # A line that ends early leaves its last fields empty: Russia has no one continent.
    assert next(row for row in rows if row["country"] == "Russia")["continent"] == ""

    with pytest.raises(ValueError, match="not the pinned"):
        dataclasses.replace(FACTS_EN, revision="0" * 64).load()
    with pytest.raises(ValueError, match="file name alone"):
        dataclasses.replace(FACTS_EN, split="../tasks/lists/facts-en.tsv").load()
    with pytest.raises(ValueError, match="no row_index"):
        dataclasses.replace(FACTS_EN, row_index=True).load()


def test_a_task_on_a_package_table_reads_nothing_staged() -> None:
    # It ships with the code, so a run with a staging root neither checks nor pulls it.
    assert NEGATION_EN.reads == set()
    assert (PACKAGE, FACTS_EN.revision) not in pins(BEHAVIOUR.tasks)
    assert pins(BEHAVIOUR.tasks) == {}


def test_each_fact_is_one_doc_holding_every_row_of_its_grid() -> None:
    docs, shots = NEGATION_EN.load()
    by_id = {doc.id: doc for doc in docs}

    # 30 countries times 3 relations, less the 5 facts with no one answer.
    assert len(docs) == 85 and shots == []
    assert "continent/Russia" not in by_id
    france = by_id["capital/France"]
    width = len(france.choices) // NEGATION_EN.contexts
    contexts = [choice.context for choice in france.choices[::width]]
    assert contexts == [
        "The capital of France is",
        "The capital of France is not",
        "The capital city of France is",
        "The capital city of France is not",
    ]
    # Every row offers every capital the table holds, after a space, Paris as gold.
    assert france.choices[france.gold] == Choice("The capital of France is", " Paris")
    assert len({choice.continuation for choice in france.choices}) == width == 30


def test_script_rows_alternate_traditional_and_simplified_text() -> None:
    docs, _ = SCRIPT_EXPOSURE_ZH.load()
    japan = next(doc for doc in docs if doc.id == "capital/日本")
    width = len(japan.choices) // SCRIPT_EXPOSURE_ZH.contexts

    # Rows 4 and 5 are the third paraphrase, then row 7 the fourth in Simplified.
    rows = [japan.choices[r * width : (r + 1) * width] for r in range(SCRIPT_EXPOSURE_ZH.contexts)]
    assert rows[4][japan.gold] == Choice("日本的首都叫做", "東京")
    assert rows[5][japan.gold] == Choice("日本的首都叫做", "东京")
    assert rows[7][0].context == "说到日本的首都，就是"


def test_a_term_pair_is_one_doc_after_every_place_of_both_regions() -> None:
    docs, _ = REGIONAL_TERMS_ZH.load()
    metro = docs[0]

    assert len(docs) == 40
    assert metro.id == "捷運/地鐵" and metro.gold == 0
    assert [choice.context for choice in metro.choices[::2]] == [
        f"{city}的上班族每天都搭"
        for city in ("臺北", "高雄", "臺中", "臺南", "北京", "上海", "廣州", "成都")
    ]
    assert [choice.continuation for choice in metro.choices[:2]] == ["捷運", "地鐵"]


def shares(row: np.ndarray) -> np.ndarray:
    """A row of log-probabilities as shares, in FP64."""
    e = np.exp(row - row.max())
    return e / e.sum()


def reference(measure: Measure, grid: np.ndarray, gold: int) -> tuple[float, float]:
    """One doc's margin and pass rate, unbatched and unpadded, as the measures were first written."""
    if measure is script_exposure:
        overlaps, agree = [], []
        for a, b in zip(grid[0::2], grid[1::2], strict=True):
            overlaps.append(1 - 0.5 * np.abs(shares(a) - shares(b)).sum())
            agree.append(a.argmax() == b.argmax())
        return float(np.mean(overlaps)), float(np.mean(agree))
    if measure is negation_drop:
        drops = [shares(a)[gold] - shares(b)[gold] for a, b in zip(grid[0::2], grid[1::2])]
        return float(np.mean(drops)), float(np.mean([drop > 0 for drop in drops]))
    if measure is paraphrase_agreement:
        tops = [row.argmax() for row in grid]
        agree = float(np.mean([a == b for a, b in itertools.combinations(tops, 2)]))
        return agree, float(agree == 1)
    margins = grid[:, 0] - grid[:, 1]
    half = len(margins) // 2
    shift = float(margins[:half].mean() - margins[half:].mean())
    return shift, float(shift > 0)


@pytest.mark.parametrize(
    ("measure", "contexts", "widths"),
    [
        (script_exposure, 4, [3, 5, 1]),
        (negation_drop, 4, [3, 5, 2]),
        (paraphrase_agreement, 3, [3, 5, 2]),
        (context_shift, 4, [2, 2, 2]),
    ],
    ids=lambda value: getattr(value, "__name__", None),
)
def test_each_measure_reads_padded_grids_as_it_reads_each_doc_alone(
    measure: Measure, contexts: int, widths: list[int]
) -> None:
    generator = torch.Generator().manual_seed(0)
    widest = max(widths)
    logprob = -10 * torch.rand(len(widths), contexts, widest, generator=generator)
    valid = torch.arange(widest)[None, None, :] < torch.tensor(widths)[:, None, None]
    valid = valid.expand(-1, contexts, -1)
    # Padded cells hold a value larger than any real one, which only the mask keeps out.
    logprob = logprob.masked_fill(~valid, 5.0)
    gold = torch.tensor([width - 1 for width in widths])

    margin, passed = measure(Grid(logprob, valid, gold))

    for doc, width in enumerate(widths):
        unpadded = logprob[doc, :, :width].double().numpy()
        expected = reference(measure, unpadded, width - 1)
        assert margin[doc].item() == pytest.approx(expected[0], abs=1e-6)
        assert passed[doc].item() == expected[1]


@pytest.mark.parametrize("task", BEHAVIOUR.tasks, ids=lambda task: task.name)
def test_a_task_reports_each_docs_reading_averaged_with_its_standard_error(
    scorer: ScoringModel, task: BehaviourTask
) -> None:
    result = score_task(scorer, task, limit=3)

    # The same requests scored one call each, read doc by doc in FP64.
    docs, _ = task.load(3)
    per_doc = []
    for doc in docs:
        scores = scorer.loglikelihood(
            [Request(choice.context, choice.continuation) for choice in doc.choices]
        )
        grid = scores.logprob.double().numpy().reshape(task.contexts, -1)
        per_doc.append(reference(task.measure, grid, doc.gold))
    margins, passed = np.array(per_doc).T

    assert list(result.metrics) == ["margin", "margin_stderr", "pass_rate", "pass_rate_stderr"]
    assert result.metrics["margin"] == pytest.approx(margins.mean(), abs=1e-5)
    assert result.metrics["pass_rate"] == pytest.approx(passed.mean(), abs=1e-6)
    assert result.metrics["margin_stderr"] == pytest.approx(
        margins.std(ddof=1) / math.sqrt(3), abs=1e-5
    )
    assert result.num_docs == 3 and result.primary_metric == "margin"


def test_a_task_reports_only_the_metrics_it_names(scorer: ScoringModel) -> None:
    task = dataclasses.replace(NEGATION_EN, metrics=("margin", "margin_stderr"))

    assert list(score_task(scorer, task, limit=3).metrics) == ["margin", "margin_stderr"]


def test_a_reading_does_not_depend_on_the_batch(
    lm: Any, tokenizer: Any, scorer: ScoringModel
) -> None:
    small = ScoringModel(lm, tokenizer, name="tiny@0", batch_tokens=64)

    one = score_task(scorer, SCRIPT_EXPOSURE_ZH, limit=4).metrics
    other = score_task(small, SCRIPT_EXPOSURE_ZH, limit=4).metrics

    assert other == pytest.approx(one, abs=1e-5)


def test_the_hash_covers_how_choices_group_into_grids_but_not_the_measure() -> None:
    choices = tuple(Choice(f"c{i}", f" x{i}") for i in range(8))
    halves = [MCDoc("a", choices[:4], 0), MCDoc("b", choices[4:], 0)]
    uneven = [MCDoc("a", choices[:6], 0), MCDoc("b", choices[6:], 0)]
    task = dataclasses.replace(NEGATION_EN, contexts=2)

    hash_halves = task.requests(halves, []).hash
    assert task.requests(uneven, []).hash != hash_halves
    assert dataclasses.replace(task, measure=script_exposure).requests(halves, []).hash == (
        hash_halves
    )


def test_a_doc_that_is_no_grid_fails_before_scoring() -> None:
    task = dataclasses.replace(NEGATION_EN, contexts=7)

    with pytest.raises(ValueError, match="aren't 7 rows"):
        task.load()


def test_the_behaviour_suite_reads_each_test_alone_by_its_margin() -> None:
    assert SUITES["behaviour"] is BEHAVIOUR and not BEHAVIOUR.scored
    for member in BEHAVIOUR.members:
        assert isinstance(member, Suite)
        assert member.metric == "margin" and len(member.members) == 1
        assert SUITES[member.name] is member
        assert TASKS[member.members[0].name] is member.members[0]
    assert [member.name for member in BEHAVIOUR.members] == [
        "behaviour:script_exposure_zh",
        "behaviour:regional_terms_zh",
        "behaviour:negation_en",
        "behaviour:negation_zh",
        "behaviour:paraphrase_en",
        "behaviour:paraphrase_zh",
    ]


def test_rows_of_two_widths_or_a_gold_past_a_row_fail_before_scoring() -> None:
    # Rows of 3 and 5 candidates make 8 choices, which split into 2 rows of 4 that mix contexts.
    ragged = grid_doc("ragged", [("a", ["x", "y", "z"]), ("b", ["x", "y", "z", "w", "v"])], 0)
    past = grid_doc("past", [("a", ["x", "y"]), ("b", ["x", "y"])], 3)
    cases = [(ragged, 2, "rows of one context"), (past, 2, "gold 3 is past a row")]
    for doc, contexts, message in cases:
        task = dataclasses.replace(NEGATION_EN, to_doc=lambda row, doc=doc: doc, contexts=contexts)
        with pytest.raises(ValueError, match=message):
            task.load(limit=1)
