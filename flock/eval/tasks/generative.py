import contextlib
import dataclasses
import hashlib
import json
import signal
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass

from flock.eval.requests import Request, Sampling
from flock.eval.tasks.base import MCDoc, MultipleChoiceTask


@dataclass(frozen=True, slots=True)
class Grade:
    """
    A grader's verdict on one continuation.

    Args:
        answer (`str`):
            The answer read from the continuation, in the form compared.
        score (`float`):
            The continuation's score: 1 if right and 0 if wrong for a task scored by `pass_at_1`, its F1 from 0 to 1 for a task scored by `f1`.
    """

    answer: str
    score: float


@contextlib.contextmanager
def time_limit(seconds: float) -> Generator[None]:
    """Raise `TimeoutError` inside the block once `seconds` have passed, then restore the caller's alarm handler. Main thread only, as `signal.signal` is."""

    def give_up(signum: int, frame: object) -> None:
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, give_up)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@dataclass(frozen=True, slots=True)
class GenerativeTask(MultipleChoiceTask):
    """
    A task scored on continuations the model writes, as OLMES scores its `generate_until` tasks: each doc's prompt is decoded `samples` times with `sampling`, and `grade` scores each continuation against the doc's reference answers. The task reports its `primary_metric` over docs with its standard error over docs (`pass_at_1_stderr` or `f1_stderr`):

    - `pass_at_1`: the mean over docs of each doc's share of right samples (OLMES's `PassAtK` with k 1).
    - `f1`: the mean over docs of each doc's mean sample F1 (OLMES's `f1` of its QA tasks, which decode one sample).

    It takes [`MultipleChoiceTask`]'s arguments but `unconditional_context`, which it fixes, and loads docs, few-shot examples and contexts as it does. A doc's choices are its reference answers, the first one shown in its prediction row's `answer`. They share one context, the prompt the model continues.

    Each sample's draws are keyed by the task's name and `sampling`, the doc's id and prompt, and the sample's index (see [`~eval.model.ScoringModel.generate`]), so a rerun on one machine writes the same continuations, with or without a `limit`.

    Args:
        sampling (`Sampling`):
            How each continuation is decoded and where it stops. Part of the task, never of the model, so every model is decoded the same way.
        samples (`int`):
            Continuations per doc, OLMES's `repeats`.
        grade (`Callable[[str, tuple[str, ...]], Grade]`):
            Scores a continuation against a doc's reference answers, in the form `to_doc` writes them. Like `to_doc`, it isn't in the task hash, as no metric's code is.
        runs_code (`bool`, *optional*, defaults to `False`):
            Whether `grade` runs the model's continuation as a program, as a code benchmark's does. A run scores such a task only when asked to with [`~eval.run.EvalConfig`]'s `run_code`. Not in the task hash: it changes no request.

    Raises:
        `ValueError`: if `samples` is below 1, or above 1 with greedy decoding, which writes the same continuation each time, `primary_metric` isn't `pass_at_1` or `f1`, or as [`MultipleChoiceTask`].
    """

    primary_metric: str = "pass_at_1"
    unconditional_context: str | None = dataclasses.field(default=None, init=False)
    sampling: Sampling = dataclasses.field(kw_only=True)
    samples: int = dataclasses.field(kw_only=True)
    grade: Callable[[str, tuple[str, ...]], Grade] = dataclasses.field(kw_only=True)
    runs_code: bool = dataclasses.field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.samples < 1:
            raise ValueError(f"{self.name}: samples must be at least 1, got {self.samples}")
        if self.sampling.temperature == 0 and self.samples > 1:
            raise ValueError(
                f"{self.name}: greedy decoding writes one continuation, not {self.samples}"
            )
        if self.primary_metric not in ("pass_at_1", "f1"):
            raise ValueError(
                f"{self.name}: primary_metric must be pass_at_1 or f1, got {self.primary_metric!r}"
            )
        MultipleChoiceTask.__post_init__(self)

    def _hash(self, docs: Sequence[MCDoc], requests: Sequence[Request]) -> str:
        """[`MultipleChoiceTask`]'s hash and the docs' ids, which key each sample's draws, so a renumbered doc changes the hash as it changes the samples."""
        digest = hashlib.sha256(MultipleChoiceTask._hash(self, docs, requests).encode())
        digest.update(json.dumps([doc.id for doc in docs]).encode())
        # The requests run on from doc to doc, so with several references per doc only their
        # counts say which doc each one grades. Tasks with one reference per doc keep their hash.
        if any(len(doc.choices) > 1 for doc in docs):
            digest.update(json.dumps([len(doc.choices) for doc in docs]).encode())
        return digest.hexdigest()

    @property
    def _computed_metrics(self) -> tuple[str, ...]:
        """The primary metric and its standard error over docs."""
        return (self.primary_metric, f"{self.primary_metric}_stderr")
