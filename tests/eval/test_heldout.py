import dataclasses
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from flock.eval.execution import passes
from flock.eval.run import EvalConfig, evaluate, score_prepared, score_suites
from flock.eval.tasks import SUITES, TASKS, GenerativeTask, Suite
from flock.eval.tasks.bbh import BBH_TASKS, bbh_doc, bbh_grade
from flock.eval.tasks.deepmind_math import deepmind_math_doc, deepmind_math_grade, equal_by_sympy
from flock.eval.tasks.generated import GENERATED_EXACT_TASKS, generated_doc, generated_grade
from flock.eval.tasks.generative import time_limit
from flock.eval.tasks.lbpp import lbpp_doc
from flock.eval.tasks.mmlu_pro import MMLU_PRO_TASKS, mmlu_pro_doc
from flock.eval.tasks.shots.bbh import BBH_SHOTS
from tests.eval import toy
from tests.eval.toy import TASK, task_result


def test_a_grader_time_limit_raises_and_gives_the_alarm_back() -> None:
    previous = signal.getsignal(signal.SIGALRM)
    with pytest.raises(TimeoutError), time_limit(1):
        time.sleep(3)
    assert signal.getsignal(signal.SIGALRM) is previous
    assert signal.alarm(0) == 0

    # Off the main thread no alarm can be set, which fails loudly instead of grading wrong.
    with ThreadPoolExecutor(1) as pool, pytest.raises(ValueError):
        pool.submit(equal_by_sympy, "2*x", "x + x").result()


def test_a_program_passes_only_by_running_its_tests_to_the_end() -> None:
    assert passes("def double(x):\n    return 2 * x\nassert double(3) == 6")
    assert not passes("def double(x):\n    return 2 * x\nassert double(3) == 7")
    assert not passes("def double(x) return")  # A syntax error.

    # Leaving early fails, however the program leaves.
    assert not passes("import os\nos._exit(0)")
    assert not passes("import sys\nsys.exit(0)")
    assert not passes("while True:\n    pass", timeout=0.5)
    # Catching the alarm doesn't buy more time.
    caught = "import time\ntry:\n    time.sleep(5)\nexcept Exception:\n    pass"
    assert not passes(caught, timeout=0.5)
    # Printing in a loop holds no memory, and what a program writes needn't be text.
    assert passes("for _ in range(10**6):\n    print('x' * 1000)", timeout=30)
    assert passes("import os\nos.write(1, b'\\xff')\nos.write(2, b'\\xfe')")


def test_a_program_evaluates_its_annotations_where_they_stand_as_python_3_12_does() -> None:
    # OLMES runs Python 3.12, where an annotation naming nothing fails at its definition.
    assert not passes("def f(x: List[int]) -> int:\n    return 1\nassert f([]) == 1")
    assert not passes("class A:\n    def f(self) -> Dict:\n        return {}")
    assert not passes("if True:\n    def f() -> T:\n        pass")
    assert not passes("x: List = []")
    assert passes("x: type(x) = 1")  # The value comes first.
    assert passes("from typing import List\ndef f(x: List[int]) -> int:\n    return 1")
    assert passes("from __future__ import annotations\ndef f(x: List[int]) -> int:\n    return 1")
    # As in 3.12, a variable's annotation within a function is never evaluated.
    assert passes("def f():\n    x: List = []\n    return x\nassert f() == []")
    assert passes("def f[T](x: T) -> T:\n    return x\nassert f(1) == 1")


def test_a_program_runs_with_no_environment_and_destructive_calls_disabled() -> None:
    # No token of the parent reaches it, and it runs in an empty directory.
    assert passes("import os\nassert 'HF_TOKEN' not in os.environ and 'PATH' not in os.environ")
    assert passes("import os\nassert os.remove is None and os.system is None")
    # numpy and pandas load before the guard, as in OLMES's forked worker.
    assert passes("import numpy as np\nassert np.ones(2).sum() == 2")


def test_bbh_reads_the_answer_its_phrasings_reach_and_compares_it_loosely() -> None:
    def right(text: str, reference: str, subtask: str = "date_understanding") -> bool:
        return bbh_grade(text, (reference,), subtask).score == 1

    assert right("Some steps. So the answer is (B).", "(B)")
    # Case is ignored, and a letter without its parentheses is no answer.
    assert right("Some steps. So the answer is (b).", "(B)")
    assert not right("Some steps. So the answer is B.", "(B)")
    # The last match of the first phrasing that matches wins.
    assert right("The answer is (A). No: the answer is (C).", "(C)")
    assert not right("So the answer is (A).", "(B)")
    # Punctuation is ignored, but for Dyck words, whose answers are brackets.
    assert right("So the answer is True.", "True", "boolean_expressions")
    assert right("So the answer is ] ).", "] )", "dyck_languages")
    assert not right("So the answer is ] ).", "]", "dyck_languages")
    assert bbh_grade("I can't tell.", ("(A)",), "date_understanding").answer == ""


