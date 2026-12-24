"""Task and suite definitions, and the registries of both by name."""

from flock.eval.tasks.base import (
    CHINESE_ANSWER_PREFIX,
    CHINESE_QUESTION_PREFIX,
    SIMPLIFIED_QUESTION_PREFIX,
    Choice,
    Dataset,
    Fewshot,
    GoldOnlyTask,
    MCDoc,
    MCRequests,
    MultipleChoiceTask,
    RowFields,
    SourceRow,
    Truncation,
    cloze,
)
from flock.eval.tasks.behaviour import BehaviourTask, Grid, Reading
from flock.eval.tasks.generative import GenerativeTask, Grade
from flock.eval.tasks.perplexity import PerplexityTask, TextDoc
from flock.eval.tasks.registry import SUITES, TASKS
from flock.eval.tasks.suite import Suite, Task

__all__ = [
    "CHINESE_ANSWER_PREFIX",
    "CHINESE_QUESTION_PREFIX",
    "SIMPLIFIED_QUESTION_PREFIX",
    "SUITES",
    "TASKS",
    "BehaviourTask",
    "Choice",
    "Dataset",
    "Fewshot",
    "GenerativeTask",
    "GoldOnlyTask",
    "Grade",
    "Grid",
    "MCDoc",
    "MCRequests",
    "MultipleChoiceTask",
    "PerplexityTask",
    "Reading",
    "RowFields",
    "SourceRow",
    "Suite",
    "Task",
    "TextDoc",
    "Truncation",
    "cloze",
]
