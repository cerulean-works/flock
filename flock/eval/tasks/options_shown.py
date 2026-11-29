"""Multiple-choice tasks with the options shown before the answer, in two forms beside each cloze task: OLMES's multiple-choice format, which scores the answer letter, and the same prompt scoring the answer text."""

import dataclasses
from collections.abc import Callable
from typing import Any

from flock.eval.tasks.arc import ARC_CHALLENGE, ARC_EASY, arc_doc
from flock.eval.tasks.base import Choice, MCDoc, MultipleChoiceTask
from flock.eval.tasks.belebele import BELEBELE_ZHO_HANT, belebele_doc
from flock.eval.tasks.csqa import CSQA
from flock.eval.tasks.mmlu import MMLU, mmlu_doc
from flock.eval.tasks.suite import Suite
from flock.eval.tasks.tmmluplus import TMMLUPLUS, tmmluplus_doc


def show_options(doc: MCDoc, *, letters: bool, separator: str = " ") -> MCDoc:
    """
    Returns a cloze doc with its options listed, one per line, between its question and its answer prefix, as OLMES's `make_mcq_prompt` renders them (`oe_eval/tasks/utils.py:64-87`): `"Question: <question>\\n A. <answer>\\n B. <answer>\\nAnswer:"`.

    Each label is written as its scored continuation would be, `separator` then the letter, so English labels have OLMES's leading space and Chinese ones, whose answers follow `答案：` directly, have none.

    Args:
        doc (`MCDoc`):
            A doc whose choices share one context ending in a line with its answer prefix, as [`~eval.tasks.cloze`] renders them.
        letters (`bool`):
            Whether each choice scores its label, as OLMES's multiple-choice format does (`doc_to_target` is `" " + "A"`), rather than its answer text after the same prompt.
        separator (`str`, *optional*, defaults to `" "`):
            The separator the cloze doc puts before each answer.

    Raises:
        `ValueError`: naming the doc, if its choices have different contexts, an answer doesn't start with `separator`, or it has an `example` of its own, which would still show the cloze text.
    """
    context = doc.choices[0].context
    if any(choice.context != context for choice in doc.choices):
        raise ValueError(f"doc {doc.id}: choices with different contexts share no question")
    if any(not choice.continuation.startswith(separator) for choice in doc.choices):
        raise ValueError(f"doc {doc.id}: an answer doesn't start with {separator!r}")
    if doc.example is not None:
        raise ValueError(f"doc {doc.id}: its example would show the cloze text")

    # The answer prefix is the context's last line: `cloze` puts the only newline after the
    # question there, and a question's own newlines come before it.
    question, answer_prefix = context.rsplit("\n", 1)
    labels = [f"{separator}{letter}" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[: len(doc.choices)]]
    options = [
        f"{label}. {choice.continuation.removeprefix(separator)}"
        for label, choice in zip(labels, doc.choices, strict=True)
    ]
    shown = f"{question}\n" + "\n".join(options) + f"\n{answer_prefix}"

    continuations = labels if letters else [choice.continuation for choice in doc.choices]
    # The cloze text stays the repeat key: with the options shown, a repeat with its choices
    # reordered reads differently, and would be shown to the doc as an answered example.
    return dataclasses.replace(
        doc,
        choices=tuple(Choice(shown, continuation) for continuation in continuations),
        repeat_key=doc.repeat_key or doc.example_text,
    )


# Each form's `to_doc` is a module-level function, which the task snapshot (012) pins by name.
def mmlu_mc_doc(row: dict[str, Any]) -> MCDoc:
    """An MMLU row with its options shown, scoring the letter."""
    return show_options(mmlu_doc(row), letters=True)


def mmlu_mc_text_doc(row: dict[str, Any]) -> MCDoc:
    """An MMLU row with its options shown, scoring the answer text."""
    return show_options(mmlu_doc(row), letters=False)


def arc_mc_doc(row: dict[str, Any]) -> MCDoc:
    """An ARC or CommonsenseQA row with its options shown, scoring the letter."""
    return show_options(arc_doc(row), letters=True)


def arc_mc_text_doc(row: dict[str, Any]) -> MCDoc:
    """An ARC or CommonsenseQA row with its options shown, scoring the answer text."""
    return show_options(arc_doc(row), letters=False)


