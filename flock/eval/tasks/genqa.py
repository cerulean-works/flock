"""OLMo 3's generative QA tasks (2512.13961, Table 46: GenQA): DROP, Jeopardy, Natural Questions, SQuAD and CoQA, answered by greedy decoding and scored by F1 against the reference answers, as OLMES's `<task>::xlarge` configs score them."""

import json
import re
import string
from collections import Counter
from collections.abc import Sequence
from typing import Any

from flock.eval.requests import Sampling
from flock.eval.tasks.base import Choice, Dataset, Fewshot, MCDoc, RowFields
from flock.eval.tasks.generative import GenerativeTask, Grade
from flock.eval.tasks.shots.genqa import DROP_SHOTS, JEOPARDY_SHOTS, NATURALQS_SHOTS, SQUAD_SHOTS
from flock.eval.tasks.suite import Suite


def squad_f1(text: str, references: tuple[str, ...]) -> Grade:
    """The SQuAD v1.1 F1 of a continuation against its best reference, as OLMES's `SQuADF1EMRecallMetric` scores Jeopardy, SQuAD and CoQA (`oe_eval/dependencies/squad/squad_emf1.py`): token overlap after lowercasing and dropping punctuation, articles and extra whitespace."""

    # Its `normalize_answer`, in its order.
    def normalize(answer: str) -> str:
        answer = "".join(char for char in answer.lower() if char not in string.punctuation)
        return " ".join(re.sub(r"\b(a|an|the)\b", " ", answer).split())

    tokens = normalize(text).split()
    best = 0.0
    for reference in references:
        reference_tokens = normalize(reference).split()
        same = sum((Counter(tokens) & Counter(reference_tokens)).values())
        if same > 0:
            precision, recall = same / len(tokens), same / len(reference_tokens)
            best = max(best, 2 * precision * recall / (precision + recall))
    return Grade(normalize(text), best)


def drop_f1(text: str, references: Sequence[str | tuple[str, ...]]) -> Grade:
    """
    The DROP F1 of a continuation against its best reference, as OLMES scores DROP and Natural Questions (`oe_eval/dependencies/drop/process_results.py`, from the official DROP evaluation): bags of normalized tokens, numbers compared as numbers, a reference of several spans scored as the mean over its spans, rounded to 2 decimals.

    A reference is a string, or a tuple of spans. A reference whose first string or span starts with whitespace is skipped, as OLMES skips it (`gold_answer[0].strip()`).
    """

    def is_number(token: str) -> bool:
        try:
            float(token)
        except ValueError:
            return False
        return True

    # Its `_normalize`: each token split at spaces and hyphens is lowercased, loses its
    # punctuation unless it is a number, is written as a float if it is one, and loses articles.
    def normalize(span: str) -> str:
        tokens = []
        for token in re.split(" |-", span):
            token = token.lower()
            if not is_number(token):
                token = "".join(char for char in token if char not in string.punctuation)
            if is_number(token):
                token = str(float(token))
            token = " ".join(re.sub(r"\b(a|an|the)\b", " ", token).split())
            if token.strip():
                tokens.append(token)
        return " ".join(tokens).strip()

    predicted = normalize(text)
    bag = set(predicted.split())
    best = 0.0
    for reference in references:
        spans = (reference,) if isinstance(reference, str) else reference
        if not reference[0].strip():
            continue
        # With one predicted span, the best one-to-one alignment of `_align_bags` scores the span
        # it matches best and 0 for the others; `get_metrics` takes the mean and rounds it.
        span_best = 0.0
        for span in spans:
            span_bag = set(normalize(span).split())
            span_numbers = {token for token in span_bag if is_number(token)}
            # `_match_numbers_if_present`: a span with numbers needs one of them predicted.
            if span_numbers and not span_numbers & {t for t in bag if is_number(t)}:
                continue
            same = len(span_bag & bag)
            precision = same / len(bag) if bag else 1.0
            recall = same / len(span_bag) if span_bag else 1.0
            if precision or recall:
                span_best = max(span_best, 2 * precision * recall / (precision + recall))
        # NumPy's `round(x, 2)`: half to even on x times 100.
        best = max(best, round(span_best / len(spans) * 100) / 100)
    return Grade(predicted, best)


def drop_grade(text: str, references: tuple[str, ...]) -> Grade:
    """[`drop_f1`] for a DROP doc, whose references are JSON lists of spans."""
    return drop_f1(text, [tuple(json.loads(reference)) for reference in references])


