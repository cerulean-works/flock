from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest

from flock.eval.requests import Request
from flock.eval.run import score_task
from flock.eval.tasks import TASKS, Choice, MCDoc, MultipleChoiceTask, Suite, cloze
from flock.eval.tasks.arc import ARC_CHALLENGE
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT, belebele_doc
from flock.eval.tasks.mmlu import MMLU
from flock.eval.tasks.options_shown import (
    MMLU_MC,
    TMMLUPLUS_MC_TEXT,
    arc_mc_doc,
    arc_mc_text_doc,
    belebele_mc_doc,
    show_options,
    shown,
    tmmluplus_mc_doc,
)
from flock.eval.tasks.tmmluplus import TMMLUPLUS

from . import toy

if TYPE_CHECKING:
    from typing import Any

    from flock.eval.model import ScoringModel


def olmes_mcq_prompt(question: str, choices: list[str]) -> str:
    """OLMES's `make_mcq_prompt` with its defaults (`oe_eval/tasks/utils.py:64-87`, `5a51f50`), copied as the oracle."""
    labels = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    text = "\n".join(f"{' A.'.replace('A', label)} {c}" for label, c in zip(labels, choices))
    return f"Question: {question}\n{text}\nAnswer:"


def test_letter_form_is_olmes_multiple_choice_prompt_scoring_the_label() -> None:
    row = toy.ROWS["test"][0]
    prompt = olmes_mcq_prompt("What do bees make?", ["honey", "milk", "silk"])

    assert arc_mc_doc(row) == MCDoc(
        "q-1", (Choice(prompt, " A"), Choice(prompt, " B"), Choice(prompt, " C")), 0
    )
    # The same prompt, scoring each answer as the cloze doc does.
    assert arc_mc_text_doc(row) == MCDoc(
        "q-1", (Choice(prompt, " honey"), Choice(prompt, " milk"), Choice(prompt, " silk")), 0
    )


def test_chinese_labels_are_written_as_their_continuations_with_no_space() -> None:
    row: dict[str, Any] = {"question": " 水在攝氏幾度結冰？", "A": "0 度", "B": "50 度"}
    row |= {"C": "100 度", "D": "200 度 ", "answer": "B", "index": 7}
    prompt = "問題：水在攝氏幾度結冰？\nA. 0 度\nB. 50 度\nC. 100 度\nD. 200 度\n答案："

    doc = tmmluplus_mc_doc(row)

    assert doc.choices == tuple(Choice(prompt, letter) for letter in "ABCD")
    assert (doc.id, doc.gold) == ("7", 1)


def test_question_with_its_own_newlines_keeps_them_above_the_options() -> None:
    doc = MCDoc("x", cloze("Read this.\nWhat is it?", ("a", "b")), 1)

    assert show_options(doc, letters=True).choices[1] == Choice(
        "Question: Read this.\nWhat is it?\n A. a\n B. b\nAnswer:", " B"
    )


def test_show_options_rejects_docs_it_cannot_render() -> None:
    per_choice = MCDoc("x", (Choice("Q: 1\nA:", " a"), Choice("Q: 2\nA:", " b")), 0)
    with pytest.raises(ValueError, match="doc x: choices with different contexts"):
        show_options(per_choice, letters=True)

    chinese = MCDoc("x", cloze("問？", ("甲", "乙"), separator=""), 0)
    with pytest.raises(ValueError, match="doc x: an answer doesn't start with ' '"):
        show_options(chinese, letters=True)

    with_example = dataclasses.replace(chinese, example="問？甲")
    with pytest.raises(ValueError, match="doc x: its example would show the cloze text"):
        show_options(with_example, letters=True, separator="")


def test_forms_keep_the_cloze_items_and_examples_and_only_the_letter_drops_pmi() -> None:
    letter = shown(toy.TASK, letters=True)
    text = shown(toy.TASK, letters=False)

    assert (letter.name, text.name) == ("toy_mc", "toy_mc_text")
    for form in (letter, text):
        assert (form.dataset, form.fewshot, form.description) == (
            toy.TASK.dataset,
            toy.TASK.fewshot,
            toy.TASK.description,
        )
    # OLMES's `:mc` tasks score the summed log-probability with no unconditional requests.
    assert (letter.primary_metric, letter.unconditional_context) == ("acc_raw", None)
    assert "acc_uncond" not in letter.reported_metrics
    assert (text.primary_metric, text.unconditional_context) == ("acc_per_char", "Answer:")

    cloze_docs, _ = toy.TASK.load()
    letter_docs, shots = letter.load()
    assert [doc.gold for doc in letter_docs] == [doc.gold for doc in cloze_docs]
    assert [shot.id for shot in shots] == ["shot-2", "shot-1"]


