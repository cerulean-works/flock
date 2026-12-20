"""Generated exact-answer tasks (`flock/eval/scripts/generate_tasks.py`): arithmetic, algebra, word problems and the output of short Python programs, in English and Traditional Chinese, scored on the answer's bits per byte and, as a separate task, on whether greedy decoding writes exactly the answer. Candidates being screened for a decide extension."""

import functools
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.scripts.generate_tasks import FAMILIES, LANGUAGES
from flock.eval.tasks.base import Choice, Dataset, Fewshot, GoldOnlyTask, MCDoc
from flock.eval.tasks.generative import GenerativeTask, Grade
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


def generated_grade(continuation: str, references: tuple[str, ...]) -> Grade:
    """Right only if the continuation, up to the line end where decoding stops, is the answer itself."""
    answer = continuation.strip()
    return Grade(answer, float(answer == references[0].strip()))


# One BPB task per family and language, shown the 5 rows of its `train` split.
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
        metrics=("bpb",),
    )
    for family in FAMILIES
    for language in LANGUAGES
)

# The same docs and examples, decoded greedily up to the line end and graded by exact match: the
# gold-only task's greedy check passes an answer greedy decoding only begins, such as ` 12` of
# ` 123`, so exact match needs the model to stop. Every answer is one short line.
GENERATED_EXACT_TASKS = tuple(
    GenerativeTask(
        name=f"generated_exact_{task.name.removeprefix('generated_')}",
        dataset=task.dataset,
        to_doc=task.to_doc,
        fewshot=task.fewshot,
        sampling=Sampling(max_new_tokens=32, stops=("\n",)),
        samples=1,
        grade=generated_grade,
    )
    for task in GENERATED_TASKS
)

GENERATED = Suite("generated", GENERATED_TASKS, metric="bpb")
GENERATED_EXACT = Suite("generated:exact", GENERATED_EXACT_TASKS)
