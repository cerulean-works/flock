from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest

from flock.eval.tasks import SUITES, TASKS, PerplexityTask, Suite

from .toy import TASK

if TYPE_CHECKING:
    from typing import Any


OTHER = dataclasses.replace(TASK, name="other", primary_metric="acc_raw")
THIRD = dataclasses.replace(TASK, name="third", primary_metric="acc_raw")
GOLD_ONLY = dataclasses.replace(TASK, name="gold", metrics=("bpb",), primary_metric="bpb")

METRICS = {
    "toy": {"acc_per_char": 0.5, "acc_raw": 0.4, "bpb": 1.0},
    "other": {"acc_per_char": 0.3, "acc_raw": 0.9, "bpb": 2.0},
    "third": {"acc_raw": 0.7},
    "gold": {"bpb": 4.0},
}


def test_score_reads_each_tasks_primary_metric_unless_metric_is_set() -> None:
    assert Suite("rc", (TASK, OTHER)).score(METRICS) == pytest.approx((0.5 + 0.9) / 2)
    assert Suite("bpb", (TASK, OTHER), metric="bpb").score(METRICS) == pytest.approx(1.5)


def test_nested_suites_count_as_one_member_under_their_own_metric() -> None:
    inner = Suite("inner", (OTHER, THIRD), metric="acc_raw")
    outer = Suite("outer", (TASK, inner))

    # The inner mean (0.9 + 0.7) / 2 weighs as much as the one task beside it.
    assert outer.score(METRICS) == pytest.approx((0.5 + 0.8) / 2)
    bpb = Suite("bpb", (GOLD_ONLY, Suite("inner", (TASK, OTHER), metric="bpb")))
    assert bpb.score(METRICS) == pytest.approx((4.0 + 1.5) / 2)

    # A suite reading `bpb` may hold a member suite that reads `bpb` too, as `qa_bpb` holds MMLU.
    bpb = Suite("bpb", (GOLD_ONLY, Suite("inner", (TASK, OTHER), metric="bpb")), metric="bpb")
    assert bpb.score(METRICS) == pytest.approx((4.0 + 1.5) / 2)


def test_scale_is_what_a_scored_suites_mean_is_on() -> None:
    inner = Suite("inner", (OTHER, THIRD), metric="acc_raw")
    assert (Suite("rc", (TASK, inner)).scale, inner.scale) == ("accuracy", "accuracy")
    # Read through a member suite when that comes first.
    bpb_inner = Suite("inner", (TASK, OTHER), metric="bpb")
    assert Suite("bpb", (bpb_inner, GOLD_ONLY)).scale == "bpb"

    # An unscored suite may mix scales, so it has none.
    with pytest.raises(ValueError, match="no scale"):
        _ = Suite("all", (inner, Suite("bpb_only", (GOLD_ONLY,))), scored=False).scale


def test_a_suite_may_share_a_name_with_a_task() -> None:
    # The registries keep tasks and suites apart; `evaluate` refuses a run that reaches both
    # under one name, since results look members up by name.
    assert Suite("toy", (TASK,)).tasks == (TASK,)


def test_two_suites_over_one_task_list_share_their_tasks() -> None:
    rc = Suite("rc", (TASK, OTHER))
    bpb = Suite("bpb", (TASK, OTHER), metric="bpb")
    group = Suite("group", (rc, bpb), scored=False)

    assert group.tasks == (TASK, OTHER)
    assert [suite.name for suite in group.suites] == ["rc", "bpb", "group"]


def test_unscored_suite_has_no_score() -> None:
    group = Suite("group", (Suite("rc", (TASK,)),), scored=False)
    with pytest.raises(ValueError, match="no score"):
        group.score(METRICS)