def drop_doc(row: dict[str, Any]) -> MCDoc:
    """A DROP row as OLMES's `drop` renders it: `Passage: <passage>\\nQuestion: <question>\\nAnswer:`, with every distinct answer (the dataset's and its validated ones) as a reference, each a JSON list of its spans, the first shown as an example's answer."""
    context = f"Passage: {row['passage']}\nQuestion: {row['question']}\nAnswer:"
    # OLMES's `get_answers` and `parse_answer`: a number, else the spans, else the date's
    # day, month and year joined, first seen first.
    answers: list[tuple[str, ...]] = []
    validated = row["validated_answers"]
    candidates = [row["answer"]]
    for i in range(len(validated["number"])):
        candidates.append({key: validated[key][i] for key in ("number", "date", "spans")})
    for candidate in candidates:
        if candidate["number"] != "":
            answer: tuple[str, ...] = (str(candidate["number"]),)
        elif candidate["spans"]:
            answer = tuple(candidate["spans"])
        else:
            date = candidate["date"]
            answer = (" ".join([date["day"], date["month"], date["year"]]).strip(),)
        if answer not in answers:
            answers.append(answer)

    # Two validation rows share a `query_id` (their questions differ by a character), so a doc's
    # id is its row's position and the `query_id` its native id.
    return MCDoc(
        id=str(row["index"]),
        choices=tuple(Choice(context, json.dumps(answer)) for answer in answers),
        gold=0,
        example=f"{context} {', '.join(answers[0])}",
    )


def jeopardy_doc(row: dict[str, Any]) -> MCDoc:
    """A Jeopardy row as OLMES's `jeopardy` renders it: `Category: <category>\\nQuestion: <clue>\\nAnswer:`, read from the row's `CATEGORY: clue` context, with its answer as the reference."""
    category, question = re.findall(r"(.*?):\s*(.*)", row["context"])[0]
    context = f"Category: {category}\nQuestion: {question}\nAnswer:"
    return MCDoc(
        id=str(row["index"]),
        choices=(Choice(context, row["continuation"]),),
        gold=0,
        example=f"{context} {row['continuation']}",
    )


def naturalqs_doc(row: dict[str, Any]) -> MCDoc:
    """A Natural Questions (open) row as OLMES's `naturalqs_open` renders it: `Question: <question>\\nAnswer:`, with each short answer as a reference, all of them joined by commas as an example's answer."""
    context = f"Question: {row['question']}\nAnswer:"
    return MCDoc(
        id=str(row["index"]),
        choices=tuple(Choice(context, answer) for answer in row["answer"]),
        gold=0,
        example=f"{context} {', '.join(row['answer'])}",
    )


def squad_doc(row: dict[str, Any]) -> MCDoc:
    """A SQuAD row as OLMES's `squad::xlarge` renders it (`reduced_spacing`): `Title: <title>\\nBackground: <context>\\nQuestion: <question>\\nAnswer:`, with each answer as a reference, the first shown as an example's answer."""
    context = (
        f"Title: {row['title']}\nBackground: {row['context']}\nQuestion: {row['question']}\nAnswer:"
    )
    answers = row["answers"]["text"]
    return MCDoc(
        id=row["id"],
        choices=tuple(Choice(context, answer) for answer in answers),
        gold=0,
        example=f"{context} {answers[0]}",
    )


def coqa_turns(row: dict[str, Any]) -> list[dict[str, Any]]:
    """A CoQA story as one row per turn, as OLMES's `coqa` makes a doc of each: the story, the turns before it with their first answers, its question, and its answers, the story's own first and then each additional non-empty one."""
    questions = row["questions"]["input_text"]
    answers = row["answers"]["input_text"]
    additional = [answer["input_text"] for answer in row["additional_answers"].values()]
    turns, previous = [], []
    for turn, question in enumerate(questions):
        references = [answers[turn]]
        for other in additional:
            if len(other) > turn and other[turn]:
                references.append(other[turn])
        turns.append(
            {
                "id": f"{row['id']}_turn{turn}",
                "source": row["source"],
                "story": row["story"],
                "previous": list(previous),
                "question": question,
                "answers": references,
            }
        )
        previous.append((question, references[0]))
    return turns


def coqa_doc(row: dict[str, Any]) -> MCDoc:
    """A CoQA turn, from [`coqa_turns`], as OLMES's `coqa` renders it: the passage, the preceding questions with their answers, then the final question, with each of its answers as a reference."""
    context = f"Passage: {row['story']}"
    if row["previous"]:
        context += "\n\nPreceding questions:"
        for question, answer in row["previous"]:
            context += f"\n\nQuestion: {question}\nAnswer: {answer}"
    context += f"\n\nFinal question:\n\nQuestion: {row['question']}\nAnswer:"
    return MCDoc(
        id=row["id"],
        choices=tuple(Choice(context, answer) for answer in row["answers"]),
        gold=0,
    )


