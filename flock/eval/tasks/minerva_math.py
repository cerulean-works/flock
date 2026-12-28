"""Minerva MATH (Hendrycks et al. 2021, 2103.03874; Lewkowycz et al. 2022, 2206.14858): competition math problems in 7 subjects, scored on the gold solution or on solutions the model writes."""

import re
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, Fewshot, GoldOnlyTask, MCDoc, RowFields
from flock.eval.tasks.generative import GenerativeTask, Grade, time_limit
from flock.eval.tasks.shots.minerva_math import MINERVA_MATH_SHOTS
from flock.eval.tasks.suite import Suite

SUBJECTS = (
    "algebra",
    "counting_and_probability",
    "geometry",
    "intermediate_algebra",
    "number_theory",
    "prealgebra",
    "precalculus",
)


def minerva_doc(row: dict[str, Any]) -> MCDoc:
    """A MATH row as a gold-only doc in OLMES's Minerva format: `Problem:\\n<problem>\\n\\nSolution:`, then the solution."""
    context = f"Problem:\n{row['problem']}\n\nSolution:"
    solution = row["solution"]
    # OLMES scores the solution with a leading space unless it starts with one or a newline
    # (`construct_basic_generation_requests`). Its examples always get one (`doc_to_target`),
    # which is the same text: the 4 examples start with a letter.
    if not solution.startswith((" ", "\n")):
        solution = " " + solution

    return MCDoc(id=str(row["index"]), choices=(Choice(context, solution),), gold=0)


# One task per subject, as OLMES's `minerva_math_<subject>:bpb::olmes`, whose primary metric is
# the gold solution's `bits_per_byte_corr`.
MINERVA_MATH_TASKS = tuple(
    GoldOnlyTask(
        name=f"minerva_math_{subject}",
        dataset=Dataset(
            repo="EleutherAI/hendrycks_math",
            revision="21a5633873b6a120296cce3e2df9d5550074f4a3",
            subset=subject,
            split="test",
            row_index=True,
        ),
        to_doc=minerva_doc,
        fewshot=Fewshot(rows=MINERVA_MATH_SHOTS),
        # The subject as the dataset names it, and the problem's difficulty, "Level 1" to
        # "Level 5", for slicing by it.
        row_fields=RowFields(subject="type", meta=("level",)),
        about=(
            f"Math: MATH's competition problems in {subject.replace('_', ' ')}, in English, read "
            "by bits per byte of the gold worked solution."
        ),
    )
    for subject in SUBJECTS
)


def last_boxed(text: str) -> str | None:
    """The last `\\boxed{...}` (or `\\fbox{...}`) in `text` with its braces balanced, or a `\\boxed <answer>` up to the next `$`, as lm-evaluation-harness's `last_boxed_only_string` finds it (`lm_eval/tasks/minerva_math/utils.py`, v0.4.3); `None` if there is none."""
    if "\\boxed " in text:
        return "\\boxed " + text.split("\\boxed ")[-1].split("$")[0]
    start = text.rfind("\\boxed")
    if start < 0:
        start = text.rfind("\\fbox")
        if start < 0:
            return None

    depth = 0
    for end in range(start, len(text)):
        if text[end] == "{":
            depth += 1
        if text[end] == "}":
            depth -= 1
            if depth == 0:
                return text[start : end + 1]
    return None


def unboxed(boxed: str) -> str | None:
    """What a `\\boxed` answer from [`last_boxed`] holds, as its `remove_boxed` reads it; `None` where that asserts (an `\\fbox`, or a brace left open)."""
    if "\\boxed " in boxed:
        return boxed[len("\\boxed ") :] if boxed.startswith("\\boxed ") else None
    if boxed.startswith("\\boxed{") and boxed.endswith("}"):
        return boxed[len("\\boxed{") : -1]
    return None


# Minerva's normalization, "copied character for character from appendix D of Lewkowycz et al.
# (2022)" by lm-evaluation-harness (`normalize_final_answer`): these replacements in order,
# then these expressions removed.
SUBSTITUTIONS = (
    ("an ", ""),
    ("a ", ""),
    (".$", "$"),
    ("\\$", ""),
    ("\\ ", ""),
    (" ", ""),
    ("mbox", "text"),
    (",\\text{and}", ","),
    ("\\text{and}", ","),
    ("\\text{m}", "\\text{}"),
)
REMOVED_EXPRESSIONS = (
    "square",
    "ways",
    "integers",
    "dollars",
    "mph",
    "inches",
    "ft",
    "hours",
    "km",
    "units",
    "\\ldots",
    "sue",
    "points",
    "feet",
    "minutes",
    "digits",
    "cents",
    "degrees",
    "cm",
    "gm",
    "pounds",
    "meters",
    "meals",
    "edges",
    "students",
    "childrentickets",
    "multiples",
    "\\text{s}",
    "\\text{.}",
    "\\text{\ns}",
    "\\text{}^2",
    "\\text{}^3",
    "\\text{\n}",
    "\\text{}",
    "\\mathrm{th}",
    "^\\circ",
    "^{\\circ}",
    "\\;",
    ",\\!",
    "{,}",
    '"',
    "\\dots",
)


