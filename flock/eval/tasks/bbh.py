"""BIG-Bench Hard (Suzgun et al. 2022, 2210.09261): 27 reasoning tasks from BIG-Bench, scored on the answer a chain of thought the model writes reaches."""

import functools
import re
import string
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, Fewshot, MCDoc
from flock.eval.tasks.generative import GenerativeTask, Grade
from flock.eval.tasks.shots.bbh import BBH_DESCRIPTIONS, BBH_SHOTS
from flock.eval.tasks.suite import Suite

# OLMES's `BBH_ANSWER_REGEX` (`oe_eval/tasks/oe_eval_tasks/bbh.py`): what each subtask's answers
# look like, `None` for a letter in parentheses.
ANSWER_PATTERNS: dict[str, str | None] = {
    "boolean_expressions": "[tT]rue|[fF]alse",
    "causal_judgement": "[yY]es|[nN]o",
    "date_understanding": None,
    "disambiguation_qa": None,
    "dyck_languages": "[\\]\\)\\}\\> ]+",
    "formal_fallacies": "[iI]nvalid|[vV]alid",
    "geometric_shapes": None,
    "hyperbaton": None,
    "logical_deduction_five_objects": None,
    "logical_deduction_seven_objects": None,
    "logical_deduction_three_objects": None,
    "movie_recommendation": None,
    "multistep_arithmetic_two": "-?\\d+",
    "navigate": "[nN]o|[yY]es",
    "object_counting": "\\d+",
    "penguins_in_a_table": None,
    "reasoning_about_colored_objects": None,
    "ruin_names": None,
    "salient_translation_error_detection": None,
    "snarks": None,
    "sports_understanding": "[yY]es|[nN]o",
    "temporal_sequences": None,
    "tracking_shuffled_objects_five_objects": None,
    "tracking_shuffled_objects_seven_objects": None,
    "tracking_shuffled_objects_three_objects": None,
    "web_of_lies": "[yY]es|[nN]o",
    "word_sorting": "[a-z ]+",
}

# OLMES's `OLMO_3_REGEXES` (`oe_eval/configs/regexes.py`), the phrasings an answer is looked for
# in, first match wins, with `$ANS$` standing for the subtask's answer pattern.
ANSWER_PHRASINGS = (
    r"(?i)therefore,?\s*the\s*answer\s*is:?\s*\(?($ANS$)\b",
    r"(?i)so\s+the\s+answer\s+is\s+($ANS$)\.?",
    r"(?i)the\s+correct\s+answer\s+is:?\s*($ANS$)",
    r"(?i)the\s+answer\s+is\s+($ANS$)\.?",
    r"(?i)a:\s*($ANS$)",
    r"(?i)answer:\s*($ANS$)",
    r"(?i)\b($ANS$)\)?\s+is\s+correct",
    r"(?i)\(($ANS$)\)",
    # Repeated, as in OLMES.
    r"(?i)\b($ANS$)\b",
    r"(?i)\b($ANS$)\b",
    r"(?i).*\b($ANS$)\b",
)


def bbh_doc(row: dict[str, Any]) -> MCDoc:
    """A BBH row as a generative doc in OLMES's `bbh:cot::olmo3:heldout` format: `Question: <input>\\nAnswer: Let's think step by step.`, the target as the reference, and as an example the reasoning after it."""
    context = f"Question: {row['input']}\nAnswer: Let's think step by step."
    # OLMES's `_process_doc`: an example's target is its reasoning, ending in `the answer is
    # <answer>.`; a dataset row's is the answer alone.
    stated = re.search("(?<=answer is )(.*)(?=.)", row["target"])
    answer = stated[0] if stated else row["target"]
    solution = re.sub("^Let's think step by step.", "", row["target"])
    return MCDoc(
        id=str(row["index"]),
        choices=(Choice(context, answer),),
        gold=0,
        example=f"{context} {solution}",
    )