def test_bbh_examples_show_their_reasoning_and_docs_their_answer() -> None:
    shot = bbh_doc(BBH_SHOTS["boolean_expressions"][0])
    assert shot.example_text.startswith("Question: not ( ( not not True ) ) is\nAnswer: Let's")
    assert shot.example_text.endswith("So the answer is False.")
    assert shot.choices[0].continuation == "False"

    doc = bbh_doc({"input": "True and False is", "target": "False", "index": 4})
    assert (
        doc.choices[0].context == "Question: True and False is\nAnswer: Let's think step by step."
    )
    assert (doc.id, doc.choices[0].continuation) == ("4", "False")
    assert len(BBH_TASKS) == 27


def test_deepmind_math_strips_the_byte_wrapping_and_grades_by_value() -> None:
    doc = deepmind_math_doc({"question": "b'What is 2 + 3?\\n'", "answer": "b'5\\n'", "index": 0})
    assert doc.choices[0].context == "Problem:\nWhat is 2 + 3?\n\nAnswer:"
    assert doc.choices[0].continuation == "5"

    def right(text: str, reference: str) -> bool:
        return deepmind_math_grade(text, (reference,)).score == 1

    assert right(" 5\n\n", "5")
    assert right(" 2*x + 1.", "1 + 2*x")
    assert right(" 0.5", "1/2")
    assert right(" yes", "True")
    assert right(" -2, 10", "-2, 10")
    assert right("Therefore, the final answer is 7. I hope it is correct.", "7")
    assert right(" 7 .  I hope it is correct, and more.", "7")
    # A long run of spaces with no sign-off grades at once.
    assert not right(" " * 100_000 + "x", "7")
    assert not right(" 6", "5")
    assert not right(" x + 1", "y + 1")
    # OLMES strips `<|eot_id|>` as a pattern, which removes any `<` or `>`; kept as there.
    assert right(" >5", "5")


def test_deepmind_math_parses_only_plain_math() -> None:
    # sympy's parser evaluates its input as Python: anything but plain math is wrong unparsed.
    for text in ("__import__('os')", "exec(1)", "ｅｘｅｃ(1)", "x.func", "chr(53)"):
        assert deepmind_math_grade(" " + text, ("5",)).score == 0
    assert deepmind_math_grade(" 2*sqrt(2)", ("sqrt(8)",)).score == 1
    # A power of a power, or one too large to compute, is wrong unevaluated.
    for text in (
        "9**9**9",
        "(2**99)**99",
        "10**10000000",
        "2**(9*9*9*9*9*9*9*9*9*9)",
        "x**2j",
        "x**1e999",
        "(1,)*10**9",
        "1, (2,)*9",
        "9" * 400,
        "2**(9/(1/9))",
        "x**(1/y)",
        "2**1e999",
        "abs(5)",
        "N(1, 9)",
        "sqrt(4, 2)",
        "0x" + "f" * 4000,
    ):
        assert deepmind_math_grade(" " + text, ("5",)).score == 0
    assert deepmind_math_grade(" (x + 1)**2", ("x**2 + 2*x + 1",)).score == 1
    assert deepmind_math_grade(" 1e3", ("1000",)).score == 1


def test_lbpp_shows_one_test_and_runs_the_rest_after_the_setup() -> None:
    row = {
        "task_id": "lbpp/python/000",
        "instruction": "Write `double`.\n",
        "test_list": ["assert double(1) == 2", "assert double(2) == 4"],
        "test_setup": "from code import double\nimport math\n",
    }
    doc = lbpp_doc(row)
    context = doc.choices[0].context
    assert context.startswith("Please provide a self-contained Python script")
    assert "```\nWrite `double`.\nassert double(" in context
    assert context.endswith("```\nHere is the completed function:\n\n```python\n")
    # The setup's `from code import` goes; the rest runs after the program.
    assert (
        doc.choices[0].continuation == "import math\n\nassert double(1) == 2\nassert double(2) == 4"
    )
    assert lbpp_doc(row) == doc

    # A row with no setup and one test, as the canary row, has nothing left to run.
    canary = row | {"test_setup": "", "test_list": ["assert canary() == 'x'"]}
    assert lbpp_doc(canary).choices[0].continuation == "pass"


