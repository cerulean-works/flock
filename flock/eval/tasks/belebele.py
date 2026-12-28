"""Belebele (Bandarkar et al. 2024, 2308.16884): reading comprehension on FLORES passages, here its Traditional Chinese set."""

from typing import Any

from flock.eval.tasks.base import (
    CHINESE_ANSWER_PREFIX,
    CHINESE_QUESTION_PREFIX,
    Dataset,
    Fewshot,
    MCDoc,
    MultipleChoiceTask,
    cloze,
)


def belebele_doc(row: dict[str, Any]) -> MCDoc:
    """A Belebele row as a Chinese cloze doc with its passage first, in DRCD's `文章：` format (stage file 010), identified by its row index as MMLU is in OLMES."""
    passage = row["flores_passage"].strip()

    return MCDoc(
        id=str(row["index"]),
        choices=cloze(
            row["question"].strip(),
            [row[f"mc_answer{number}"].strip() for number in range(1, 5)],
            question_prefix=f"文章：{passage}\n{CHINESE_QUESTION_PREFIX}",
            answer_prefix=CHINESE_ANSWER_PREFIX,
            separator="",
        ),
        # `correct_answer_num` is "1" to "4".
        gold=int(row["correct_answer_num"]) - 1,
    )


def not_on_a_shot_passage(row: dict[str, Any]) -> bool:
    """Whether a row's passage comes from none of the few-shot examples' articles, compared by the article's link, which also drops other passages of those articles."""
    # A Belebele passage has up to two questions, so another question on an example's passage
    # would be shown that passage with an answer.
    return row["link"] not in {
        "https://en.wikinews.org/wiki/Explosion_at_earthquake-damaged_Fukushima_nuclear_power_plant",
        "https://en.wikinews.org/wiki/Extremely_drug-resistant_tuberculosis_strain_emerges_in_South_Africa",
        "https://en.wikinews.org/wiki/FAA:_Metroplex_NextGen_project_in_place_in_north_Texas",
        "https://en.wikinews.org/wiki/FBI_recruits_for_%22War_on_Porn%22",
        "https://en.wikinews.org/wiki/Fighter_jet_crashes_during_Children%27s_Day_airshow_in_Thailand",
    }


# Scored in cloze form, as FineWeb2 scores Belebele for Chinese (2506.20920, Table 7): OLMES has no
# Belebele task, and lm-evaluation-harness's scores answer letters. The format, PMI after `答案：`
# and accuracy per character follow TMMLU+'s.
BELEBELE_ZHO_HANT = MultipleChoiceTask(
    name="belebele_zho_hant",
    dataset=Dataset(
        repo="facebook/belebele",
        revision="7899cdfa4e1e0d733fd77c848e2c273cb1d32be2",
        subset="zho_Hant",
        # Belebele's one split, 900 questions.
        split="test",
        row_index=True,
    ),
    to_doc=belebele_doc,
    primary_metric="acc_per_char",
    # Belebele has no dev split, so the 5 examples are the first question on each of its first
    # five passages, and every question on those passages is left out of scoring: 890 are scored.
    fewshot=Fewshot(split="test", ids=("0", "1", "3", "5", "7")),
    unconditional_context=CHINESE_ANSWER_PREFIX,
    keep=not_on_a_shot_passage,
    about=(
        "Belebele: Traditional Chinese reading comprehension, questions on FLORES passages, as "
        "multiple choice."
    ),
)
