"""DeepMind Mathematics (Saxton et al. 2019, 1904.01557): 56 kinds of school math question, from arithmetic to calculus, scored on the answer the model writes."""

import ast
import math
import random
import re
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, Fewshot, MCDoc
from flock.eval.tasks.generative import GenerativeTask, Grade, time_limit
from flock.eval.tasks.shots.deepmind_math import DEEPMIND_MATH_SHOTS
from flock.eval.tasks.suite import Suite


def deepmind_math_doc(row: dict[str, Any]) -> MCDoc:
    """A DeepMind Mathematics row as a generative doc in OLMES's plain format, `Problem:\\n<question>\\n\\nAnswer:`, with its answer as the reference."""
    # The rows keep the `b'...\\n'` their conversion from bytes left, which OLMES strips. It
    # strips only that quote style, so `algebra__sequence_nth_term`'s questions, which hold an
    # apostrophe and are written `b"...\\n"`, are shown so there, and here.
    question = re.sub(r"\\n'$", "", re.sub("^b'", "", row["question"]))
    answer = re.sub(r"\\n'$", "", re.sub("^b'", "", row["answer"]))
    context = f"Problem:\n{question}\n\nAnswer:"
    return MCDoc(
        id=str(row["index"]),
        choices=(Choice(context, answer),),
        gold=0,
        example=f"{context} {answer}",
    )


def equal_by_sympy(answer: str, prediction: str) -> bool:
    """
    Whether sympy finds two answers equal, as OLMES's `check_equal` decides: both parse as Python expressions, and where both are expressions they have the same symbols, agree at one random point and sympy's `equals` holds, or else they are equal as parsed. `False` if anything fails or takes over 5 seconds.

    sympy's `parse_expr` evaluates its input as Python, so a prediction is parsed only if it is plainly math: digits, operators, brackets, commas, spaces, names of one letter and `sqrt`, with no power of a power, no integer over 100 digits, and powers whose integers stay small enough to compute in memory. OLMES parses whatever the model wrote.
    """
    # ASCII only: Python reads some other letters as ASCII ones, so a full-width `ｅｘｅｃ` is `exec`.
    if re.search(r"[^0-9A-Za-z \t\n+\-*/().,]", prediction):
        return False
    # Parsed without evaluating it first: a power such as `9**9**9` would take all memory, and the
    # alarm can't stop integer arithmetic. Each power costs about its exponent times its base's
    # digits; the references' largest is `x**26970`.
    try:
        tree = ast.parse(prediction.strip(), mode="eval")
    except SyntaxError:
        return False
    # A list of answers (`-2, 10`) is a tuple at the top only: `(1,)*10**9` would be a long one.
    body = tree.body.elts if isinstance(tree.body, ast.Tuple) else [tree.body]
    if any(isinstance(n, ast.Tuple) for item in body for n in ast.walk(item)):
        return False
    plain = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Call, ast.Tuple)
    plain_ops = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Load)
    digits = 0
    for node in ast.walk(tree):
        if not isinstance(node, (*plain, *plain_ops)):
            return False
        # Names of one letter and `sqrt`, read off the tree, so `1e3` is a number. The only call
        # is `sqrt` of one argument: a letter may name a sympy function, as `N` does.
        if isinstance(node, ast.Name) and len(node.id) > 1 and node.id != "sqrt":
            return False
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name)
            or node.func.id != "sqrt"
            or len(node.args) != 1
            or node.keywords
        ):
            return False
        # Integers of up to 100 digits and finite decimals only: `2j` is complex and `1e999`
        # infinite to Python.
        if isinstance(node, ast.Constant):
            value = node.value
            # Compared as a number: a long hexadecimal literal has no decimal text.
            if type(value) is int and abs(value) >= 10**100:
                return False
            if type(value) is not int and (type(value) is not float or not math.isfinite(value)):
                return False
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            # No power within a power. An exponent is a name or a number, signed or over a
            # positive whole denominator, as every reference's is (`x**2`, `w**(-23)`,
            # `k**(-458/315)`), so its numerator bounds its value.
            inner = [*ast.walk(node.left), *ast.walk(node.right)]
            if any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow) for n in inner):
                return False
            exponent = node.right
            if isinstance(exponent, ast.UnaryOp):
                exponent = exponent.operand
            if isinstance(exponent, ast.BinOp) and isinstance(exponent.op, ast.Div):
                denominator = exponent.right
                if not (
                    isinstance(denominator, ast.Constant)
                    and type(denominator.value) is int
                    and denominator.value >= 1
                ):
                    return False
                exponent = exponent.left
            if isinstance(exponent, ast.UnaryOp):
                exponent = exponent.operand
            value = exponent.value if isinstance(exponent, ast.Constant) else None
            if type(value) is int or (type(value) is float and math.isfinite(value)):
                power = abs(int(value))
            elif isinstance(exponent, ast.Name):
                power = 0
            else:
                return False
            base = max(
                (len(str(n.value)) for n in ast.walk(node.left) if isinstance(n, ast.Constant)),
                default=1,
            )
            digits += power * base
    if digits > 1_000_000:
        return False

    # Imported here: only DeepMind Mathematics and Minerva grading need sympy.
    import sympy

    with time_limit(5):
        try:
            expected, given = sympy.parse_expr(answer), sympy.parse_expr(prediction)
            if not isinstance(expected, sympy.Expr) or not isinstance(given, sympy.Expr):
                return bool(expected == given)
            if expected.free_symbols != given.free_symbols:
                return False
            # OLMES draws the point from numpy's unseeded generator; ours is seeded, so a grade
            # repeats. Then numpy's `allclose` tolerances, which a NaN fails.
            point = random.Random(0)
            expected_at, given_at = expected, given
            for symbol in expected.free_symbols:
                value = sympy.Float(point.random())
                expected_at = expected_at.subs(symbol, value)
                given_at = given_at.subs(symbol, value)
            expected_value, given_value = float(expected_at), float(given_at)
            if not abs(expected_value - given_value) <= 1e-8 + 1e-5 * abs(given_value):
                return False
            return bool(expected.equals(given))
        # Anything else sympy raises on a model's answer is a wrong answer, as there.
        except Exception:  # noqa: BLE001
            return False