def normalize_final_answer(answer: str) -> str:
    """A final answer in Minerva's normal form (lm-evaluation-harness's `normalize_final_answer`): the part after the last `=`, units and spacing dropped, the content of `$...$`, `\\text`, `\\textbf`, `\\overline` and `\\boxed` kept, shorthand `\\frac12` and `\\sqrt2` braced, and thousands separators dropped from an integer."""
    answer = answer.split("=")[-1]
    for before, after in SUBSTITUTIONS:
        answer = answer.replace(before, after)
    for expression in REMOVED_EXPRESSIONS:
        answer = answer.replace(expression, "")

    answer = re.sub(r"(.*?)(\$)(.*?)(\$)(.*)", "$\\3$", answer)
    answer = re.sub(r"(\\text\{)(.*?)(\})", "\\2", answer)
    answer = re.sub(r"(\\textbf\{)(.*?)(\})", "\\2", answer)
    answer = re.sub(r"(\\overline\{)(.*?)(\})", "\\2", answer)
    answer = re.sub(r"(\\boxed\{)(.*)(\})", "\\2", answer)
    answer = re.sub(r"(frac)([^{])(.)", "frac{\\2}{\\3}", answer)
    answer = re.sub(r"(sqrt)([^{])", "sqrt{\\2}", answer)
    answer = answer.replace("$", "")
    if answer.replace(",", "").isdigit():
        answer = answer.replace(",", "")
    return answer


def equal_by_sympy(a: str, b: str) -> bool:
    """Whether two normalized answers parse as LaTeX to expressions whose difference sympy simplifies to 0, as lm-evaluation-harness's Minerva `is_equiv` decides: within 5 seconds, and `False` if either doesn't parse or anything fails."""
    # Imported here: only Minerva grading needs sympy's LaTeX parser and its ANTLR runtime.
    import sympy
    from sympy.parsing.latex import parse_latex

    with time_limit(5):
        try:
            return sympy.simplify(parse_latex(a) - parse_latex(b)) == 0
        # A missing or wrong ANTLR runtime would otherwise grade every answer wrong.
        except ImportError:
            raise
        # Anything else sympy raises on a model's answer is a wrong answer, as there.
        except Exception:  # noqa: BLE001
            return False


def equal_as_strings(a: str, b: str) -> bool:
    """Whether two answers are equal after Hendrycks et al.'s `strip_string` (lm-evaluation-harness's `hendrycks_math` `is_equiv`), or equal as given where that fails."""

    def strip(answer: str) -> str:
        answer = answer.replace("\n", "").replace("\\!", "").replace("\\\\", "\\")
        answer = answer.replace("tfrac", "frac").replace("dfrac", "frac")
        answer = answer.replace("\\left", "").replace("\\right", "")
        answer = answer.replace("^{\\circ}", "").replace("^\\circ", "").replace("\\$", "")
        # Units on the right: `\\text{ ` only ever opens them, and twice is refused.
        if "\\text{ " in answer:
            units = answer.split("\\text{ ")
            if len(units) != 2:
                raise ValueError(answer)
            answer = units[0]
        answer = answer.replace("\\%", "").replace(" .", " 0.").replace("{.", "{0.")
        if not answer:
            return answer
        if answer[0] == ".":
            answer = "0" + answer
        # `k = 3` reads as `3`.
        if len(answer.split("=")) == 2 and len(answer.split("=")[0]) <= 2:
            answer = answer.split("=")[1]

        # `\\sqrt3` reads as `\\sqrt{3}`; a `\\sqrt` at the very end fails, as there.
        parts = answer.split("\\sqrt")
        answer = parts[0] + "".join(
            "\\sqrt" + part if part[0] == "{" else "\\sqrt{" + part[0] + "}" + part[1:]
            for part in parts[1:]
        )
        answer = answer.replace(" ", "")

        # `\\frac12` and `\\frac1b` read as `\\frac{1}{2}`, `\\frac{1}{b}`; `\\frac1{2}` as
        # `\\frac{1}{2}`. A `\\frac` with one character or none after it leaves the string as is.
        parts = answer.split("\\frac")
        fixed = parts[0]
        for part in parts[1:]:
            if part[0] == "{":
                fixed += "\\frac" + part
            elif len(part) < 2:
                fixed = answer
                break
            elif part[1] != "{":
                fixed += "\\frac{" + part[0] + "}{" + part[1] + "}" + part[2:]
            else:
                fixed += "\\frac{" + part[0] + "}" + part[1:]
        answer = fixed

        if answer == "0.5":
            answer = "\\frac{1}{2}"
        # `a/b` of two integers written plainly reads as `\\frac{a}{b}`; `int` raises otherwise.
        if len(answer.split("/")) == 2:
            numerator, denominator = (int(part) for part in answer.split("/"))
            if answer == f"{numerator}/{denominator}":
                answer = f"\\frac{{{numerator}}}{{{denominator}}}"
        return answer

    # What `strip` can raise: `int` on a non-integer part, and a `\\sqrt` or `\\frac` at the end.
    try:
        return strip(a) == strip(b)
    except ValueError, IndexError:
        return a == b


