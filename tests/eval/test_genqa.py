import json

import pytest

from flock.eval.tasks import SUITES, TASKS
from flock.eval.tasks.genqa import (
    GENQA_TASKS,
    coqa_doc,
    coqa_turns,
    drop_doc,
    drop_f1,
    drop_grade,
    jeopardy_doc,
    naturalqs_doc,
    squad_doc,
    squad_f1,
)
from flock.eval.tasks.shots.genqa import DROP_SHOTS, JEOPARDY_SHOTS, NATURALQS_SHOTS, SQUAD_SHOTS


@pytest.mark.parametrize(
    ("text", "references", "answer", "f1"),
    [
        # Case, punctuation, articles and spacing go before tokens are compared.
        (" The Eiffel  Tower.", ("eiffel tower",), "eiffel tower", 1.0),
        # Precision 1/2, recall 1.
        (" Paris, France", ("Paris",), "paris france", 2 / 3),
        # The best reference counts.
        (" blue", ("red", "Blue"), "blue", 1.0),
        ("", ("red",), "", 0.0),
        # Multi-byte text keeps its characters.
        (" 玉山", ("玉山",), "玉山", 1.0),
    ],
)
def test_squad_f1_is_the_best_token_f1_over_references(
    text: str, references: tuple[str, ...], answer: str, f1: float
) -> None:
    grade = squad_f1(text, references)
    assert grade.answer == answer
    assert grade.score == pytest.approx(f1)


@pytest.mark.parametrize(
    ("text", "references", "f1"),
    [
        # Numbers compare as floats: precision 1/2, recall 1, rounded to 2 decimals.
        (" 12 yards", ["12"], 0.67),
        (" 12.0", ["12"], 1.0),
        # A reference with a number needs that number predicted.
        (" 13 yards", ["12 yards"], 0.0),
        # Hyphens split tokens.
        (" well-known", ["well known"], 1.0),
        # One predicted span against a reference of two scores the span it matches, halved.
        (" Chaz Schilens", [("Chaz Schilens", "JaMarcus Russell")], 0.5),
        # A reference whose first character is whitespace is skipped, as OLMES skips it.
        (" x", [" x"], 0.0),
        (" x", [" x", "x"], 1.0),
    ],
)
def test_drop_f1_scores_bags_of_tokens_as_the_drop_evaluation(
    text: str, references: list[str | tuple[str, ...]], f1: float
) -> None:
    assert drop_f1(text, references).score == f1


def test_drop_doc_reads_numbers_dates_and_spans_once_each_in_order() -> None:
    row = {**DROP_SHOTS[2], "index": 7}
    row["validated_answers"] = {
        "number": ["", "1344"],
        "date": [
            {"day": "", "month": "June", "year": "1344"},
            {"day": "", "month": "", "year": ""},
        ],
        "spans": [[], []],
    }

    doc = drop_doc(row)

    # The dataset's date answer, its repeat dropped, then the number.
    assert [json.loads(choice.continuation) for choice in doc.choices] == [["June 1344"], ["1344"]]
    assert doc.id == "7"
    assert doc.choices[0].context.startswith("Passage: In 1344, Momchil")
    assert doc.choices[0].context.endswith(
        "\nQuestion: When did Momchil defeat the Ottoman fleet near the Portogalos bay?\nAnswer:"
    )
    assert doc.example_text == doc.choices[0].context + " June 1344"
    assert drop_grade(" in June 1344", tuple(c.continuation for c in doc.choices)).score == 0.8


def test_jeopardy_naturalqs_and_squad_docs_render_olmes_prompts() -> None:
    jeopardy = jeopardy_doc(JEOPARDY_SHOTS[0])
    assert jeopardy.choices[0].context == (
        "Category: HISTORY\nQuestion: Under the 1814 Treaty of Kiel, this country gave Norway to "
        "Sweden but kept Greenland & other islands\nAnswer:"
    )
    assert jeopardy.choices[0].continuation == "Denmark"

    naturalqs = naturalqs_doc(NATURALQS_SHOTS[3])
    assert [choice.continuation for choice in naturalqs.choices] == ['"Buzz" Brainard', "Cameron"]
    assert naturalqs.example_text.endswith('\nAnswer: "Buzz" Brainard, Cameron')

    squad = squad_doc(SQUAD_SHOTS[1])
    assert squad.choices[0].context.startswith("Title: Beyoncé\nBackground: Beyoncé Giselle")
    assert squad.choices[0].context.endswith(
        "\nQuestion: When did Beyonce leave Destiny's Child and become a solo singer?\nAnswer:"
    )
    assert squad.example_text.endswith("Answer: 2003")


COQA_ROW = {
    "id": "story",
    "source": "wikipedia",
    "story": "Yushan is the highest peak.",
    "questions": {"input_text": ["What is highest?", "Where is it?"]},
    "answers": {"input_text": ["Yushan", "Taiwan"]},
    "additional_answers": {
        "0": {"input_text": ["Yushan peak", ""]},
        "1": {"input_text": ["the mountain"]},
    },
}


def test_coqa_makes_one_doc_per_turn_with_the_turns_before_it() -> None:
    first, second = (coqa_doc(turn) for turn in coqa_turns(COQA_ROW))

    # Additional answers that are empty or missing for a turn are skipped.
    assert [c.continuation for c in first.choices] == ["Yushan", "Yushan peak", "the mountain"]
    assert [c.continuation for c in second.choices] == ["Taiwan"]
    assert second.id == "story_turn1"
    assert second.choices[0].context == (
        "Passage: Yushan is the highest peak.\n\nPreceding questions:\n\n"
        "Question: What is highest?\nAnswer: Yushan\n\nFinal question:\n\n"
        "Question: Where is it?\nAnswer:"
    )
    assert first.choices[0].context == (
        "Passage: Yushan is the highest peak.\n\nFinal question:\n\n"
        "Question: What is highest?\nAnswer:"
    )


def test_genqa_tasks_carry_olmes_xlarge_settings() -> None:
    settings = {
        task.name: (task.sampling.max_new_tokens, task.sampling.stops, task.sample)
        for task in GENQA_TASKS
    }
    assert settings == {
        "drop_gen": (100, ("Passage:", "Question:", "\n\n"), 10_000),
        "jeopardy_gen": (50, ("\n\n", "Question:", "Category:"), 10_000),
        "naturalqs_gen": (50, ("Question:", "Q:", "\n\n"), 10_000),
        "squad_gen": (50, ("Title:", "\n\n"), 10_000),
        "coqa_gen": (50, ("\n\n", "Answer:", "Question:"), 10_000),
    }
    for task in GENQA_TASKS:
        assert task.sampling.temperature == 0
        assert task.samples == 1
        assert task.reported_metrics == ("f1", "f1_stderr")
        assert TASKS[task.name] is task
    assert [task.name for task in SUITES["genqa"].tasks] == [task.name for task in GENQA_TASKS]