def test_mmlu_pro_lists_lettered_options_and_scores_the_letters() -> None:
    row = {"question_id": 7, "question": "2 + 2?", "options": ["3", "4", "5"], "answer_index": 1}
    doc = mmlu_pro_doc(row)
    assert doc.choices[0].context == "Question: 2 + 2?\n A. 3\n B. 4\n C. 5\nAnswer:"
    assert [choice.continuation for choice in doc.choices] == [" A", " B", " C"]
    assert (doc.id, doc.gold) == ("7", 1)
    # Each category is shown its own five validation rows.
    assert MMLU_PRO_TASKS[1].fewshot is not None
    assert MMLU_PRO_TASKS[1].fewshot.ids == ("5", "6", "7", "8", "9")


def test_a_micro_suite_weighs_its_tasks_by_their_docs() -> None:
    first, second = TASK, dataclasses.replace(TASK, name="toy-2")
    metrics = {"toy": {"acc_per_char": 1.0}, "toy-2": {"acc_per_char": 0.0}}
    num_docs = {"toy": 3, "toy-2": 1}

    assert Suite("macro", (first, second)).score(metrics, num_docs) == 0.5
    assert Suite("micro", (first, second), micro=True).score(metrics, num_docs) == 0.75
    with pytest.raises(ValueError, match="weighs its tasks by num_docs"):
        Suite("micro", (first, second), micro=True).score(metrics)
    with pytest.raises(ValueError, match="holds only tasks"):
        Suite("outer", (Suite("inner", (first,)),), micro=True)

    # `micro` is in the suite hash only where it is set, so earlier suites keep theirs.
    results = [
        task_result("toy", {"acc_per_char": 1.0}),
        task_result("toy-2", {"acc_per_char": 0.0}),
    ]
    macro, micro = score_suites(
        [Suite("s", (first, second)), Suite("t", (first, second), micro=True)], results
    )
    assert macro.score == micro.score == 0.5  # Both tasks scored 2 docs.
    unchanged = score_suites([Suite("t", (first, second))], results)[0]
    assert unchanged.suite_hash != micro.suite_hash


def test_the_held_out_suite_groups_the_four_and_the_cap_papers_and_has_no_score() -> None:
    heldout = SUITES["heldout"]
    assert not heldout.scored
    assert [member.name for member in heldout.members] == [
        "heldout:bbh",
        "heldout:mmlu_pro",
        "heldout:deepmind_math",
        "heldout:lbpp",
        "heldout:cap",
    ]
    assert len(heldout.tasks) == 27 + 14 + 56 + 1 + 5
    assert all(SUITES[name].micro for name in ("heldout:bbh", "heldout:mmlu_pro"))


def test_a_run_scores_a_task_that_runs_code_only_when_asked() -> None:
    # Refused before any model loads, whichever name reaches the task.
    for config in (
        EvalConfig(model="none@0", suites=("heldout",)),
        EvalConfig(model="none@0", tasks=("lbpp",)),
    ):
        with pytest.raises(ValueError, match="run_code"):
            evaluate(config)
    # Any other route to its grader needs the same word.
    code_task = next(task for task in toy.PROMPT_PATHS if task.name == "toy:generative_code")
    with pytest.raises(ValueError, match="run_code"):
        score_prepared(None, SimpleNamespace(task=code_task))  # ty: ignore[invalid-argument-type]
    lbpp = TASKS["lbpp"]
    assert isinstance(lbpp, GenerativeTask) and lbpp.runs_code
    assert not any(
        task.runs_code
        for task in TASKS.values()
        if isinstance(task, GenerativeTask) and task.name != "lbpp"
    )


def test_a_generated_answer_is_right_only_when_decoding_writes_it_and_stops() -> None:
    doc = generated_doc({"id": "0", "question": "What is 5 + 7?", "answer": "12"}, "en")
    reference = doc.choices[0].continuation
    assert (doc.choices[0].context, reference) == ("Question: What is 5 + 7?\nAnswer:", " 12")
    assert generated_grade(" 12", (reference,)).score == 1
    # Greedy that only begins with the answer is wrong: the gold-only check would pass it.
    assert generated_grade(" 123", (reference,)).score == 0
    assert generated_grade(" 1", (reference,)).score == 0
    zh = generated_doc({"id": "0", "question": "5 加 7 等於多少？", "answer": "12"}, "zh_hant")
    assert generated_grade("12", (zh.choices[0].continuation,)).score == 1
    task = GENERATED_EXACT_TASKS[0]
    assert task.name == "generated_exact_add_en"
    assert (task.sampling.temperature, task.sampling.stops, task.samples) == (0.0, ("\n",), 1)
