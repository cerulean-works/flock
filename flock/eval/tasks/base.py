"""Multiple-choice tasks as data: a pinned dataset, a row-to-doc function and a prompt format."""

import dataclasses
import hashlib
import json
import math
import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import NoneType
from typing import Any

import torch

from flock.eval import hub
from flock.eval.dataset import PACKAGE, Dataset
from flock.eval.metrics import MULTIPLE_CHOICE_METRICS, ChoiceScores
from flock.eval.requests import Request, Scores
from flock.eval.results import Truncation


@dataclass(frozen=True, slots=True)
class Fewshot:
    """
    Fixed few-shot examples: dataset rows picked by id, the first rows of another split in its order, or rows written out in the task's module. Either way they are shown in the order given, except that a doc is never shown a row of another split that shows the doc's own question and answer, that is, the text the doc would show as an example.

    Args:
        split (`str`, *optional*):
            The dataset split the examples come from. Required unless `rows` are given, and not taken with them.
        ids (`tuple[str, ...]`, *optional*):
            The examples' [`MCDoc`] ids, as `to_doc` returns them.
        rows (`tuple[dict, ...]`, *optional*):
            Examples that aren't rows of the dataset, in its row format. They go through the same `to_doc`.
        num_shots (`int`, *optional*):
            With `ids` from the scored split, show each doc only the first `num_shots` examples that aren't the doc itself; an id identifies a doc within one split, which [`MultipleChoiceTask`] checks. With neither `ids` nor `rows`, the examples are the first `num_shots` rows of `split`, which must not be the scored split. All `ids` or `rows` are shown if not set.

    Raises:
        `ValueError`: if both `ids` and `rows` are given, neither is given without `split` and `num_shots`, `split` is missing without `rows` or given with them, an id repeats, `num_shots` is set with `rows` or is below 1, or with `ids` isn't below their number.
    """

    split: str | None = None
    ids: tuple[str, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()
    num_shots: int | None = None

    def __post_init__(self) -> None:
        if self.ids and self.rows:
            raise ValueError("Fewshot takes either ids or rows, not both")
        # Not `is None`: `Dataset.load` reads an empty split name as the scored split.
        if not (self.ids or self.rows) and (not self.split or self.num_shots is None):
            raise ValueError("Fewshot takes ids, rows, or a split's first num_shots rows")
        if self.ids and self.split is None:
            raise ValueError("Fewshot ids need a split")
        if self.rows and self.split is not None:
            raise ValueError("Fewshot rows take no split")

        repeated = sorted(shot_id for shot_id, count in Counter(self.ids).items() if count > 1)
        if repeated:
            raise ValueError(f"few-shot ids repeat: {repeated}")

        if self.num_shots is None:
            return
        if self.rows:
            raise ValueError("num_shots drops a doc's own example by id, so it needs ids")
        if self.num_shots < 1:
            raise ValueError("num_shots must be at least 1")
        # One example more than shown, so a doc that is itself an example still gets `num_shots`.
        if self.ids and self.num_shots >= len(self.ids):
            raise ValueError(f"num_shots must be below the {len(self.ids)} examples")


@dataclass(frozen=True, slots=True)
class Choice:
    """
    One answer choice as the model scores it: the log-probability of `continuation` after the few-shot examples and `context`.

    Args:
        context (`str`):
            The doc's prompt for this choice. Most tasks give every choice the same one.
        continuation (`str`):
            Exactly the scored text, leading space included.
    """

    context: str
    continuation: str


# The Traditional Chinese cloze format, `問題：<question>\n答案：<answer>` with no space before the
# answer, which every Chinese task shares. The prefixes are the TMMLU+ paper's (Tam et al. 2024,
# figs. 8 and 9) and C-Eval's, and AGIEval's Chinese template in Simplified characters.
CHINESE_QUESTION_PREFIX = "問題："
CHINESE_ANSWER_PREFIX = "答案："
# The same format for native Simplified Chinese sets, AGIEval's own `问题：` (`答案` is one spelling in
# both scripts).
SIMPLIFIED_QUESTION_PREFIX = "问题："


def cloze(
    question: str,
    answers: Sequence[str],
    *,
    question_prefix: str = "Question: ",
    answer_prefix: str = "Answer:",
    separator: str = " ",
) -> tuple[Choice, ...]:
    """
    Returns cloze choices: each answer is the continuation `"<separator><answer>"` of `"<question_prefix><question>\\n<answer_prefix>"`. The defaults are OLMES's format, `"Question: <question>\\nAnswer:"` and `" <answer>"` (OLMES, sec. 3.1).

    Chinese tasks pass `CHINESE_QUESTION_PREFIX` (or `SIMPLIFIED_QUESTION_PREFIX`), `CHINESE_ANSWER_PREFIX` and `separator=""`. Chinese text has no spaces between words, and a space before the answer often merges into the tokens of its first character and would count in `acc_per_char`.

    Raises:
        `TypeError`: if `answers` is one string. A doc with one answer passes `(answer,)`.
    """
    # A string is a sequence of its characters, which would render one choice per character.
    if isinstance(answers, str):
        raise TypeError("answers must be a sequence of strings; pass (answer,) for one answer")
    context = f"{question_prefix}{question}\n{answer_prefix}"

    return tuple(Choice(context, f"{separator}{answer}") for answer in answers)


@dataclass(frozen=True, slots=True)
class RowFields:
    """
    The dataset columns a task's prediction rows copy, by name, as OLMES's `native_id_field` names the column of a dataset's own id (`oe_eval/tasks/oe_eval_tasks/arc.py`). What a row records changes no request, so the task hash leaves it out.

    Args:
        native_id (`str`, *optional*):
            The column holding the dataset's own id, written as a row's `native_id` where it differs from the doc's `id`.
        subject (`str`, *optional*):
            The column holding the row's subject or category, written as a row's `subject`.
        meta (`tuple[str, ...]`, *optional*):
            Columns of scalars (a string, a number, a bool or null) written under a row's `meta`, such as a difficulty level.
    """

    native_id: str | None = None
    subject: str | None = None
    meta: tuple[str, ...] = ()


# What a row's `meta` holds: JSON scalars only, so a reader can show and filter them as they are,
# as Inspect keeps sample summary metadata to scalars.
type Scalar = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class SourceRow:
    """
    Where a scored doc comes from in its dataset, as its prediction row records it.

    Args:
        split (`str`):
            The dataset split the row is in.
        index (`int`):
            The row's position in `split`, before `keep` drops any.
        doc_hash (`str`):
            lm-evaluation-harness's `doc_hash` of the row as the dataset gives it, the sha256 of `json.dumps(row, indent=2, ensure_ascii=False)` (`lm_eval/evaluator.py`, v0.4.3), so a sample that harness logged for the same row joins on it.
        native_id (`str`, *optional*):
            The dataset's own id, where the task names its column and it differs from the doc's `id`.
        subject (`str`, *optional*):
            The row's subject or category, where the task names its column.
        meta (`dict[str, Scalar]`, *optional*):
            The values of the columns the task names, by column.
    """

    split: str
    index: int
    doc_hash: str
    native_id: str | None = None
    subject: str | None = None
    meta: dict[str, Scalar] = dataclasses.field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MCDoc:
    """
    One multiple-choice question.

    Args:
        id (`str`):
            The question's id in its dataset, unique within a split. [`Fewshot`] picks examples by it, and the predictions file records it.
        choices (`tuple[Choice, ...]`):
            The answer choices, rendered as the model sees them. A task scored only on its gold text, such as a math solution, has one.
        gold (`int`):
            The index of the correct choice in `choices`.
        example (`str`, *optional*):
            The doc's text when another doc shows it as a few-shot example. Its gold choice's context and continuation if not set. Only for tasks whose examples read differently from the scored text, such as HumanEval's.
        source (`SourceRow`, *optional*):
            Where the doc comes from in its dataset. [`MultipleChoiceTask.load`] sets it on every scored doc, and `to_doc` leaves it unset.

    Raises:
        `ValueError`: naming the doc, if `choices` is empty, a choice's continuation is empty, `gold` isn't an index into it, or `example` is an empty string.
    """

    id: str
    choices: tuple[Choice, ...]
    gold: int
    example: str | None = None
    source: SourceRow | None = None

    def __post_init__(self) -> None:
        if not self.choices:
            raise ValueError(f"doc {self.id}: no choices")
        if self.example == "":
            raise ValueError(f"doc {self.id}: an empty example would render as a blank shot")
        # Caught when the doc is built rather than mid-run, where it can't be tokenized. Chinese
        # choices have no leading space, so a blank answer stripped to "" would reach scoring.
        if any(choice.continuation == "" for choice in self.choices):
            raise ValueError(f"doc {self.id}: a choice has an empty continuation, nothing to score")
        if not 0 <= self.gold < len(self.choices):
            raise ValueError(
                f"doc {self.id}: gold {self.gold} is not one of {len(self.choices)} choices"
            )

    @property
    def example_text(self) -> str:
        """The text another doc is shown when this doc is its few-shot example: `example`, or the gold choice's context and continuation."""
        if self.example is not None:
            return self.example
        gold = self.choices[self.gold]

        return gold.context + gold.continuation


@dataclass(frozen=True, slots=True)
class MCRequests:
    """
    A multiple-choice task's requests for a list of docs, and how their scores map back.

    Args:
        docs (`tuple[MCDoc, ...]`):
            The scored docs, in order.
        requests (`tuple[Request, ...]`):
            Each doc's choices in doc order, followed by the same choices after the unconditional context when `has_uncond` is set.
        hash (`str`):
            sha256 of exactly what is scored, as [Results files](results#the-task-hash) defines it.
        has_uncond (`bool`):
            Whether the unconditional requests for pointwise mutual information (PMI) follow the conditional ones.
        description (`str`):
            The task's text before the few-shot examples.
        shots (`tuple[MCDoc, ...]`):
            The task's few-shot examples, in order.
        shown (`tuple[tuple[int, ...], ...]`):
            Per doc, the indices in `shots` of the examples it was shown, in order. A doc's context is `description`, then `shots[i].example_text` and a blank line for each `i`, then its choice's context.
    """

    docs: tuple[MCDoc, ...]
    requests: tuple[Request, ...]
    hash: str
    has_uncond: bool
    description: str
    shots: tuple[MCDoc, ...]
    shown: tuple[tuple[int, ...], ...]

    def choice_scores(self, scores: Scores) -> ChoiceScores:
        """
        Lays `scores` (one per request, in order) out per doc as `[docs, max_choices]`.

        Raises:
            `ValueError`: if there are no docs, or not one request per choice (two with `has_uncond`).
        """
        num_choices = self._check_layout()
        device = scores.logprob.device

        # Each doc's choices are consecutive requests, right after the previous doc's. Cells past
        # a doc's last choice read request 0, and every metric masks them out with `valid`.
        width = max(len(doc.choices) for doc in self.docs)
        rows, valid_rows = [], []
        start = 0
        for doc in self.docs:
            padding = width - len(doc.choices)
            rows.append(list(range(start, start + len(doc.choices))) + [0] * padding)
            valid_rows.append([True] * len(doc.choices) + [False] * padding)
            start += len(doc.choices)
        gather_index = torch.tensor(rows, dtype=torch.int64, device=device)
        valid = torch.tensor(valid_rows, dtype=torch.bool, device=device)

        # Counted on the conditional requests: the unconditional ones repeat the same continuations.
        continuations = [request.continuation for request in self.requests[:num_choices]]
        num_chars = torch.tensor(
            [len(text) for text in continuations], dtype=torch.int64, device=device
        )
        num_bytes = torch.tensor(
            [len(text.encode()) for text in continuations], dtype=torch.int64, device=device
        )
        gold = torch.tensor([doc.gold for doc in self.docs], dtype=torch.int64, device=device)

        logprob_uncond = tokens_cut_uncond = None
        if self.has_uncond:
            # The unconditional requests follow all conditional ones, in the same order.
            logprob_uncond = scores.logprob[gather_index + num_choices]
            tokens_cut_uncond = scores.tokens_cut[gather_index + num_choices]

        return ChoiceScores(
            logprob=scores.logprob[gather_index],
            num_tokens=scores.num_tokens[gather_index],
            num_chars=num_chars[gather_index],
            num_bytes=num_bytes[gather_index],
            valid=valid,
            is_greedy=scores.is_greedy[gather_index],
            gold=gold,
            tokens_cut=scores.tokens_cut[gather_index],
            logprob_uncond=logprob_uncond,
            tokens_cut_uncond=tokens_cut_uncond,
        )

    def truncation(self, scores: Scores) -> Truncation:
        """
        Counts the requests and docs whose contexts `scores` says were cut, copying three numbers to the host once.

        Raises:
            `ValueError`: if there are no docs, or not one request per choice (two with `has_uncond`).
        """
        self._check_layout()
        tokens_cut = scores.tokens_cut
        device = tokens_cut.device

        # The doc of each request. Each doc's choices are consecutive requests, and the
        # unconditional requests follow all conditional ones, in the same order.
        doc_of_request = []
        for position, doc in enumerate(self.docs):
            doc_of_request += [position] * len(doc.choices)
        if self.has_uncond:
            doc_of_request *= 2
        index = torch.tensor(doc_of_request, dtype=torch.int64).to(device, non_blocking=True)

        truncated = tokens_cut > 0
        per_doc = torch.zeros(len(self.docs), dtype=torch.int64, device=device)
        per_doc.index_add_(0, index, truncated.long())
        requests, docs, max_tokens_cut = torch.stack(
            [truncated.sum(), (per_doc > 0).sum(), tokens_cut.max()]
        ).tolist()

        return Truncation(requests=requests, docs=docs, max_tokens_cut=max_tokens_cut)

    def _check_layout(self) -> int:
        """The number of choices over all docs, after checking that there are docs and one request per choice (two with `has_uncond`)."""
        if not self.docs:
            raise ValueError("no docs to score")
        num_choices = sum(len(doc.choices) for doc in self.docs)
        if len(self.requests) != (2 if self.has_uncond else 1) * num_choices:
            raise ValueError(f"{len(self.requests)} requests for {num_choices} choices")

        return num_choices


@dataclass(frozen=True, slots=True)
class MultipleChoiceTask:
    """
    A multiple-choice task scored as OLMES scores it: each choice's continuation after the few-shot examples and the choice's context.

    The context of a request is `description`, then each few-shot example (its gold choice's context and continuation, or its `example`) followed by a blank line, then the scored choice's context. This is OLMES's few-shot format (OLMES, sec. 3.1 and 3.2; `fewshot_context`).

    Args:
        name (`str`):
            The task's registry name.
        dataset (`Dataset`):
            Where the scored rows come from.
        to_doc (`Callable[[dict], MCDoc]`):
            Turns one dataset row into an [`~eval.tasks.MCDoc`], rendering its choices. [`~eval.tasks.cloze`] renders OLMES's cloze format.
        primary_metric (`str`):
            The metric reported first, one of `metrics`.
        fewshot (`Fewshot`, *optional*):
            The few-shot examples, from the same dataset or written out. Zero-shot if not set. A doc isn't shown an example from another split that shows its own text, and with `num_shots` not one with its id, so some docs may see fewer examples than others (see [`Fewshot`]).
        description (`str`, *optional*, defaults to `""`):
            Text before the first few-shot example, such as a subject header.
        unconditional_context (`str`, *optional*, defaults to `"Answer:"`):
            The context for the unconditional scores of pointwise mutual information (PMI). PMI is skipped if `None`. On by default, as in OLMES, whose multiple-choice tasks score every choice after `"Answer:"` too unless a task overrides `unconditioned_prompt` with `None` (`oe_eval/tasks/base_task.py`). That doubles the requests, but the unconditional contexts are short.
        metrics (`tuple[str, ...]`, *optional*):
            The metrics the task reports, from [`~eval.metrics.multiple_choice`]'s names. Every metric the task computes if not set, which leaves out `acc_uncond` when PMI is skipped. `acc_greedy` is only for a [`GoldOnlyTask`].
        keep (`Callable[[dict], bool]`, *optional*):
            Which rows of the scored split are scored, applied before `limit` and `to_doc`, as lm-evaluation-harness's `process_docs` (`lm_eval/api/task.py`, v0.4.3). Every row if not set. Unlike `process_docs`, it doesn't filter the few-shot split: examples are picked by id, so a task lists only rows it wants shown. Like `to_doc`, it isn't in the task hash, but the docs it keeps are.
        row_fields (`RowFields`, *optional*):
            The columns each prediction row copies: the dataset's own id, a subject and scalars under `meta`. None if not set. It isn't in the task hash.
        expand (`Callable[[dict], list[dict]]`, *optional*):
            Turns each row of the scored split into the rows scored, before `keep`, as OLMES makes one CoQA doc of each turn of a story. Each keeps its row's position and `doc_hash`. One row each if not set. Like `to_doc`, it isn't in the task hash, but the docs it makes are.
        sample (`int`, *optional*):
            Scores `random.Random(1234).sample(rows, sample)` of the rows `keep` accepts, in the order drawn, where there are more, as OLMES's `limit` with its default `random_subsample_seed` 1234 draws them (`get_eval_docs` in `oe_eval/tasks/base_task.py`). Applied before `limit`. Every row if not set. It isn't in the task hash, but the docs it draws are.
        about (`str`, *optional*, defaults to `""`):
            One plain sentence for a reader who doesn't know the task: what it measures, on what text, in which language. A run's notes, the eval workflow's log and the docs print it. It changes no request, so the task hash leaves it out. Every registered task has one.

    Raises:
        `ValueError`: if `metrics` is empty or names a metric the task doesn't compute, `primary_metric` isn't reported, `sample` is below 1, a written-out example lacks the `"index"` a `row_index` dataset reads, `fewshot.num_shots` is set on `ids` from a split other than the scored one, or the examples are the scored split's first rows.
    """

    name: str
    dataset: Dataset
    to_doc: Callable[[dict[str, Any]], MCDoc]
    primary_metric: str
    fewshot: Fewshot | None = None
    description: str = ""
    unconditional_context: str | None = "Answer:"
    metrics: tuple[str, ...] | None = None
    keep: Callable[[dict[str, Any]], bool] | None = None
    row_fields: RowFields = RowFields()
    expand: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None
    sample: int | None = None
    about: str = ""

    def __post_init__(self) -> None:
        if self.metrics is not None:
            if not self.metrics:
                raise ValueError(
                    f"{self.name}: metrics is empty; leave it unset to report every computed metric"
                )
            unknown = [name for name in self.metrics if name not in self._computed_metrics]
            if unknown:
                raise ValueError(
                    f"{self.name}: metrics must be among {self._computed_metrics}, got {unknown}"
                )
        if self.primary_metric not in self.reported_metrics:
            raise ValueError(f"{self.name}: primary_metric must be one of {self.reported_metrics}")
        if self.sample is not None and self.sample < 1:
            raise ValueError(f"{self.name}: sample must be at least 1, got {self.sample}")

        if self.fewshot is not None:
            # Written-out examples skip `load`, so they carry the index themselves.
            rows = self.fewshot.rows
            if self.dataset.row_index and any("index" not in row for row in rows):
                raise ValueError(
                    f"{self.name}: row_index needs an index in each written-out example"
                )
            # Ids are unique within a split only. Across splits, a doc that shares an id with an
            # example would lose that example.
            scored_split = self.fewshot.split == self.dataset.split
            if self.fewshot.ids and self.fewshot.num_shots is not None and not scored_split:
                raise ValueError(
                    f"{self.name}: num_shots needs examples from the scored split "
                    f"{self.dataset.split!r}, not {self.fewshot.split!r}"
                )
            # The scored split's first rows would show some docs themselves, and nothing drops them.
            if not (self.fewshot.ids or self.fewshot.rows) and scored_split:
                raise ValueError(f"{self.name}: first rows of the scored split as examples")

    @property
    def reported_metrics(self) -> tuple[str, ...]:
        """The metrics the task reports, in [`~eval.metrics.multiple_choice`]'s order."""
        if self.metrics is None:
            return self._computed_metrics

        return tuple(name for name in self._computed_metrics if name in self.metrics)

    @property
    def _computed_metrics(self) -> tuple[str, ...]:
        """Every metric this task can report: `acc_uncond` needs PMI, and `acc_greedy` compares no choices, so it is [`GoldOnlyTask`]'s."""
        skipped = {"acc_greedy"}
        if self.unconditional_context is None:
            skipped.add("acc_uncond")

        return tuple(name for name in MULTIPLE_CHOICE_METRICS if name not in skipped)

    @property
    def reads(self) -> set[hub.Pair]:
        """The `(subset, split)` pairs of `dataset` that `load` reads: the scored split, and the few-shot split unless the examples are written out. None for a table in the package, which ships with the code and is never staged."""
        if self.dataset.repo == PACKAGE:
            return set()
        splits = [self.dataset.split]
        if self.fewshot is not None and self.fewshot.split is not None:
            splits.append(self.fewshot.split)
        # `Dataset.load` reads a split joined with `+` part by part.
        pairs = set()
        for split in splits:
            pairs |= {(self.dataset.subset, part) for part in split.split("+")}
        return pairs

    def load(self, limit: int | None = None) -> tuple[list[MCDoc], list[MCDoc]]:
        """
        Loads the scored split's rows, as `expand` makes them, that `keep` accepts, drawn by `sample`, keeping the first `limit` (all if `None`), and the few-shot examples. Each doc to score gets its `source`: its row's position, `doc_hash` and the columns `row_fields` names.

        Returns:
            `tuple[list[MCDoc], list[MCDoc]]`: the docs to score, then the few-shot examples.

        Raises:
            `ValueError`: if `limit` is less than 1, the few-shot split has fewer than `num_shots` rows, or a `meta` column holds something other than a scalar.
            `KeyError`: if a few-shot id isn't in its split, or a column `row_fields` names isn't in a row.
        """
        if limit is not None and limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit}")

        # Each row to score with its position in the split and the row as the dataset gives it,
        # which neither `expand` nor `keep` renumbers.
        rows = []
        for index, row in enumerate(self.dataset.load()):
            for scored in self.expand(row) if self.expand is not None else [row]:
                rows.append((index, row, scored))
        if self.keep is not None:
            rows = [(index, row, scored) for index, row, scored in rows if self.keep(scored)]
        # OLMES's draw picks positions by the count alone, so drawing the rows draws its docs.
        if self.sample is not None and len(rows) > self.sample:
            rows = random.Random(1234).sample(rows, self.sample)

        docs = []
        fields = self.row_fields
        for index, original, row in rows[:limit]:
            # Read before `to_doc`, which may change the row it is given.
            # The row as the dataset gives it: `row_index` adds the index, which isn't a column.
            original = dict(original)
            if self.dataset.row_index:
                del original["index"]
            # `default=str` as lm-evaluation-harness's `handle_non_serializable` falls back, so a
            # column JSON can't hold (a timestamp, bytes) doesn't stop scoring; rows of plain
            # values hash exactly as there.
            doc_hash = hashlib.sha256(
                json.dumps(original, indent=2, ensure_ascii=False, default=str).encode()
            ).hexdigest()
            # A null id or subject stays missing, not the string "None".
            native_id = row[fields.native_id] if fields.native_id is not None else None
            subject = row[fields.subject] if fields.subject is not None else None
            # JSON has no NaN or Infinity, so a non-finite value is written as null, as
            # `results.json` writes a non-finite metric.
            meta = {}
            for column in fields.meta:
                value = row[column]
                meta[column] = (
                    None if isinstance(value, float) and not math.isfinite(value) else value
                )

            doc = self.to_doc(row)
            if any(type(value) not in (str, int, float, bool, NoneType) for value in meta.values()):
                raise ValueError(
                    f"{self.name}: doc {doc.id}: meta columns must hold scalars: {meta}"
                )
            source = SourceRow(
                split=self.dataset.split,
                index=index,
                doc_hash=doc_hash,
                native_id=None if native_id is None or str(native_id) == doc.id else str(native_id),
                subject=None if subject is None else str(subject),
                meta=meta,
            )
            docs.append(dataclasses.replace(doc, source=source))

        return docs, self._load_shots()

    def _load_shots(self) -> list[MCDoc]:
        """The few-shot examples in `fewshot`'s order, or none if the task is zero-shot."""
        if self.fewshot is None:
            return []
        if self.fewshot.rows:
            return [self.to_doc(row) for row in self.fewshot.rows]

        rows = self.dataset.load(self.fewshot.split)
        if not self.fewshot.ids:
            # A split's first rows, in its order, as many-shot tasks take a prefix of a fixed list.
            assert self.fewshot.num_shots is not None  # `Fewshot` requires it without ids.
            if len(rows) < self.fewshot.num_shots:
                raise ValueError(
                    f"{self.name}: {self.fewshot.split} has {len(rows)} rows, "
                    f"fewer than num_shots {self.fewshot.num_shots}"
                )
            return [self.to_doc(row) for row in rows[: self.fewshot.num_shots]]

        pool = {doc.id: doc for doc in map(self.to_doc, rows)}

        missing = [shot_id for shot_id in self.fewshot.ids if shot_id not in pool]
        if missing:
            raise KeyError(f"{self.name}: few-shot ids not in {self.fewshot.split}: {missing}")

        return [pool[shot_id] for shot_id in self.fewshot.ids]

    def requests(self, docs: Sequence[MCDoc], shots: Sequence[MCDoc]) -> MCRequests:
        """Builds every request needed to score `docs`, with a hash of exactly what is scored."""
        conditional, shown = [], []
        for doc in docs:
            # `description`, then each example followed by a blank line.
            examples = self._shots_for(doc, shots)
            head = self.description + "".join(f"{shots[i].example_text}\n\n" for i in examples)
            for choice in doc.choices:
                conditional.append(Request(head + choice.context, choice.continuation))
            shown.append(tuple(examples))

        unconditional = []
        if self.unconditional_context is not None:
            for request in conditional:
                unconditional.append(Request(self.unconditional_context, request.continuation))

        # `MCRequests.choice_scores` and `truncation` rely on this order: each doc's choices in
        # turn, then the unconditional requests in the same order.
        requests = tuple(conditional + unconditional)

        return MCRequests(
            docs=tuple(docs),
            requests=requests,
            hash=self._hash(docs, requests),
            has_uncond=self.unconditional_context is not None,
            description=self.description,
            shots=tuple(shots),
            shown=tuple(shown),
        )

    def _shots_for(self, doc: MCDoc, shots: Sequence[MCDoc]) -> list[int]:
        """
        Returns the indices in `shots` of the examples `doc` is shown: those that aren't `doc` itself, and with `num_shots` only the first that many.

        An example from another split is `doc` itself if it shows the text `doc` would show as an example. lm-evaluation-harness drops an example only if its whole dataset row equals the doc's (`lm_eval/api/samplers.py`, v0.4.3), which misses a repeat with its choices reordered. An example from the scored split is `doc` itself only with `num_shots`, if it has the doc's id: OLMES samples one example extra and drops the scored doc (`fewshot_context` in `oe_eval/tasks/base_task.py`).
        """
        shown = list(range(len(shots)))
        if self.fewshot is None:
            return shown

        # A dataset may repeat a doc's question and answer in another split, possibly with the
        # choices reordered, which would show the doc its own answer. Ids aren't compared there:
        # they are unique within a split only.
        if self.fewshot.split is not None and self.fewshot.split != self.dataset.split:
            own = doc.example_text
            shown = [i for i in shown if shots[i].example_text != own]
        # Examples from the scored split are dropped only by `num_shots`: OLMES shows a curated
        # example even to its own doc. A split's first rows are already cut to `num_shots`.
        if self.fewshot.ids and self.fewshot.num_shots is not None:
            shown = [i for i in shown if shots[i].id != doc.id][: self.fewshot.num_shots]

        return shown

    def _hash(self, docs: Sequence[MCDoc], requests: Sequence[Request]) -> str:
        """Returns the sha256 of the definition's data fields, every request and every gold index."""
        # `to_doc`, `keep` and `expand` are functions and can't be serialized, and `sample` only
        # picks rows. What they produce is still covered: every request and gold index below
        # comes from the docs they make, keep and draw.
        # What a prediction row copies changes no request, and leaving it out keeps the hashes. A
        # generative task's `grade` grades, and a behaviour task's `measure` reads, as a metric
        # does, and no metric's code is hashed; `runs_code` only says how it grades. `about` only
        # tells a reader what the task is.
        left_out = (
            "to_doc",
            "keep",
            "row_fields",
            "grade",
            "runs_code",
            "expand",
            "sample",
            "measure",
            "about",
        )
        fields = {
            field.name: getattr(self, field.name)
            for field in dataclasses.fields(self)
            if field.name not in left_out
        }
        # Who may read the rows changes no request, and leaving it out keeps the hashes of tasks
        # defined before the field existed.
        dataset = dataclasses.asdict(self.dataset)
        del dataset["private"]
        fields["dataset"] = dataset
        # `default` turns the nested `Fewshot` dataclass into a dict for `json`.
        digest = hashlib.sha256(
            json.dumps(fields, default=dataclasses.asdict, sort_keys=True).encode()
        )

        for request in requests:
            digest.update(json.dumps([request.context, request.continuation]).encode())
        digest.update(json.dumps([doc.gold for doc in docs]).encode())

        return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class GoldOnlyTask(MultipleChoiceTask):
    """
    A task scored on each doc's gold text alone, such as a math solution or a program (OLMES's `:bpb` tasks) or LAMBADA's last word. It takes the same arguments as [`MultipleChoiceTask`] but `unconditional_context`, which it fixes.

    Each doc has one choice, so an accuracy over choices is always 1 and pointwise mutual information (PMI) has nothing to compare: the task has no unconditional context and can report only `acc_greedy`, whether greedy decoding would produce the gold text, and `bpb`. It reports `bpb` alone unless `metrics` says otherwise.
    """

    primary_metric: str = "bpb"
    unconditional_context: str | None = dataclasses.field(default=None, init=False)
    metrics: tuple[str, ...] | None = ("bpb",)

    @property
    def _computed_metrics(self) -> tuple[str, ...]:
        """The metrics a gold-only doc gives: no accuracy over choices."""
        return ("acc_greedy", "bpb")
