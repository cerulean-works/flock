import pytest

from flock.eval.tasks import SUITES, TASKS
from flock.eval.tasks.minerva_math import (
    MINERVA_MATH_GENERATION_TASKS,
    equal_as_strings,
    equal_by_sympy,
    last_boxed,
    minerva_generation_doc,
    minerva_grade,
    normalize_final_answer,
    unboxed,
)


@pytest.mark.parametrize(
    ("text", "boxed", "inner"),
    [
        ("so $\\boxed{\\frac{1}{2}}$.", "\\boxed{\\frac{1}{2}}", "\\frac{1}{2}"),
        # The last one, braces balanced.
        ("\\boxed{1} then \\boxed{{a}b}", "\\boxed{{a}b}", "{a}b"),
        # `\boxed ` with a space runs to the next `$`.
        ("is $\\boxed 5$ done", "\\boxed 5", "5"),
        # An `\fbox` is found but not unboxed, as `remove_boxed` asserts on it.
        ("\\fbox{3}", "\\fbox{3}", None),
        ("\\boxed{open", None, None),
        ("no box", None, None),
    ],
)
def test_last_boxed_finds_the_last_balanced_box(
    text: str, boxed: str | None, inner: str | None
) -> None:
    assert last_boxed(text) == boxed
    assert (unboxed(boxed) if boxed is not None else None) == inner


@pytest.mark.parametrize(
    ("answer", "normal"),
    [
        ("x = \\frac12", "\\frac{1}{2}"),
        ("1,000", "1000"),
        ("5 \\text{ inches}", "5"),
        ("$\\textbf{42}$", "42"),
        ("\\sqrt2", "\\sqrt{2}"),
        ("90^\\circ", "90"),
    ],
)
def test_normalize_final_answer_follows_minerva(answer: str, normal: str) -> None:
    assert normalize_final_answer(answer) == normal


@pytest.mark.parametrize(
    ("a", "b", "equal"),
    [
        ("0.5", "\\frac{1}{2}", True),
        ("\\dfrac{3}{4}", "\\frac34", True),
        ("3/4", "\\frac{3}{4}", True),
        ("k=7", "7", True),
        # `int` fails on a non-integer part, so the answers compare as given.
        ("a/b", "a/b", True),
        ("a/b", "\\frac{a}{b}", False),
        # A `\sqrt` at the end fails too.
        ("2\\sqrt", "2\\sqrt", True),
    ],
)
def test_equal_as_strings_follows_hendrycks_strip_string(a: str, b: str, equal: bool) -> None:
    assert equal_as_strings(a, b) is equal


@pytest.mark.parametrize(
    ("a", "b", "equal"),
    [
        ("\\frac{1}{2}", "0.5", True),
        ("2+2", "4", True),
        ("2", "3", False),
        # A parse error is a wrong answer.
        ("\\frac{", "1", False),
    ],
)
def test_equal_by_sympy_compares_parsed_latex(a: str, b: str, equal: bool) -> None:
    assert equal_by_sympy(a, b) is equal


@pytest.mark.parametrize(
    ("text", "reference", "answer", "right"),
    [
        (" So $x=3$.\nFinal Answer: The final answer is $3$. I hope it is correct.", "3", "3", 1),
        (" Hence $\\boxed{\\dfrac{1}{2}}$.", "\\frac{1}{2}", "\\dfrac{1}{2}", 1),
        # No stated or boxed answer: the text between the last two `$`.
        (" It is $4$ or $7$", "7", "7", 1),
        # Nothing to read: the whole text.
        (" 12", "12", "12", 1),
        (" Final Answer: The final answer is 5. I hope it is correct.", "6", "5", 0),
        # The flexible match reads the box when the stated answer is wrong.
        (
            " $\\boxed{6}$\nFinal Answer: The final answer is $5$. I hope it is correct.",
            "6",
            "5",
            1,
        ),
    ],
)
def test_minerva_grade_passes_a_stated_boxed_or_dollar_answer(
    text: str, reference: str, answer: str, right: int
) -> None:
    grade = minerva_grade(text, (reference,))
    assert grade.answer == answer
    assert grade.score == right


def test_minerva_generation_doc_keeps_the_prompt_and_reads_the_boxed_answer() -> None:
    row = {"problem": "What is $1+1$?", "solution": "It is $\\boxed{2}$.", "index": 4}

    doc = minerva_generation_doc(row)

    assert doc.choices[0].context == "Problem:\nWhat is $1+1$?\n\nSolution:"
    assert doc.choices[0].continuation == "2"
    assert doc.example_text == "Problem:\nWhat is $1+1$?\n\nSolution: It is $\\boxed{2}$."
    with pytest.raises(ValueError, match="boxes no answer"):
        minerva_generation_doc({**row, "solution": "It is 2."})


def test_minerva_tasks_carry_olmes_n4_v2_settings() -> None:
    for task in MINERVA_MATH_GENERATION_TASKS:
        assert TASKS[task.name] is task
        assert task.samples == 4
        assert task.sampling.max_new_tokens == 1024
        assert task.sampling.stops == ("Problem:", "\n\n")
        assert (task.sampling.temperature, task.sampling.top_p) == (0.6, 0.6)
        assert task.reported_metrics == ("pass_at_1", "pass_at_1_stderr")
    assert len(SUITES["minerva_math_gen"].tasks) == 7
