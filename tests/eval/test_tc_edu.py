from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from flock.eval.tasks import SUITES, TASKS, Fewshot, MultipleChoiceTask
from flock.eval.tasks.tc_edu import MANYSHOT_SHOTS, ROW_FIELDS, SUBJECTS, TC_EDU, TC_EDU_JH
from flock.eval.tasks.tw_mock_exams import chinese_doc, english_doc

if TYPE_CHECKING:
    from typing import Any


def test_every_test_row_is_scored_whatever_its_check(rows_by_split: dict[str, list[dict]]) -> None:
    def row(id: str, options: list[str], **fields: Any) -> dict:
        # The mock exams' columns, which the format reads, plus tc-edu's own record of the read.
        texts = [{"label": "ABCDE"[i], "text": text} for i, text in enumerate(options)]
        return {
            "hash": id,
            "uid": f"uid-{id}",
            "record_id": "r1",
            "number": None,
            "publisher": "hanlin",
            "school_year_semester": "111",
            "source_dataset": "high-school__tests",
            "extraction_method": "ooxml",
            "explanation": "解析",
            "passage": "",
            "stem": f"{id}？",
            "options": texts,
            "answer": "A",
            "rights": "publisher",
            "check": "ok",
            **fields,
        }

    base = TASKS["tc_edu_jh_social"]
    assert isinstance(base, MultipleChoiceTask)
    task = dataclasses.replace(base, fewshot=Fewshot("dev", ("s1",)))
    rows_by_split.update(
        dev=[row("s1", ["甲", "乙"])],
        test=[
            row("t1", ["甲", "乙", "丙", "丁", "戊"]),
            row("t2", ["甲", "乙"], passage="父親每天早起。"),
            row("t3", ["甲", "乙"], check="unsure", rights="official_paper"),
        ],
    )

    docs, shots = task.load()

    # No `keep`: an `unsure` row, whose key the reader couldn't confirm, is scored too.
    assert [doc.id for doc in docs] == ["t1", "t2", "t3"]
    assert [shot.id for shot in shots] == ["s1"]
    assert len(docs[0].choices) == 5
    assert docs[1].choices[0].context == "父親每天早起。\n問題：t2？\n答案："
    # The bank's own id is the row's native id; the metadata is copied, the explanation isn't.
    assert docs[2].source is not None
    assert docs[2].source.native_id == "uid-t3"
    assert docs[2].source.meta["check"] == "unsure"
    assert docs[2].source.meta["number"] is None
    assert "explanation" not in docs[2].source.meta
    assert task.description == "以下是關於社會考試單選題，請選出正確的答案。\n\n"


def test_nine_subjects_in_two_suites_read_one_pinned_repo() -> None:
    tasks = [TASKS[f"tc_edu_{subject.name}"] for subject in SUBJECTS]

    assert SUITES["tc_edu"] is TC_EDU and SUITES["tc_edu:jh"] is TC_EDU_JH
    assert [task.name for task in TC_EDU.tasks] == [task.name for task in tasks]
    # Senior-high Chinese is the one subject `tc_edu:jh` leaves out.
    assert [task.name for task in TC_EDU_JH.tasks] == [task.name for task in tasks[1:]]
    assert tasks[0].name == "tc_edu_hs_chinese"
    for subject, task in zip(SUBJECTS, tasks, strict=True):
        assert isinstance(task, MultipleChoiceTask)
        assert len(set(subject.shots)) == 5
        assert task.dataset.subset == subject.name
        assert task.dataset.repo == "cerulean-works/tc-edu-exams"
        assert task.keep is None


def test_cap_suites_hold_the_five_exam_subjects_and_add_no_task() -> None:
    names = [
        "tc_edu_jh_chinese",
        "tc_edu_jh_english",
        "tc_edu_jh_math",
        "tc_edu_jh_science",
        "tc_edu_jh_social",
    ]

    for name, metric in (("tc_edu:cap", None), ("tc_edu:cap:bpb", "bpb")):
        suite = SUITES[name]
        assert [task.name for task in suite.tasks] == names
        assert suite.metric == metric
        # The same task objects `tc_edu:jh` scores, so a cap score reuses its predictions.
        assert all(task is TASKS[task.name] for task in suite.tasks)
        assert suite in SUITES["tc_edu:all"].members