def bbh_grade(text: str, references: tuple[str, ...], subtask: str) -> Grade:
    """
    Whether the answer a BBH solution reaches is the doc's, as OLMES's `_extract_answer_regex` reads it and its exact match compares it, ignoring case and, but for `dyck_languages`, punctuation.

    The answer is the last match of the first phrasing that matches, the subtask's pattern alone as a last resort, without delimiters around it, and a lone letter in parentheses.
    """
    letter = ANSWER_PATTERNS[subtask] is None
    pattern = ANSWER_PATTERNS[subtask] or "\\([A-Z]\\)"
    # OLMES appends two last resorts. Its lone capital letter is written `"\b([A-Z])\b"` in a
    # plain string, so its `\b` is a backspace character, kept as there.
    phrasings = [*ANSWER_PHRASINGS, *(["\x08([A-Z])\x08"] if letter else []), "(?i)($ANS$)"]
    answer = ""
    for phrasing in phrasings:
        found = re.findall(phrasing.replace("$ANS$", pattern), text)
        if found:
            answer = found[-1]
            break

    # Each pair of delimiters around the whole answer goes, in turn, but one that can itself be an
    # answer, as a bracket of `dyck_languages`.
    for left, right in (
        ("$", "$"),
        ("\\(", "\\)"),
        ("(", ")"),
        ("**", "**"),
        ("***", "***"),
        ("\\[", "\\]"),
        ("'", "'"),
        ("`", "`"),
        ('"', '"'),
    ):
        if re.match(pattern, left):
            continue
        answer = re.sub(f"^{re.escape(left)}(.*){re.escape(right)}$", "\\1", answer).strip()
    if letter and len(answer) == 1:
        answer = f"({answer})"

    # Its `exact_match_hf_evaluate` with `ignore_case`, and `ignore_punctuation` but for
    # `dyck_languages`, whose answers are punctuation.
    compared, reference = answer.lower(), references[0].lower()
    if subtask != "dyck_languages":
        compared = compared.translate(str.maketrans("", "", string.punctuation))
        reference = reference.translate(str.maketrans("", "", string.punctuation))
    return Grade(answer, float(compared == reference))


# OLMES's `bbh_<subtask>:cot::olmo3:heldout`, one of OLMo 3's 4 held-out benchmarks
# (2512.13961): the subtask's header and its 3 chain-of-thought examples, one sample at
# temperature 0.6 and top-p 0.6, up to 512 tokens, stopping at a blank line or a new turn. Its
# exact match over one sample is the pass@1 here.
BBH_TASKS = tuple(
    GenerativeTask(
        name=f"bbh_{subtask}",
        dataset=Dataset(
            repo="lukaemon/bbh",
            revision="982bb89fd79532a8ac676a61fc42eb1aeec63f99",
            subset=subtask,
            split="test",
            row_index=True,
        ),
        to_doc=bbh_doc,
        fewshot=Fewshot(rows=BBH_SHOTS[subtask]),
        description=BBH_DESCRIPTIONS[subtask],
        sampling=Sampling(
            max_new_tokens=512,
            stops=("Problem:", "Answer:", "Question:", "</s>", "<|eot_id|>", "\n\n"),
            temperature=0.6,
            top_p=0.6,
        ),
        samples=1,
        grade=functools.partial(bbh_grade, subtask=subtask),
        about=(
            f"Reasoning: BIG-Bench Hard's {subtask.replace('_', ' ')} task, in English, graded "
            "on the answer a sampled chain of thought reaches."
        ),
    )
    for subtask in ANSWER_PATTERNS
)

# OLMES's `bbh:cot::olmo3:heldout`, the micro average over subtasks.
BBH = Suite(
    "heldout:bbh",
    BBH_TASKS,
    micro=True,
    about=(
        "BIG-Bench Hard: OLMo 3's held-out check of reasoning on unseen kinds of task, the pass "
        "rate of sampled chains of thought over all subtasks."
    ),
)