def tmmluplus_mc_doc(row: dict[str, Any]) -> MCDoc:
    """A TMMLU+ row with its options shown, scoring the letter."""
    return show_options(tmmluplus_doc(row), letters=True, separator="")


def tmmluplus_mc_text_doc(row: dict[str, Any]) -> MCDoc:
    """A TMMLU+ row with its options shown, scoring the answer text."""
    return show_options(tmmluplus_doc(row), letters=False, separator="")


def belebele_mc_doc(row: dict[str, Any]) -> MCDoc:
    """A Belebele row with its options shown, scoring the letter."""
    return show_options(belebele_doc(row), letters=True, separator="")


def belebele_mc_text_doc(row: dict[str, Any]) -> MCDoc:
    """A Belebele row with its options shown, scoring the answer text."""
    return show_options(belebele_doc(row), letters=False, separator="")


# Each cloze `to_doc` and its two forms: the letter's, then the answer text's.
_FORMS: dict[Callable[[dict[str, Any]], MCDoc], tuple[Callable[[dict[str, Any]], MCDoc], ...]] = {
    mmlu_doc: (mmlu_mc_doc, mmlu_mc_text_doc),
    arc_doc: (arc_mc_doc, arc_mc_text_doc),
    tmmluplus_doc: (tmmluplus_mc_doc, tmmluplus_mc_text_doc),
    belebele_doc: (belebele_mc_doc, belebele_mc_text_doc),
}


def shown(cloze: MultipleChoiceTask, letters: bool) -> MultipleChoiceTask:
    """
    Returns a cloze task with its options shown, named `<task>_mc` when scoring the letter and `<task>_mc_text` when scoring the answer text. Everything else is the cloze task's, so the items and examples are the same: one instrument, a different format, a different name.

    The letter form is OLMES's multiple-choice format, `mmlu_<subject>:mc::olmes` and `arc_easy:mc::olmes` (`oe_eval/configs/tasks.py`): accuracy on the summed log-probability and no PMI (`unconditioned_prompt` is `None`). The answer-text form keeps the cloze task's metric and PMI, so it differs from it only by the options in the prompt. It has no precedent we know of.

    Raises:
        `KeyError`: if the task's `to_doc` has no forms here.
    """
    letter_doc, text_doc = _FORMS[cloze.to_doc]
    if letters:
        return dataclasses.replace(
            cloze,
            name=f"{cloze.name}_mc",
            to_doc=letter_doc,
            primary_metric="acc_raw",
            unconditional_context=None,
        )
    return dataclasses.replace(cloze, name=f"{cloze.name}_mc_text", to_doc=text_doc)


def shown_suite(cloze: Suite, letters: bool) -> Suite:
    """Returns a cloze suite of the same shape with every task's options [`shown`], each suite named `<suite>:mc` or `<suite>:mc_text`, so a benchmark that averages its categories keeps doing so."""
    members = []
    for member in cloze.members:
        if isinstance(member, Suite):
            members.append(shown_suite(member, letters))
        else:
            assert isinstance(member, MultipleChoiceTask)  # The suites here hold no text tasks.
            members.append(shown(member, letters))
    suffix = "mc" if letters else "mc_text"

    return Suite(
        f"{cloze.name}:{suffix}", tuple(members), metric=cloze.metric, scored=cloze.scored
    )


# Both forms of MMLU, ARC, CommonsenseQA, TMMLU+ and Belebele's Traditional Chinese set.
MMLU_MC = shown_suite(MMLU, letters=True)
MMLU_MC_TEXT = shown_suite(MMLU, letters=False)
TMMLUPLUS_MC = shown_suite(TMMLUPLUS, letters=True)
TMMLUPLUS_MC_TEXT = shown_suite(TMMLUPLUS, letters=False)
SHOWN_TASKS = (
    shown(ARC_EASY, letters=True),
    shown(ARC_EASY, letters=False),
    shown(ARC_CHALLENGE, letters=True),
    shown(ARC_CHALLENGE, letters=False),
    shown(CSQA, letters=True),
    shown(CSQA, letters=False),
    shown(BELEBELE_ZHO_HANT, letters=True),
    shown(BELEBELE_ZHO_HANT, letters=False),
)