def deepmind_math_grade(text: str, references: tuple[str, ...]) -> Grade:
    """Whether the answer a solution gives equals the doc's, as OLMES's `process_results` of `deepmind_math::olmo3:heldout` decides: the answer after the last `Therefore, the final answer is`, or else the whole text, cleaned, equal to the reference ignoring case, as a yes or no for a true or false, or by [`equal_by_sympy`]."""
    stated = re.findall(r"(?i)Therefore, the final answer is (.*?)\. I hope it is correct.", text)
    answer = stated[-1] if stated else text

    # OLMES's `clean_prediction`: no sign-off, no special tokens, no trailing period, and no
    # delimiters around the whole answer.
    # OLMES's `re.sub(r"\s*\.?\s*I hope it is correct.*", "", ...)` without its backtracking,
    # which is cubic over a long run of spaces: each sign-off goes to the end of its line, with
    # the spaces, period and spaces before it.
    kept, rest = "", answer
    while "I hope it is correct" in rest:
        at = rest.index("I hope it is correct")
        kept += rest[:at].rstrip().removesuffix(".").rstrip()
        end = rest.find("\n", at)
        rest = rest[end:] if end >= 0 else ""
    answer = kept + rest
    # As patterns, as there: `|` in `<|eot_id|>` makes it remove every `<` and `>`.
    for token in "<end_of_turn>", "<|eot_id|>", "<s>", "</s>":
        answer = re.sub(token, "", answer).strip()
    answer = re.sub(r"\.\s*$", "", answer).strip()
    for left, right in ("$", "$"), ("\\(", "\\)"), ("**", "**"), ("***", "***"), ("\\[", "\\]"):
        answer = re.sub(f"^{re.escape(left)}(.*){re.escape(right)}$", "\\1", answer).strip()

    reference = references[0]
    if answer.lower() == reference.lower():
        right = True
    elif reference.lower() in ("true", "false"):
        yes_no = {"yes": "true", "no": "false"}.get(answer.lower(), answer.lower())
        right = yes_no == reference.lower()
    else:
        right = equal_by_sympy(reference, answer)
    return Grade(answer, float(right))


# OLMES's `deepmind_math_<category>::olmo3:heldout`, one of OLMo 3's 4 held-out benchmarks
# (2512.13961), without its chat format, which needs a chat template base models lack: 5
# examples, one sample at temperature 0.6 and top-p 0.6, up to 2,048 tokens, stopping at a new
# turn. Scored on OLMES's sample of 100 test rows per category; exact match over one sample is
# the pass@1 here.
DEEPMIND_MATH_TASKS = tuple(
    GenerativeTask(
        name=f"deepmind_math_{category}",
        dataset=Dataset(
            repo="cerulean-works/deepmind-math-sample100",
            revision="b5d7a18b1bd8d466d1b696626567d5f2a081a6b6",
            subset=category,
            split="test",
            row_index=True,
            private=True,
        ),
        to_doc=deepmind_math_doc,
        fewshot=Fewshot(rows=DEEPMIND_MATH_SHOTS[category]),
        sampling=Sampling(
            max_new_tokens=2048,
            stops=("Problem:", "Answer:", "Question:", "</s>", "<|eot_id|>"),
            temperature=0.6,
            top_p=0.6,
        ),
        samples=1,
        grade=deepmind_math_grade,
        about=(
            f"Math: DeepMind Mathematics' {category} questions, in English, graded on a sampled "
            "answer."
        ),
    )
    for category in DEEPMIND_MATH_SHOTS
)

# OLMES's `deepmind_math::olmo3:heldout`, the micro average over categories.
DEEPMIND_MATH = Suite(
    "heldout:deepmind_math",
    DEEPMIND_MATH_TASKS,
    micro=True,
    about=(
        "DeepMind Mathematics: OLMo 3's held-out math check, the pass rate of sampled answers to "
        "school math questions over all categories."
    ),
)