def minerva_grade(text: str, references: tuple[str, ...]) -> Grade:
    """
    Whether a solution's answer equals the doc's, as OLMES's `minerva_math::olmes:n4:v2` passes a sample (`process_results` and `PassAtK` in `oe_eval`): exact match or its flexible match, whichever is higher.

    The answers read from the solution are, in order: the one after `Final Answer: The final answer is`, the last `\\boxed` one, or if neither is there the text between the last two `$`, or else the whole text, each in Minerva's normal form. One passes if sympy finds it equal to the reference or it equals the reference after Hendrycks et al.'s `strip_string`.
    """
    reference = references[0]
    answers = []
    # `get_unnormalized_answer`, whose `.` before `I hope` matches any character.
    stated = re.search(
        r"Final Answer: The final answer is(.*?). I hope it is correct.",
        text + "I hope it is correct.",
    )
    if stated:
        answers.append(normalize_final_answer(stated.group(1).strip()))
    boxed = last_boxed(text)
    if boxed is not None and (inner := unboxed(boxed)) is not None:
        answers.append(normalize_final_answer(inner))
    if not answers:
        dollars = [match.start() for match in re.finditer(r"\$", text)]
        if len(dollars) > 1:
            answers.append(normalize_final_answer(text[dollars[-2] + 1 : dollars[-1]]))
    if not answers:
        answers.append(normalize_final_answer(text))

    # Exact match compares only the stated answer, which is the first one here when there is one.
    # OLMES also compares `[invalidanswer]` when there isn't, which sympy parses as a product of
    # letters that no MATH answer simplifies to, so that comparison is left out.
    right = any(equal_as_strings(a, reference) or equal_by_sympy(a, reference) for a in answers)
    return Grade(answers[0], float(right))


def minerva_generation_doc(row: dict[str, Any]) -> MCDoc:
    """A MATH row as a generative doc: `minerva_doc`'s prompt and few-shot text, and the answer in the gold solution's last `\\boxed`, in Minerva's normal form, as OLMES's `_process_doc` reads it."""
    doc = minerva_doc(row)
    # Every MATH solution boxes its answer, as do the written-out examples.
    boxed = last_boxed(row["solution"])
    inner = unboxed(boxed) if boxed is not None else None
    if inner is None:
        raise ValueError(f"doc {doc.id}: the solution boxes no answer")
    return MCDoc(
        id=doc.id,
        choices=(Choice(doc.choices[0].context, normalize_final_answer(inner)),),
        gold=0,
        example=doc.example_text,
    )


# OLMES's `minerva_math_<subject>::olmes:n4:v2` (`oe_eval/configs/tasks.py` at f122a7b), the
# setting of OLMo 3 Base Main (2512.13961, Table 46, "1, 4 (4)"): the same 4 examples, 4 samples
# at temperature 0.6 and top-p 0.6, up to 1024 tokens, stopping at `Problem:` or a blank line.
MINERVA_MATH_GENERATION_TASKS = tuple(
    GenerativeTask(
        name=f"{task.name}_gen",
        dataset=task.dataset,
        to_doc=minerva_generation_doc,
        fewshot=task.fewshot,
        row_fields=task.row_fields,
        sampling=Sampling(
            max_new_tokens=1024, stops=("Problem:", "\n\n"), temperature=0.6, top_p=0.6
        ),
        samples=4,
        grade=minerva_grade,
        about=(
            f"Math: MATH's competition problems in {task.name.removeprefix('minerva_math_').replace('_', ' ')}, in "
            "English, with sampled solutions graded on their final answer as in Minerva."
        ),
    )
    for task in MINERVA_MATH_TASKS
)

# OLMES's `minerva_math::olmes:n4:v2`, the unweighted mean over the 7 subjects.
MINERVA_MATH_GENERATION = Suite(
    "minerva_math_gen",
    MINERVA_MATH_GENERATION_TASKS,
    about=(
        "Math: MATH's competition problems solved by the model, averaged over subjects, as OLMo "
        "3's Base Main suite compares models that can already solve some."
    ),
)
