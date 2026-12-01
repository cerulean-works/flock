from flock.eval.tasks import SUITES, TASKS, Choice, MCDoc, MultipleChoiceTask
from flock.eval.tasks.gsm8k import GSM8K_BPB, gsm8k_doc
from flock.eval.tasks.humaneval import HUMANEVAL, humaneval_doc
from flock.eval.tasks.mbpp import LANGUAGES, MT_MBPP_TASKS, mbpp_doc, mt_mbpp_doc
from flock.eval.tasks.minerva_math import MINERVA_MATH_TASKS, SUBJECTS, minerva_doc

# Each expected string below is what OLMES's `fewshot_context` and `construct_requests` give
# for the same row at commit 5a51f50.


def test_minerva_scores_the_solution_after_one_space() -> None:
    doc = minerva_doc({"index": 4, "problem": "What is $1+1$?", "solution": "It is $\\boxed{2}$."})
    context = "Problem:\nWhat is $1+1$?\n\nSolution:"
    assert doc == MCDoc("4", (Choice(context, " It is $\\boxed{2}$."),), 0)

    # A solution that already starts with a space or a newline gets none added.
    doc = minerva_doc({"index": 5, "problem": "p", "solution": "\n2"})
    assert doc.choices[0].continuation == "\n2"


def test_minerva_shots_are_olmes_literal_problems() -> None:
    task = TASKS["minerva_math_algebra"]
    assert isinstance(task, MultipleChoiceTask)
    doc = minerva_doc({"index": 0, "problem": "Find $x$.", "solution": "$x=1$."})
    assert task.fewshot is not None
    shots = [minerva_doc(row) for row in task.fewshot.rows]

    built = task.requests([doc], shots)
    assert len(shots) == 4
    assert built.requests[0].context.startswith(
        "Problem:\nFind the domain of the expression  $\\frac{\\sqrt{x-2}}{\\sqrt{5-x}}$.}"
        "\n\nSolution: The expressions inside each square root must be non-negative."
    )
    assert built.requests[0].context.endswith(
        "I hope it is correct.\n\nProblem:\nFind $x$.\n\nSolution:"
    )
    assert built.requests[0].continuation == " $x=1$."


def test_gsm8k_scores_the_solution_without_calculator_marks() -> None:
    # OLMES's own example in `normalize_answer_str`, as the test split holds it.
    row = {
        "index": 0,
        "question": "How much does Janet make?",
        "answer": (
            "Janet sells 16 - 3 - 4 = <<16-3-4=9>>9 duck eggs a day. She makes "
            "9 * 2 = $<<9*2=18>>18 every day.\n#### 18"
        ),
    }
    solution = (
        " Janet sells 16 - 3 - 4 = 9 duck eggs a day. She makes 9 * 2 = $18 every day."
        " So the answer is 18."
    )
    assert gsm8k_doc(row) == MCDoc(
        "0",
        (Choice("Question: How much does Janet make?\nAnswer:", solution),),
        0,
        example=f"Question: How much does Janet make?\nAnswer: {row['answer']}",
    )


def test_gsm8k_spaces_operators_as_olmes_does() -> None:
    row = {"index": 1, "question": "q", "answer": "she has 48/2=<<48/2=24>>24\n\n#### -24"}

    # Capitalized, closed with a period, and every operator spaced, the answer's sign included.
    assert gsm8k_doc(row).choices[0].continuation == " She has 48 / 2 = 24. So the answer is - 24."


def test_gsm8k_shows_olmes_eight_examples_as_written() -> None:
    doc = gsm8k_doc({"index": 2, "question": "What is 1 + 1?", "answer": "1 + 1 = 2\n#### 2"})
    assert GSM8K_BPB.fewshot is not None
    shots = [gsm8k_doc(row) for row in GSM8K_BPB.fewshot.rows]

    request = GSM8K_BPB.requests([doc], shots).requests[0]
    assert len(shots) == 8
    assert request.context.startswith(
        "Question: There are 15 trees in the grove. Grove workers will plant trees in the grove "
        "today. After they are done, there will be 21 trees. How many trees did the grove workers "
        "plant today?\nAnswer: There are 15 trees originally."
    )
    # The examples' answers are shown as written, not rewritten as the scored solution is.
    assert request.context.endswith(
        "So she has 23 - 15 dollars left. 23 - 15 is 8. So the answer is 8.\n\n"
        "Question: What is 1 + 1?\nAnswer:"
    )
    assert request.continuation == " 1 + 1 = 2. So the answer is 2."


def test_humaneval_shows_examples_with_olmes_extra_space() -> None:
    def row(number: int, body: str) -> dict:
        return {
            "task_id": f"HumanEval/{number}",
            "prompt": f"def f{number}():\n",
            "canonical_solution": body,
        }

    # The first example is the doc itself, so it is skipped and the next 3 are shown.
    shots = [humaneval_doc(row(n, f"    return {n}\n")) for n in (112, 29, 1, 23)]
    doc = shots[0]

    request = HUMANEVAL.requests([doc], shots).requests[0]
    assert request.context == (
        "def f29():\n     return 29\n\n\n"
        "def f1():\n     return 1\n\n\n"
        "def f23():\n     return 23\n\n\n"
        "def f112():\n"
    )
    # The scored solution is already indented, so it gets no space.
    assert request.continuation == "    return 112\n"


def test_mbpp_closes_the_fence_without_a_leading_space() -> None:
    row = {"task_id": 11, "text": " Add one. ", "code": "def f(x):\r\n  return x + 1 \r\n\n"}

    assert mbpp_doc(row) == MCDoc(
        "11", (Choice("Add one.\n```python\n", "def f(x):\n  return x + 1\n```"),), 0
    )


def test_mt_mbpp_uses_the_row_language_and_unix_line_ends() -> None:
    row = {
        "task_id": 11,
        "text": "Add one.\r\n",
        "code": "\nf() {\r\n  echo $(( $1 + 1 ))\r\n}\r\n",
        "language": "bash",
    }

    assert mt_mbpp_doc(row) == MCDoc(
        "11", (Choice("Add one.\n```bash\n", "f() {\n  echo $(( $1 + 1 ))\n}\n```"),), 0
    )


def test_math_and_code_suites_hold_every_subject_and_language() -> None:
    assert len(SUBJECTS) == len(MINERVA_MATH_TASKS) == 7
    assert len(LANGUAGES) == len(MT_MBPP_TASKS) == 17
    assert SUITES["base_easy:math_bpb"].members == MINERVA_MATH_TASKS
    assert SUITES["base_easy:math_bpb"].metric == SUITES["mt_mbpp"].metric == "bpb"
    assert [m.name for m in SUITES["base_easy:code_bpb"].members] == [
        "humaneval",
        "mbpp",
        "mt_mbpp",
    ]
    for task in (*MINERVA_MATH_TASKS, *SUITES["base_easy:code_bpb"].tasks):
        assert isinstance(task, MultipleChoiceTask)
        assert task.reported_metrics == ("bpb",)
        assert task.unconditional_context is None


def test_code_bpb_averages_the_languages_first() -> None:
    metrics = {task.name: {"bpb": 0.0} for task in SUITES["base_easy:code_bpb"].tasks}
    for task in MT_MBPP_TASKS:
        metrics[task.name]["bpb"] = 3.0

    # HumanEval and MBPP score 0, and the 17 languages, one member, score 3.
    assert SUITES["base_easy:code_bpb"].score(metrics) == 1.0
