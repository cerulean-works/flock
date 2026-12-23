"""GSM8K (Cobbe et al. 2021, 2110.14168): grade-school math word problems, scored on the gold solution or on solutions the model writes."""

import re
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, Fewshot, GoldOnlyTask, MCDoc
from flock.eval.tasks.generative import GenerativeTask, Grade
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
    about=(
        "Math: GSM8K's grade-school math word problems, in English, read by bits per byte of the "
        "gold worked solution."
    ),
)


def gsm8k_answer(text: str) -> str:
    """The number a GSM8K solution gives, as OLMES's `gsm8k::olmo3:n8:v2` compares it: the last number in the text (the whole text if it has none), then normalized as its exact match normalizes both sides."""
    # OLMES's `_extract_answer` and `_clean_short_answer` (`oe_eval/tasks/oe_eval_tasks/gsm8k.py`),
    # which read the model's text and the dataset's answer alike: thousands separators go, and the
    # last number is the answer. OLMES's `[-+]?\d*\.\d+|\d+` drops the sign of an integer, so
    # `-3` and `3` match. Ours keeps an integer's minus sign, as olmes issue 61 proposes, and
    # matches as OLMES's does otherwise, so `+3` still reads `3`. Two test answers are negative.
    text = re.sub(r"(\d),(\d)", r"\1\2", text)
    numbers = re.findall(r"[-+]?\d*\.\d+|-?\d+", text)
    answer = numbers[-1] if numbers else text

    # Then its `regexes_to_ignore` in order, and `ignore_case` (`exact_match_hf_evaluate`).
    for pattern in (",", r"\$", r"(?s).*#### ", r"\.$"):
        answer = re.sub(pattern, "", answer)
    return answer.lower()


def gsm8k_grade(text: str, references: tuple[str, ...]) -> Grade:
    """Whether the number a GSM8K solution gives, as [`gsm8k_answer`] reads it, is the doc's answer."""
    answer = gsm8k_answer(text)
    return Grade(answer, float(answer in references))


def gsm8k_generation_doc(row: dict[str, Any]) -> MCDoc:
    """A GSM8K row as a generative doc: `gsm8k_doc`'s prompt and few-shot text, and the row's answer as [`gsm8k_answer`] reads it."""
    doc = gsm8k_doc(row)
    # As `gsm8k_doc` reads it: OLMES's written-out examples carry their short answer.
    if "short_answer" in row:
        short_answer = row["short_answer"]
    else:
        short_answer = row["answer"].split("####")[-1].strip()

    return MCDoc(
        id=doc.id,
        choices=(Choice(doc.choices[0].context, gsm8k_answer(short_answer)),),
        gold=0,
        example=doc.example,
    )


# OLMES's `gsm8k::olmo3:n8:v2` (`oe_eval/configs/tasks.py` at f122a7b), the setting of OLMo 3 Base
# Main (2512.13961, Table 46): `gsm8k_doc`'s 8 examples, 8 samples at temperature 0.6 and top-p
# 0.6, up to 512 tokens, stopping at a blank line. The blank-line stop cuts solutions written in
# paragraphs, and is kept because it moves scores (olmo-eval PR 531).
GSM8K = GenerativeTask(
    name="gsm8k",
    dataset=GSM8K_BPB.dataset,
    to_doc=gsm8k_generation_doc,
    fewshot=Fewshot(rows=GSM8K_SHOTS),
    sampling=Sampling(
        max_new_tokens=512,
        stops=("Question:", "</s>", "<|im_end|>", "\n\n"),
        temperature=0.6,
        top_p=0.6,
    ),
    samples=8,
    grade=gsm8k_grade,
    about=(
        "Math: GSM8K's grade-school math word problems, in English, with sampled solutions graded "
        "on their final number, as OLMo 3's Base Main suite scores it."
    ),
)
