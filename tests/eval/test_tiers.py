import pytest

from flock.eval.tasks import SUITES
from flock.eval.tasks.generative import GenerativeTask


def test_decide_names_each_ruled_item_and_reads_only_bits_per_byte() -> None:
    decide = SUITES["decide"]
    assert not decide.scored
    assert [member.name for member in decide.members] == [
        "base_easy:qa_bpb",
        "decide:fineweb_en",
        "decide:fineweb_zh_hant",
        "tw_text",
        "decide:gsm8k_bpb",
        "zh_tw:bpb",
        "tc_edu:cap:bpb",
        "decide:belebele_zho_hant",
        "base_easy:math_bpb",
        "base_easy:code_bpb",
    ]

    # Every item has signal at proxy scale only as a BPB; FineWeb would otherwise rank by
    # perplexity and Belebele by accuracy.
    for suite in decide.suites[:-1]:
        assert suite.scored and suite.scale in ("bpb", "bits_per_byte"), suite.name
    assert not any(task.name.startswith(("ceval", "cmmlu")) for task in decide.tasks)


def test_a_report_domain_counts_each_benchmark_once_and_a_language_each_domain_once() -> None:
    report_zh = SUITES["report:zh"]
    assert [member.name for member in report_zh.members] == [
        "report:zh:reading",
        "report:zh:knowledge",
        "report:zh:mathematics",
    ]
    tasks = {task.name: task for task in report_zh.tasks}

    # Belebele alone right: one of reading's three benchmarks, so a third of reading, a ninth
    # of the language, however many subjects tc-edu and the mocks hold.
    metrics = {name: {task.primary_metric: 0.0} for name, task in tasks.items()}
    metrics["belebele_zho_hant"]["acc_per_char"] = 1.0
    assert SUITES["report:zh:reading"].score(metrics) == pytest.approx(1 / 3)
    assert report_zh.score(metrics) == pytest.approx(1 / 9)

    # TMMLU+ is one benchmark through its own suite, as MMLU is in English knowledge.
    metrics = {name: {task.primary_metric: 0.0} for name, task in tasks.items()}
    for task in SUITES["tmmluplus"].tasks:
        metrics[task.name][task.primary_metric] = 1.0
    assert report_zh.score(metrics) == pytest.approx(1 / 3 / 3)

    report_en = SUITES["report:en"]
    metrics = {task.name: {task.primary_metric: 0.0} for task in report_en.tasks}
    for task in SUITES["mmlu"].tasks:
        metrics[task.name][task.primary_metric] = 1.0
    assert SUITES["report:en:knowledge"].score(metrics) == pytest.approx(1 / 11)
    assert report_en.score(metrics) == pytest.approx(1 / 11 / 3)


def test_report_shows_mathematics_code_and_text_beside_the_macros_never_inside() -> None:
    report = SUITES["report"]
    assert not report.scored
    assert [member.name for member in report.members] == [
        "report:en",
        "report:en:mathematics",
        "report:zh",
        "base_easy:code_bpb",
        "paloma",
        "tw_text",
        "report:zh:drcd_bpb",
        "genqa",
        "ceval",
    ]

    # GSM8K's pass@1 is not an accuracy to `scale`, so English mathematics sits beside the
    # macro, not inside it.
    assert SUITES["report:en:mathematics"].scale == "pass_at_1"
    assert "report:en:mathematics" not in {suite.name for suite in SUITES["report:en"].suites}
    for name in ("report:en", "report:zh"):
        inside = {task.name for task in SUITES[name].tasks}
        beside = {task.name for task in report.tasks} - inside
        assert not any(task.startswith(("paloma", "tw_text", "drcd", "ceval")) for task in inside)
        assert "gsm8k" in beside and "drcd_bpb" in beside


def test_every_tier_suite_is_registered_with_its_members() -> None:
    for name in ("decide", "report", "report_no_generation"):
        for suite in SUITES[name].suites:
            assert SUITES[suite.name] == suite


def test_report_no_generation_is_report_without_the_tasks_a_model_writes() -> None:
    report, without = SUITES["report"], SUITES["report_no_generation"]
    assert not without.scored
    dropped = [member.name for member in report.members if member not in without.members]
    assert dropped == ["report:en:mathematics", "genqa"]
    assert [member for member in without.members if member not in report.members] == []

    # Exactly the generative tasks go, so a Flock model is refused on none of what is left.
    generative = {task.name for task in report.tasks if isinstance(task, GenerativeTask)}
    assert {task.name for task in report.tasks} - {
        task.name for task in without.tasks
    } == generative
    assert generative == {
        "gsm8k",
        "coqa_gen",
        "drop_gen",
        "jeopardy_gen",
        "naturalqs_gen",
        "squad_gen",
    }
