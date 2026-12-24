from __future__ import annotations

from typing import Any

from flock.eval.tasks import SUITES, TASKS, MultipleChoiceTask
from flock.eval.tasks.civil import CIVIL_PAPER_TASKS
from flock.eval.tasks.tmmluplus import tmmluplus_doc
from flock.eval.tasks.tw_mock_exams import chinese_doc

# The domains whose header and shots are a TMMLU+ subject's, by that subject.
MATCHED = {
    "civil_accounting": "accounting",
    "civil_administrative_law": "administrative_law",
    "civil_chinese": "chinese_language_and_literature",
    "civil_computer": "computer_science",
    "civil_economics": "economics",
    "civil_taxation": "taxation",
}

# A test item and five shots, each as a TMMLU+ CSV row, with the outer whitespace both formats
# strip.
QUESTIONS = (
    (" 水在攝氏幾度結冰？", ("0 度", "50 度 ", "100 度", "200 度"), "A"),
    ("臺灣最高的山是哪一座？ ", ("玉山", "雪山", "合歡山", "阿里山"), "A"),
    ("一年有幾個月？", ("10", "11", "12", "13"), "C"),
    ("哪一個是水果？", (" 蘋果", "白菜", "米", "麵"), "A"),
    ("一週有幾天？", ("5", "6", "7", "8"), "C"),
    ("哪一個是顏色？", ("紅", "跑", "高", "快"), "A"),
)


def tmmluplus_row(index: int) -> dict[str, Any]:
    question, choices, answer = QUESTIONS[index]
    return {"index": index, "question": question, **dict(zip("ABCD", choices)), "answer": answer}


def civil_row(index: int) -> dict[str, Any]:
    question, choices, answer = QUESTIONS[index]
    options = [{"label": label, "text": text} for label, text in zip("ABCD", choices)]
    return {
        "hash": f"h{index}",
        "passage": "",
        "stem": question,
        "options": options,
        "answer": answer,
    }


def test_civil_papers_are_ten_private_domains_held_out() -> None:
    civil = SUITES["heldout:civil"]
    assert civil.tasks == CIVIL_PAPER_TASKS
    assert len(civil.tasks) == 10 and civil.scored and civil.metric is None
    assert "heldout:civil" in [member.name for member in SUITES["heldout"].members]
    shots = []
    for task in civil.tasks:
        assert isinstance(task, MultipleChoiceTask)
        assert task.fewshot is not None and task.fewshot.split == "dev"
        shots.extend(task.fewshot.ids)
        assert task.dataset.repo == "cerulean-works/civil-exams"
        assert task.dataset.subset == task.name.removeprefix("civil_")
        assert task.dataset.private and task.keep is None
        assert task.to_doc is chinese_doc
        assert task.primary_metric == "acc_per_char"
    assert len(shots) == len(set(shots)) == 50


def test_matched_domains_send_tmmluplus_requests() -> None:
    # The same item and shots through both tasks: every request is the same, so the two differ
    # only in their test items.
    for name, subject in MATCHED.items():
        civil, tmmluplus = TASKS[name], TASKS[f"tmmluplus_{subject}"]
        assert isinstance(civil, MultipleChoiceTask)
        assert isinstance(tmmluplus, MultipleChoiceTask)
        assert civil.primary_metric == tmmluplus.primary_metric
        ours = civil.requests(
            [chinese_doc(civil_row(0))], [chinese_doc(civil_row(i)) for i in range(1, 6)]
        )
        theirs = tmmluplus.requests(
            [tmmluplus_doc(tmmluplus_row(0))],
            [tmmluplus_doc(tmmluplus_row(i)) for i in range(1, 6)],
        )
        assert ours.description == theirs.description
        assert ours.has_uncond and theirs.has_uncond
        assert ours.requests == theirs.requests