def test_score_needs_every_member_tasks_metric() -> None:
    with pytest.raises(KeyError, match="other"):
        Suite("rc", (TASK, OTHER)).score({"toy": METRICS["toy"]})


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        pytest.param({"members": ()}, "needs members", id="empty"),
        pytest.param({"members": (TASK, TASK)}, "repeat", id="repeat"),
        pytest.param(
            {"members": (TASK, GOLD_ONLY), "metric": "acc_raw"},
            "gold doesn't report acc_raw",
            id="metric",
        ),
        pytest.param({"members": (TASK, GOLD_ONLY)}, "mix accuracy and bpb", id="mixed-tasks"),
        pytest.param(
            {"members": (TASK, Suite("inner", (OTHER,), metric="bpb"))},
            "mix accuracy and bpb",
            id="mixed-suites",
        ),
        pytest.param(
            {"members": (Suite("rc", (TASK,)),), "metric": "bpb"},
            "member rc isn't scored by bpb",
            id="metric-over-suite",
        ),
        pytest.param(
            {"members": (Suite("a", (Suite("x", (TASK,)),)), Suite("b", (Suite("x", (OTHER,)),)))},
            "two different definitions are named x",
            id="suite-name-clash",
        ),
        pytest.param(
            {"members": (Suite("g", (Suite("rc", (TASK,)),), scored=False),)},
            "member g has no score",
            id="holds-unscored",
        ),
        pytest.param(
            {"members": (Suite("rc", (TASK,)),), "scored": False, "metric": "bpb"},
            "unscored",
            id="unscored-with-metric",
        ),
        pytest.param({"members": (TASK,), "scored": False}, "unscored", id="unscored-with-task"),
        pytest.param(
            {"members": (TASK, Suite("inner", (dataclasses.replace(TASK, description="x"),)))},
            "two different definitions are named toy",
            id="task-name-clash",
        ),
    ],
)
def test_suite_rejects_bad_definitions(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        Suite("s", **kwargs)


def test_registry_suites_hold_registered_tasks() -> None:
    qa = (
        "arc_easy",
        "arc_challenge",
        "csqa",
        "hellaswag",
        "winogrande",
        "socialiqa",
        "piqa",
        "sciq",
        "qasper_yesno",
        "sciriff_yesno",
        "lab_bench_dbqa",
        "lab_bench_protocolqa",
        "medmcqa",
        "medqa_en",
        "coqa",
        "drop",
        "jeopardy",
        "naturalqs",
        "squad",
    )
    mmlu = tuple(task.name for task in SUITES["mmlu"].tasks)
    skills = tuple(task.name for task in SUITES["basic_skills"].tasks)
    math = tuple(task.name for task in SUITES["base_easy:math_bpb"].tasks)
    code = tuple(task.name for task in SUITES["base_easy:code_bpb"].tasks)
    members = [*qa, *mmlu, *skills, "lambada", *math, *code]
    assert [task.name for task in SUITES["base_easy"].tasks] == members
    # The two suites read one list of tasks, MMLU and basic skills through a suite of each kind,
    # LAMBADA by `acc_greedy` and by `bpb`.
    rc, bpb = SUITES["base_easy:qa_rc"].members, SUITES["base_easy:qa_bpb"].members
    assert [member.name for member in rc] == [*qa, "mmlu", "basic_skills", "lambada"]
    assert [member.name for member in bpb] == [*qa, "mmlu:bpb", "basic_skills:bpb", "lambada"]
    assert SUITES["base_easy:qa_bpb"].metric == "bpb"
    for suite in SUITES.values():
        assert all(TASKS[task.name] is task for task in suite.tasks)


def test_every_registered_suite_and_task_says_what_it_is_in_one_short_line() -> None:
    # A reader meets the sentence on a run's page and in the eval workflow's log, beside the name.
    unsaid = []
    for kind, registry in (("task", TASKS), ("suite", SUITES)):
        for name, item in registry.items():
            about = item.about
            if not about.strip() or "\n" in about or len(about) > 160:
                unsaid.append(f"{kind} {name}: {len(about)} characters, {about!r}")
    assert not unsaid, "\n".join(unsaid)


def test_no_registered_task_hash_moves_with_its_about() -> None:
    # Without docs, the hash is the definition's alone, so it is read without any dataset.
    for task in TASKS.values():
        reworded = dataclasses.replace(task, about="Reworded.")
        if isinstance(task, PerplexityTask):
            assert isinstance(reworded, PerplexityTask)
            assert reworded.task_hash([]) == task.task_hash([]), task.name
        else:
            assert not isinstance(reworded, PerplexityTask)
            assert reworded._hash([], []) == task._hash([], []), task.name


def test_zh_tw_suites_count_each_benchmark_once() -> None:
    zh_tw, zh_tw_bpb = SUITES["zh_tw"], SUITES["zh_tw:bpb"]
    assert [member.name for member in zh_tw.members] == ["tmmluplus", "tw_mock_exams"]
    assert [member.name for member in zh_tw_bpb.members] == [
        "tmmluplus:bpb",
        "drcd_bpb",
        "tw_mock_exams:bpb",
    ]

    # Every TMMLU+ subject right and every exam wrong: 66 subjects against 10, and still a half.
    metrics = {task.name: {"acc_per_char": 1.0, "bpb": 1.0} for task in SUITES["tmmluplus"].tasks}
    for task in SUITES["tw_mock_exams"].tasks:
        metrics[task.name] = {"acc_per_char": 0.0, "bpb": 1.0}
    metrics["drcd_bpb"] = {"bpb": 4.0}
    assert zh_tw.score(metrics) == pytest.approx(0.5)
    assert zh_tw_bpb.score(metrics) == pytest.approx((1.0 + 4.0 + 1.0) / 3)
