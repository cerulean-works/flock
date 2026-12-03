from __future__ import annotations

from typing import TYPE_CHECKING

from flock.eval.tasks import TASKS, Choice
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT, belebele_doc

if TYPE_CHECKING:
    from typing import Any

WIKI = "https://en.wikinews.org/wiki/"
# The articles of the five example rows, by row index.
SHOT_ARTICLES = {
    0: WIKI + "Explosion_at_earthquake-damaged_Fukushima_nuclear_power_plant",
    1: WIKI + "Extremely_drug-resistant_tuberculosis_strain_emerges_in_South_Africa",
    3: WIKI + "FAA:_Metroplex_NextGen_project_in_place_in_north_Texas",
    5: WIKI + "FBI_recruits_for_%22War_on_Porn%22",
    7: WIKI + "Fighter_jet_crashes_during_Children%27s_Day_airshow_in_Thailand",
}


def row(index: int, link: str) -> dict[str, Any]:
    """A row in Belebele's schema, whose correct answer is the first."""
    return {
        "link": link,
        "flores_passage": f"文章{index}",
        "question": f"問題{index}",
        "mc_answer1": "甲",
        "mc_answer2": "乙",
        "mc_answer3": "丙",
        "mc_answer4": "丁",
        "correct_answer_num": "1",
        "index": index,
    }


def test_doc_puts_the_passage_first_and_maps_the_answer_number() -> None:
    doc = belebele_doc(
        {
            "flores_passage": " 玉山是臺灣最高的山。 ",
            "question": " 臺灣最高的山是？",
            "mc_answer1": "雪山",
            "mc_answer2": " 玉山 ",
            "mc_answer3": "合歡山",
            "mc_answer4": "阿里山",
            "correct_answer_num": "2",
            "index": 3,
        }
    )

    context = "文章：玉山是臺灣最高的山。\n問題：臺灣最高的山是？\n答案："
    assert doc.choices[1] == Choice(context, "玉山")
    assert [choice.continuation for choice in doc.choices] == ["雪山", "玉山", "合歡山", "阿里山"]
    assert (doc.id, doc.gold) == ("3", 1)


def test_no_question_on_an_example_passage_is_scored(
    rows_by_split: dict[str, list[dict[str, Any]]],
) -> None:
    # Rows 9, 2, 4, 6 and 8 ask about the passages of examples 0, 1, 3, 5 and 7.
    siblings = {9: 0, 2: 1, 4: 3, 6: 5, 8: 7}
    rows = []
    for index in range(12):
        link = SHOT_ARTICLES.get(index, f"https://example.org/{index}")
        if index in siblings:
            link = SHOT_ARTICLES[siblings[index]]
        rows.append(row(index, link))
    rows_by_split["test"] = rows

    docs, shots = BELEBELE_ZHO_HANT.load()
    built = BELEBELE_ZHO_HANT.requests(docs, shots)

    assert [doc.id for doc in docs] == ["10", "11"]
    assert [shot.id for shot in shots] == ["0", "1", "3", "5", "7"]
    # Each scored doc sees the five examples in order, then its own passage.
    examples = "\n\n".join(f"文章：文章{i}\n問題：問題{i}\n答案：甲" for i in (0, 1, 3, 5, 7))
    assert built.requests[0].context == examples + "\n\n文章：文章10\n問題：問題10\n答案："
    assert TASKS["belebele_zho_hant"] is BELEBELE_ZHO_HANT