# OLMES's `<task>::xlarge` configs (`oe_eval/configs/tasks.py` at f122a7b), OLMo 3 Base Main's
# GenQA (2512.13961, Table 46), named `<task>_gen` beside the Gen2MC tasks of `gen2mc.py`:
# 5 written-out examples (CoQA 0), greedy (`Sampling`'s default), each task's own stops, F1, and
# at most 10,000 docs drawn by `Random(1234)`. Datasets are pinned to the revisions OLMES read on
# 2026-12-03 (CoQA to its `refs/convert/parquet` commit, as OLMES names that ref).
GENQA_TASKS = (
    GenerativeTask(
        name="drop_gen",
        dataset=Dataset(
            repo="EleutherAI/drop",
            revision="619386fc7ffe6dace3cc6d3483c69b164ebf6bf3",
            subset=None,
            split="validation",
            row_index=True,
        ),
        to_doc=drop_doc,
        primary_metric="f1",
        fewshot=Fewshot(rows=DROP_SHOTS),
        description=(
            "The following are reading comprehension questions, where the answer to each question "
            "is either a segment of text from the corresponding passage, a number, or a date "
            "(containing any of the date, month, and/or year components). Some questions may "
            "require you to pull together information pieces from the passage and reason over "
            "them.\n\n"
        ),
        sample=10_000,
        sampling=Sampling(
            max_new_tokens=100,
            stops=(
                "Passage:",
                "Question:",
                "\n\n",
            ),
        ),
        samples=1,
        grade=drop_grade,
        row_fields=RowFields(native_id="query_id"),
        about=(
            "Passage QA: DROP's questions needing counting, sorting or arithmetic over a passage, "
            "in English, a greedy answer scored by word overlap."
        ),
    ),
    GenerativeTask(
        name="jeopardy_gen",
        dataset=Dataset(
            repo="soldni/jeopardy",
            revision="aebec90f52498628fc26f7c06c00cd618374026f",
            subset="all_questions",
            split="train",
            row_index=True,
        ),
        to_doc=jeopardy_doc,
        primary_metric="f1",
        fewshot=Fewshot(rows=JEOPARDY_SHOTS),
        sample=10_000,
        sampling=Sampling(
            max_new_tokens=50,
            stops=(
                "\n\n",
                "Question:",
                "Category:",
            ),
        ),
        samples=1,
        grade=squad_f1,
        row_fields=RowFields(subject="category"),
        about=(
            "Trivia QA: Jeopardy! quiz clues, in English, a greedy answer scored by word overlap "
            "with the show's answer."
        ),
    ),
    GenerativeTask(
        name="naturalqs_gen",
        dataset=Dataset(
            repo="google-research-datasets/nq_open",
            revision="5dd9790a83002ad084ddeb7c420dc716852c6f28",
            subset=None,
            split="validation",
            row_index=True,
        ),
        to_doc=naturalqs_doc,
        primary_metric="f1",
        fewshot=Fewshot(rows=NATURALQS_SHOTS),
        sample=10_000,
        sampling=Sampling(
            max_new_tokens=50,
            stops=(
                "Question:",
                "Q:",
                "\n\n",
            ),
        ),
        samples=1,
        grade=drop_f1,
        about=(
            "General QA: Natural Questions' real Google search queries, in English, a greedy "
            "answer scored by word overlap with the short answers."
        ),
    ),
    GenerativeTask(
        name="squad_gen",
        dataset=Dataset(
            repo="allenai/squad",
            revision="3ce2b268e1de9e36925d2ed1e71efe9cea9aa10a",
            subset=None,
            split="validation",
        ),
        to_doc=squad_doc,
        primary_metric="f1",
        fewshot=Fewshot(rows=SQUAD_SHOTS),
        description=(
            "The following are reading comprehension questions, where the answer to each question "
            "is a segment of text from the corresponding background text.\n\n"
        ),
        sample=10_000,
        sampling=Sampling(
            max_new_tokens=50,
            stops=(
                "Title:",
                "\n\n",
            ),
        ),
        samples=1,
        grade=squad_f1,
        about=(
            "General QA: SQuAD's crowdsourced questions on Wikipedia passages, in English, a "
            "greedy answer scored by word overlap."
        ),
    ),
    GenerativeTask(
        name="coqa_gen",
        dataset=Dataset(
            repo="EleutherAI/coqa",
            revision="05fed1382e15dace7be66ffec858164f656082eb",
            subset=None,
            split="validation+train",
        ),
        to_doc=coqa_doc,
        primary_metric="f1",
        description=(
            "Below is a passage followed by a conversation so far, where each turn in the "
            "conversation contains a question and an answer. Please answer the final question by "
            "referring to the passage and the previous questions.\n\n"
        ),
        expand=coqa_turns,
        sample=10_000,
        sampling=Sampling(
            max_new_tokens=50,
            stops=(
                "\n\n",
                "Answer:",
                "Question:",
            ),
        ),
        samples=1,
        grade=squad_f1,
        row_fields=RowFields(subject="source"),
        about=(
            "Conversation QA: CoQA's questions in a conversation about a passage, in English, a "
            "greedy answer scored by word overlap."
        ),
    ),
)

# OLMo 3's GenQA group (2512.13961, Table 46), the mean F1 of its five tasks. OLMES has no suite of
# these alone: its `olmo3:base:gen` adds four ranked-choice tasks.
GENQA = Suite(
    "genqa",
    GENQA_TASKS,
    about=(
        "OLMo 3's GenQA: short answers the model writes to English QA, scored by word overlap, "
        "beside the multiple-choice versions of the same data."
    ),
)
