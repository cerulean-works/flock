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


# Belebele has no reference cloze task: OLMES has none, and lm-evaluation-harness's `belebele`
# scores answer letters. The format, PMI after `答案：` and accuracy per character follow TMMLU+'s.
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
    # Belebele has no dev split, so 5 examples come from the scored split as OLMES takes curated
    # ones, each doc skipping itself: the first question on each of the first six passages.
    fewshot=Fewshot(split="test", ids=("0", "1", "3", "5", "7", "9"), num_shots=5),
    unconditional_context=CHINESE_ANSWER_PREFIX,
)
