"""GSM8K (Cobbe et al. 2021, 2110.14168): grade-school math word problems, scored on the gold solution."""

import re
from typing import Any

from flock.eval.tasks.base import Choice, Dataset, Fewshot, GoldOnlyTask, MCDoc
from flock.eval.tasks.shots.gsm8k import GSM8K_SHOTS


def gsm8k_doc(row: dict[str, Any]) -> MCDoc:
    """A GSM8K row as a gold-only doc in OLMES's format: `Question: <question>\\nAnswer:`, then the gold solution rewritten as plain sentences ending `So the answer is <answer>.`"""
    context = f"Question: {row['question']}\nAnswer:"
    # OLMES's written-out examples carry their short answer; a dataset row ends `#### <answer>`.
    if "short_answer" in row:
        short_answer = row["short_answer"]
    else:
        short_answer = row["answer"].split("####")[-1].strip()

    # OLMES's `normalize_answer_str` (`oe_eval/tasks/oe_eval_tasks/gsm8k.py`): drop the
    # calculator marks `<<48/2=24>>` and the `#### <answer>` line, capitalize, end on a period,
    # then state the answer.
    solution = re.sub(r"<<.*?>>", "", row["answer"])
    solution = re.sub(r"\s+", " ", solution).strip()
    solution = solution.split("####")[0]
    solution = (solution[:1].capitalize() + solution[1:]).strip()
    if not solution.endswith("."):
        solution += "."
    solution += f" So the answer is {short_answer}."

    # Then one space on each side of every operator, and each double space made single once:
    # its `add_spaces_around_operators_no_regex`, quirks included (`-5` becomes `- 5`).
    spaced: list[str] = []
    for char in solution:
        if char in "+-*/=":
            if spaced and spaced[-1] != " ":
                spaced.append(" ")
            spaced += [char, " "]
        else:
            spaced.append(char)
    solution = "".join(spaced).replace("  ", " ")

    return MCDoc(
        id=str(row["index"]),
        # The solution starts with a letter after `strip`, so OLMES always adds the space.
        choices=(Choice(context, " " + solution),),
        gold=0,
        # Examples show the answer as the row gives it, as OLMES's `doc_to_target` does.
        example=f"{context} {row['answer']}",
    )


# OLMES scores no GSM8K task by bits per byte; its `gsm8k::olmes` with `compute_gold_bpb` does
# (`oe_eval/tasks/base_task.py`), as Base Easy scores Minerva MATH's gold solutions (2512.13961,
# p.12). The 8 examples are `gsm8k::olmes`'s, which OLMo 3 Base Main also shows (Table 46).
GSM8K_BPB = GoldOnlyTask(
    name="gsm8k_bpb",
    dataset=Dataset(
        repo="openai/gsm8k",
        revision="740312add88f781978c0658806c59bc2815b9866",
        subset="main",
        split="test",
        row_index=True,
    ),
    to_doc=gsm8k_doc,
    fewshot=Fewshot(rows=GSM8K_SHOTS),
)
