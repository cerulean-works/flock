"""Generated exact-answer tasks (`flock/eval/scripts/generate_tasks.py`): arithmetic, algebra, word problems and the output of short Python programs, in English and Traditional Chinese, scored on the answer's bits per byte and on whether greedy decoding writes it. Candidates being screened for a decide extension: no scored suite reads them."""

import functools
from typing import Any

from flock.eval.scripts.generate_tasks import FAMILIES, LANGUAGES
from flock.eval.tasks.base import Choice, Dataset, Fewshot, GoldOnlyTask, MCDoc
from flock.eval.tasks.suite import Suite

# OLMES's `Question: ... Answer:` frame (`oe_eval/tasks/oe_eval_tasks/gsm8k.py`), and the same
# frame with full-width colons and no space before the answer, as Taiwanese text writes it.
FRAMES = {"en": ("Question: ", "\nAnswer:", " "), "zh_hant": ("問題：", "\n答案：", "")}


def generated_doc(row: dict[str, Any], language: str) -> MCDoc:
    """A generated row as a gold-only doc: the question in its language's frame, then the answer."""
    question, answer, space = FRAMES[language]
    return MCDoc(
        id=row["id"],
        choices=(Choice(f"{question}{row['question']}{answer}", f"{space}{row['answer']}"),),
        gold=0,
    )


# One task per family and language, shown the 5 rows of its `train` split.
GENERATED_TASKS = tuple(
    GoldOnlyTask(
        name=f"generated_{family}_{language}",
        dataset=Dataset(
            repo="cerulean-works/flock-eval-generated",
            revision="eb683c1e00c949f71186cef599e3af41c2b0bf64",
            subset=f"{family}_{language}",
            split="test",
            private=True,
        ),
        to_doc=functools.partial(generated_doc, language=language),
        fewshot=Fewshot(split="train", num_shots=5),
        metrics=("bpb", "acc_greedy"),
    )
    for family in FAMILIES
    for language in LANGUAGES
)

GENERATED = Suite("generated", GENERATED_TASKS, metric="bpb")