def test_letter_form_shows_each_example_with_its_options_and_gold_label() -> None:
    task = shown(toy.TASK, letters=True)

    built = task.requests(*task.load())

    assert built.requests[0] == Request(
        "Question: 臺灣最高的山是哪一座？\n A. 玉山\n B. 雪山\n C. 合歡山\nAnswer: A\n\n"
        "Question: Which gas do plants take in?\n A. oxygen\n B. carbon dioxide\nAnswer: B\n\n"
        "Question: What do bees make?\n A. honey\n B. milk\n C. silk\nAnswer:",
        " A",
    )
    assert len(built.requests) == 3 + 4  # No unconditional requests.
    assert built.hash != shown(toy.TASK, letters=False).requests(*task.load()).hash


def test_forms_score_end_to_end_on_a_tiny_model(scorer: ScoringModel) -> None:
    letter = score_task(scorer, shown(toy.TASK, letters=True))
    text = score_task(scorer, shown(toy.TASK, letters=False))

    assert letter.primary_metric == "acc_raw"
    assert "acc_uncond" not in letter.metrics
    assert "acc_uncond" in text.metrics
    assert letter.num_docs == text.num_docs == 2


def test_suites_keep_their_shape_with_every_task_renamed() -> None:
    assert MMLU_MC.name == "mmlu:mc"
    assert [task.name for task in MMLU_MC.tasks] == [f"{task.name}_mc" for task in MMLU.tasks]

    # TMMLU+ averages its four categories, and each form keeps that.
    assert [member.name for member in TMMLUPLUS_MC_TEXT.members] == [
        f"{member.name}:mc_text" for member in TMMLUPLUS.members
    ]
    assert all(isinstance(member, Suite) for member in TMMLUPLUS_MC_TEXT.members)
    assert len(TMMLUPLUS_MC_TEXT.tasks) == len(TMMLUPLUS.tasks)


def test_every_form_is_registered_beside_its_cloze_task() -> None:
    for name in ("arc_challenge", "csqa", "mmlu_anatomy", "tmmluplus_ttqav2", "belebele_zho_hant"):
        for suffix in ("_mc", "_mc_text"):
            form = TASKS[name + suffix]
            assert isinstance(form, MultipleChoiceTask)
            assert form.dataset == TASKS[name].dataset
    assert TASKS["arc_challenge_mc_text"] == shown(ARC_CHALLENGE, letters=False)


def test_belebele_doc_puts_the_passage_first_and_maps_the_answer_number() -> None:
    row: dict[str, Any] = {
        "flores_passage": " 玉山是臺灣最高的山。 ",
        "question": "臺灣最高的山是？",
        "index": 3,
    }
    row |= {"mc_answer1": "雪山", "mc_answer2": "玉山", "mc_answer3": "合歡山"}
    row |= {"mc_answer4": "阿里山", "correct_answer_num": "2"}
    context = "文章：玉山是臺灣最高的山。\n問題：臺灣最高的山是？\n答案："

    doc = belebele_doc(row)

    assert doc.choices[1] == Choice(context, "玉山")
    assert (doc.id, doc.gold) == ("3", 1)
    assert belebele_mc_doc(row).choices[3] == Choice(
        "文章：玉山是臺灣最高的山。\n問題：臺灣最高的山是？\nA. 雪山\nB. 玉山\nC. 合歡山\nD. 阿里山\n答案：",
        "D",
    )


def test_belebele_examples_skip_the_doc_itself(
    rows_by_split: dict[str, list[dict[str, Any]]],
) -> None:
    rows = []
    for index in range(12):
        rows.append(
            {
                "flores_passage": f"文章{index}",
                "question": f"問題{index}",
                "mc_answer1": "甲",
                "mc_answer2": "乙",
                "mc_answer3": "丙",
                "mc_answer4": "丁",
                "correct_answer_num": "1",
                "index": index,
            }
        )
    rows_by_split["test"] = rows

    docs, shots = BELEBELE_ZHO_HANT.load()
    built = BELEBELE_ZHO_HANT.requests(docs, shots)

    assert [shots[i].id for i in built.shown[0]] == ["1", "3", "5", "7", "9"]
    assert [shots[i].id for i in built.shown[2]] == ["0", "1", "3", "5", "7"]
