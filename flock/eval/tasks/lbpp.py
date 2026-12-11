"""LBPP (Matton et al. 2024, 2407.07565): 162 Python problems harder than MBPP's, scored by running the programs the model writes against their tests."""

import random
from typing import Any

from flock.eval.execution import passes
from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, MCDoc, RowFields
from flock.eval.tasks.generative import GenerativeTask, Grade
from flock.eval.tasks.suite import Suite


def lbpp_doc(row: dict[str, Any]) -> MCDoc:
    """An LBPP row as a generative doc in OLMES's `evalplus` format, the problem and one of its tests in a code block, then the start of the answer's code block, and its tests as the reference."""
    # OLMES shows `random.choice(test_list)` from the unseeded module generator, so its prompts
    # change from run to run. Ours draws the test from a generator seeded by the doc's id.
    shown = random.Random(row["task_id"]).choice(row["test_list"])
    context = (
        "Please provide a self-contained Python script that solves the following problem in a "
        f"markdown code block:\n```\n{row['instruction'].strip()}\n{shown}\n```\n"
        "Here is the completed function:\n\n```python\n"
    )

    # OLMES's `_process_code_results`: the setup, then every test, without the first line,
    # meant to drop the setup's `from code import <function>`. Kept as there where that line is
    # another import (5 rows at the pinned revision) and for the canary row, which has no setup
    # and one test, so nothing is left to run: `pass` stands for it, as a reference can't be empty.
    lines = "\n".join(row["test_list"]).split("\n")
    if row["test_setup"]:
        lines = row["test_setup"].split("\n") + lines
    tests = "\n".join(lines[1:]) or "pass"

    return MCDoc(id=row["task_id"], choices=(Choice(context, tests),), gold=0)


def lbpp_grade(text: str, references: tuple[str, ...]) -> Grade:
    """Whether the program the model wrote passes the doc's tests, run after it as OLMES runs them (see [`~eval.execution.passes`]). No answer is read from the program."""
    return Grade("", float(passes(text + "\n" + references[0])))


# OLMES's `lbpp::olmo3`, one of OLMo 3's 4 held-out benchmarks (2512.13961): 0 shots, 32 samples
# at temperature 0.6 and top-p 0.6, up to 4,096 tokens, stopping where the code block or the
# function ends. Its primary metric is pass@1.
LBPP = GenerativeTask(
    name="lbpp",
    dataset=Dataset(
        repo="cerulean-works/lbpp-decoded",
        revision="8b097b61447f04153fef7fee1cc7fdf96fc2febc",
        subset="python",
        split="test",
        private=True,
    ),
    to_doc=lbpp_doc,
    sampling=Sampling(
        max_new_tokens=4096,
        stops=("```", '\n"""', "\nassert", "\n#"),
        temperature=0.6,
        top_p=0.6,
    ),
    samples=32,
    grade=lbpp_grade,
    runs_code=True,
    row_fields=RowFields(subject="title"),
    about=(
        "Code: LBPP's Python problems, harder than MBPP's, with English instructions, graded by "
        "running sampled programs against their tests."
    ),
)
LBPP_SUITE = Suite(
    "heldout:lbpp",
    (LBPP,),
    about=(
        "LBPP: OLMo 3's held-out code check, the pass rate of sampled Python programs on problems "
        "harder than MBPP's."
    ),
)
