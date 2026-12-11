"""MMLU-Pro (Wang et al. 2024, 2406.01574): exam questions in 14 categories with up to 10 options, scored by the option letter, one task each."""

import functools
from typing import Any

from flock.eval.tasks.base import Choice, Dataset, Fewshot, MCDoc, MultipleChoiceTask, RowFields
from flock.eval.tasks.suite import Suite

# OLMES's `MMLU_PRO_CATEGORIES` (`oe_eval/data/mmlu_pro_categories.py`), the order the
# validation split holds them in, 5 rows each.
CATEGORIES = (
    "math",
    "health",
    "physics",
    "business",
    "biology",
    "chemistry",
    "computer science",
    "economics",
    "engineering",
    "philosophy",
    "other",
    "history",
    "psychology",
    "law",
)


def mmlu_pro_doc(row: dict[str, Any]) -> MCDoc:
    """An MMLU-Pro row as a multiple-choice doc in OLMES's `make_mcq_prompt` format: the question, each option on its own line as ` A. <option>`, then `Answer:`, scored on the letters ` A` to ` J`."""
    labels = "ABCDEFGHIJ"[: len(row["options"])]
    options = "\n".join(f" {label}. {option}" for label, option in zip(labels, row["options"]))
    context = f"Question: {row['question']}\n{options}\nAnswer:"
    return MCDoc(
        id=str(row["question_id"]),
        choices=tuple(Choice(context, f" {label}") for label in labels),
        gold=row["answer_index"],
    )


def in_category(row: dict[str, Any], category: str) -> bool:
    """Whether an MMLU-Pro row is in `category`, as OLMES's `test_docs` keeps a category's rows."""
    return row["category"] == category


def mmlu_pro_task(category: str, position: int) -> MultipleChoiceTask:
    """The task of one category, the `position`th in `CATEGORIES`."""
    return MultipleChoiceTask(
        name=f"mmlu_pro_{category.replace(' ', '_')}",
        dataset=Dataset(
            repo="TIGER-Lab/MMLU-Pro",
            revision="b189ec765aa7ed75c8acfea42df31fdae71f97be",
            subset=None,
            split="test",
        ),
        to_doc=mmlu_pro_doc,
        # OLMES's `mmlu_pro:mc::none` scores the letters' log-probabilities with no
        # normalization and no unconditional scores (`GenericMMLUPro`).
        primary_metric="acc_raw",
        unconditional_context=None,
        keep=functools.partial(in_category, category=category),
        # The category's 5 validation rows in order (`fewshot_examples`), which are the
        # `position`th five of the split.
        fewshot=Fewshot(
            split="validation", ids=tuple(str(5 * position + shot) for shot in range(5))
        ),
        row_fields=RowFields(subject="category", meta=("src",)),
        about=(
            f"QA: MMLU-Pro's harder, reasoning-focused exam questions in the {category} category, "
            "in English, as multiple choice by option letter."
        ),
    )


# OLMES's `mmlu_pro:mc::olmo3:heldout`, one of OLMo 3's 4 held-out benchmarks (2512.13961):
# 5 shots, the micro average over categories, which weighs each by its questions.
MMLU_PRO_TASKS = tuple(
    mmlu_pro_task(category, position) for position, category in enumerate(CATEGORIES)
)
MMLU_PRO = Suite(
    "heldout:mmlu_pro",
    MMLU_PRO_TASKS,
    micro=True,
    about=(
        "MMLU-Pro: OLMo 3's held-out QA check, harder exam questions with more options than "
        "MMLU's, accuracy over all categories."
    ),
)