def test_english_alone_takes_olmes_english_format() -> None:
    for task in TC_EDU.tasks:
        assert isinstance(task, MultipleChoiceTask)
        english = task.name == "tc_edu_jh_english"
        assert task.to_doc is (english_doc if english else chinese_doc)
        assert task.unconditional_context == ("Answer:" if english else "答案：")


def test_manyshot_tasks_change_only_the_name_revision_and_shots() -> None:
    names = [name for name in TASKS if name.startswith("tc_edu_manyshot_")]
    # 11 budgets at or above the 10-shot floor and one 5-shot baseline per subject.
    assert len(names) == 17

    for subject, counts in MANYSHOT_SHOTS.items():
        base = TASKS[f"tc_edu_{subject}"]
        assert isinstance(base, MultipleChoiceTask)
        assert counts["5shot"] == 5
        for budget, num_shots in counts.items():
            task = TASKS[f"tc_edu_manyshot_{budget}_{subject}"]
            assert isinstance(task, MultipleChoiceTask)
            assert task.fewshot == Fewshot("long_context", num_shots=num_shots)
            assert task.dataset.revision == "83677842ba8bd843c1163338a12af07eb6f4b095"
            assert task.dataset.private
            # One instrument: the format, metric and targets are the subject task's. Only the
            # sentence saying what it is differs too.
            same = dataclasses.replace(
                task, name=base.name, dataset=base.dataset, fewshot=base.fewshot, about=base.about
            )
            assert same == base


def test_manyshot_shots_are_the_head_of_the_long_context_split(
    rows_by_split: dict[str, list[dict]],
) -> None:
    def row(id: str) -> dict:
        options = [{"label": "A", "text": "甲"}, {"label": "B", "text": "乙"}]
        return {"hash": id, "passage": "", "stem": f"{id}？", "options": options, "answer": "A"}

    # Only scored rows give the columns `row_fields` names.
    scored = {**row("t1"), **dict.fromkeys(("uid", *ROW_FIELDS.meta), "x")}
    rows_by_split.update(test=[scored], long_context=[row(f"l{i}") for i in range(30)])
    task = TASKS["tc_edu_manyshot_4k_jh_social"]
    assert isinstance(task, MultipleChoiceTask)

    docs, shots = task.load()

    assert [shot.id for shot in shots] == [f"l{i}" for i in range(19)]
    context = task.requests(docs, shots).requests[0].context
    assert context.count("問題：") == 20


def test_cap_papers_take_tc_edu_cap_prompt_and_differ_only_in_their_items() -> None:
    cap = SUITES["heldout:cap"]
    assert [task.name for task in cap.tasks] == [
        "cap_chinese",
        "cap_english",
        "cap_math",
        "cap_science",
        "cap_social",
    ]
    assert cap.scored and cap.metric is None
    for task, tc_edu in zip(cap.tasks, SUITES["tc_edu:cap"].tasks, strict=True):
        assert isinstance(task, MultipleChoiceTask) and isinstance(tc_edu, MultipleChoiceTask)
        # The same header, format, shots and metric: only the dataset and its rows differ.
        assert task.description == tc_edu.description
        assert task.to_doc is tc_edu.to_doc
        assert task.fewshot == tc_edu.fewshot
        assert task.primary_metric == tc_edu.primary_metric
        assert task.dataset.repo == "cerulean-works/cap-exams"
        assert task.name.removeprefix("cap_") == tc_edu.name.removeprefix("tc_edu_jh_")
        assert task.dataset.subset == task.name.removeprefix("cap_")
        assert task.dataset.private
        assert task.keep is None
