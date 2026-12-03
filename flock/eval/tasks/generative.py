import dataclasses
import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from flock.eval.requests import Request, Sampling
from flock.eval.tasks.base import MCDoc, MultipleChoiceTask


@dataclass(frozen=True, slots=True)
class GenerativeTask(MultipleChoiceTask):
    """
    A task scored on continuations the model writes, as OLMES scores its `generate_until` tasks: each doc's prompt is decoded `samples` times with `sampling`, each continuation's answer is compared with the doc's, and the task reports `pass_at_1`, the mean over docs of each doc's share of right samples (OLMES's `PassAtK` with k 1), with its standard error over docs, `pass_at_1_stderr`.

    It takes [`MultipleChoiceTask`]'s arguments but `unconditional_context`, which it fixes, and loads docs, few-shot examples and contexts as it does. Each doc has one choice: its context is the prompt the model continues, and its continuation is the reference answer, as `answer` gives it from the dataset's own answer.

    Each sample's draws are keyed by the task's name and `sampling`, the doc's id and prompt, and the sample's index (see [`~eval.model.ScoringModel.generate`]), so a rerun on one machine writes the same continuations, with or without a `limit`.

    Args:
        sampling (`Sampling`):
            How each continuation is decoded and where it stops. Part of the task, never of the model, so every model is decoded the same way.
        samples (`int`):
            Continuations per doc, OLMES's `repeats`.
        answer (`Callable[[str], str]`):
            The answer a text gives, in the form compared: applied to each continuation, and by `to_doc` to the dataset's answer. Like `to_doc`, it isn't in the task hash, as no metric's code is.

    Raises:
        `ValueError`: if `samples` is below 1, or above 1 with greedy decoding, which writes the same continuation each time, or as [`MultipleChoiceTask`].
    """

    primary_metric: str = "pass_at_1"
    unconditional_context: str | None = dataclasses.field(default=None, init=False)
    sampling: Sampling = dataclasses.field(kw_only=True)
    samples: int = dataclasses.field(kw_only=True)
    answer: Callable[[str], str] = dataclasses.field(kw_only=True)

    def __post_init__(self) -> None:
        if self.samples < 1:
            raise ValueError(f"{self.name}: samples must be at least 1, got {self.samples}")
        if self.sampling.temperature == 0 and self.samples > 1:
            raise ValueError(
                f"{self.name}: greedy decoding writes one continuation, not {self.samples}"
            )
        MultipleChoiceTask.__post_init__(self)

    def _hash(self, docs: Sequence[MCDoc], requests: Sequence[Request]) -> str:
        """[`MultipleChoiceTask`]'s hash and the docs' ids, which key each sample's draws, so a renumbered doc changes the hash as it changes the samples."""
        digest = hashlib.sha256(MultipleChoiceTask._hash(self, docs, requests).encode())
        digest.update(json.dumps([doc.id for doc in docs]).encode())
        return digest.hexdigest()

    @property
    def _computed_metrics(self) -> tuple[str, ...]:
        """The share of right samples and its standard error over docs."""
        return ("pass_at_1", "pass_at_1_stderr")
