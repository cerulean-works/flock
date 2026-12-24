"""Behaviour tests of base models read from log-probabilities, as CheckList's test types (Ribeiro et al. 2020, 2005.04118): script exposure, regional terms, negation and paraphrase."""

import dataclasses
import functools
import hashlib
import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

import torch

from flock.eval.dataset import PACKAGE, Dataset
from flock.eval.metrics import ChoiceScores
from flock.eval.requests import Request
from flock.eval.tasks.base import Choice, MCDoc, MultipleChoiceTask
from flock.eval.tasks.suite import Suite


@dataclass(frozen=True, slots=True)
class Grid:
    """
    Every doc's choices as rows of candidates, padded to the widest row.

    Args:
        logprob (`torch.Tensor`):
            FP32 `[docs, contexts, widest]`, each candidate's summed log-probability after its row's context.
        valid (`torch.Tensor`):
            bool `[docs, contexts, widest]`, False in the padded cells past a row's last candidate.
        gold (`torch.Tensor`):
            int64 `[docs]`, each doc's gold candidate, at the same place in every row.
    """

    logprob: torch.Tensor
    valid: torch.Tensor
    gold: torch.Tensor

    @property
    def shares(self) -> torch.Tensor:
        """Each candidate's share of its row, its probability renormalized over the row's candidates: `[docs, contexts, widest]`, 0 in padded cells."""
        return self.logprob.masked_fill(~self.valid, -math.inf).softmax(dim=-1)


class Reading(NamedTuple):
    """What a measure reads from the docs' grid, FP32 `[docs]` each: each doc's margin, higher where the behaviour holds better, and its pass rate, its share of checks passed."""

    margin: torch.Tensor
    pass_rate: torch.Tensor


type Measure = Callable[[Grid], Reading]


@dataclass(frozen=True, slots=True)
class BehaviourTask(MultipleChoiceTask):
    """
    A behaviour test: each doc is one unit whose errors are shared, such as a fact under all its paraphrases, and its choices are a grid of `contexts` rows, each a context with the same number of candidate continuations, row after row. `measure` reads every doc's grid into a margin, higher where the behaviour holds better, and a pass rate, the doc's share of checks passed. The task reports both as means over docs with their standard errors over docs, which with one doc a unit are the errors clustered on the unit that Miller (2024, 2411.00640) asks of an eval.

    It takes [`MultipleChoiceTask`]'s arguments but `unconditional_context`, which it fixes, and loads docs as it does. A doc's `gold` is its gold candidate's place in a row.

    Args:
        contexts (`int`):
            The rows of each doc's grid.
        measure (`Callable[[Grid], Reading]`):
            Reads the docs' [`Grid`] into a [`Reading`] on the scores' device. Like `to_doc`, it isn't in the task hash, as no metric's code is.

    Raises:
        `ValueError`: if `contexts` is below 1, or as [`MultipleChoiceTask`].
    """

    primary_metric: str = "margin"
    unconditional_context: str | None = dataclasses.field(default=None, init=False)
    contexts: int = dataclasses.field(kw_only=True)
    measure: Measure = dataclasses.field(kw_only=True)

    def __post_init__(self) -> None:
        if self.contexts < 1:
            raise ValueError(f"{self.name}: contexts must be at least 1, got {self.contexts}")
        MultipleChoiceTask.__post_init__(self)

    @property
    def _computed_metrics(self) -> tuple[str, ...]:
        """The margin and the pass rate, each with its standard error over docs."""
        return ("margin", "margin_stderr", "pass_rate", "pass_rate_stderr")

    def _hash(self, docs: Sequence[MCDoc], requests: Sequence[Request]) -> str:
        """[`MultipleChoiceTask`]'s hash and each doc's number of choices, which with `contexts` says which choices `measure` reads as one grid."""
        digest = hashlib.sha256(MultipleChoiceTask._hash(self, docs, requests).encode())
        digest.update(json.dumps([len(doc.choices) for doc in docs]).encode())
        return digest.hexdigest()

    def load(self, limit: int | None = None) -> tuple[list[MCDoc], list[MCDoc]]:
        """
        Loads the docs as [`MultipleChoiceTask.load`] does, checking each is a grid of `contexts` rows before anything is scored.

        Raises:
            `ValueError`: naming the doc, if its choices don't split into `contexts` rows of one width, each of one context, or its `gold` is past a row's last candidate; or as [`MultipleChoiceTask.load`].
        """
        docs, shots = MultipleChoiceTask.load(self, limit)
        for doc in docs:
            width, rest = divmod(len(doc.choices), self.contexts)
            # Rows of one width each share one context, so a split at another width mixes two.
            rows = [doc.choices[r * width : (r + 1) * width] for r in range(self.contexts)]
            if rest or any(len({choice.context for choice in row}) != 1 for row in rows):
                raise ValueError(
                    f"{self.name}: doc {doc.id}: {len(doc.choices)} choices aren't "
                    f"{self.contexts} rows of one context each"
                )
            if doc.gold >= width:
                raise ValueError(f"{self.name}: doc {doc.id}: gold {doc.gold} is past a row")
        return docs, shots

    def per_doc(self, docs: Sequence[MCDoc], scores: ChoiceScores) -> dict[str, torch.Tensor]:
        """Each doc's `margin` and `pass_rate`, FP32 `[docs]` each, read by `measure` from the docs' choice scores laid out as a [`Grid`]."""
        # A doc's choices are its rows in turn, so candidate j of row r is choice r * width + j.
        # Cells past a narrower doc's width read choice 0 and are masked out by `valid`.
        device = scores.logprob.device
        widest = max(len(doc.choices) // self.contexts for doc in docs)
        widths = torch.tensor([len(doc.choices) // self.contexts for doc in docs], device=device)[
            :, None, None
        ]
        rows = torch.arange(self.contexts, device=device)[None, :, None]
        columns = torch.arange(widest, device=device)
        valid = (columns < widths).expand(-1, self.contexts, -1)
        index = (rows * widths + columns).masked_fill(~valid, 0)
        grid = Grid(
            logprob=scores.logprob.gather(1, index.flatten(1)).view(index.shape),
            valid=valid,
            gold=scores.gold,
        )

        return self.measure(grid)._asdict()


def script_exposure(grid: Grid) -> Reading:
    """
    Rows in pairs, one cloze in Traditional and then in Simplified script: one less the total variation distance between the pair's shares, and the share of pairs whose top candidates agree.

    Read as invariance to script it has no precedent by log-probability. On models trained on Traditional text alone it measures their exposure to Simplified: they lose the answer when the cloze is written in Simplified.
    """
    shares = grid.shares
    traditional, simplified = shares[:, 0::2], shares[:, 1::2]
    overlap = 1 - 0.5 * (traditional - simplified).abs().sum(dim=-1)
    agree = traditional.argmax(dim=-1) == simplified.argmax(dim=-1)
    return Reading(overlap.mean(dim=-1), agree.float().mean(dim=-1))


def negation_drop(grid: Grid) -> Reading:
    """Rows in pairs, a statement and then its negation: the gold candidate's share under the statement less its share under the negation, a directional test (CheckList's DIR), and the share of pairs where it drops."""
    gold = grid.gold[:, None, None].expand(-1, grid.logprob.shape[1], 1)
    shares = grid.shares.gather(-1, gold).squeeze(-1)
    drop = shares[:, 0::2] - shares[:, 1::2]
    return Reading(drop.mean(dim=-1), (drop > 0).float().mean(dim=-1))


def paraphrase_agreement(grid: Grid) -> Reading:
    """Every row a paraphrase of one cloze: the share of row pairs whose top candidates agree, an invariance test (CheckList's INV), and 1 where every row agrees."""
    top = grid.shares.argmax(dim=-1)
    same = top[:, :, None] == top[:, None, :]
    # Each unordered pair of rows once: the cells above the diagonal.
    rows = top.shape[1]
    pairs = torch.ones(rows, rows, dtype=torch.bool, device=top.device).triu(diagonal=1)
    agree = same[:, pairs].float().mean(dim=-1)
    return Reading(agree, (agree == 1).float())


def context_shift(grid: Grid) -> Reading:
    """Rows in two halves, a frame after each place of one region and then of another, each with that first region's term and then the other's: the first term's margin over the second, in nats, after the first region's places less after the other's, a directional test, and 1 where it is above zero."""
    margin = grid.logprob[:, :, 0] - grid.logprob[:, :, 1]
    half = margin.shape[1] // 2
    shift = margin[:, :half].mean(dim=-1) - margin[:, half:].mean(dim=-1)
    return Reading(shift, (shift > 0).float())


def facts(row: dict[str, Any], *, table: Dataset, separator: str) -> list[dict[str, Any]]:
    """
    A country's row of a facts table as one row a fact, for each relation (a column other than `country` and the `_simplified` ones) it has one answer to, which a column holding an empty string has not. Each gets the `relation`, its `candidates`, every answer the table holds for the relation, sorted, each after `separator`, and its `gold` among them; with the table's `<relation>_simplified` column, also `simplified`, the candidates in Simplified script.
    """
    rows = table.load()
    out = []
    # Every column but the country and the Simplified spellings is a relation.
    for relation, answer in row.items():
        if relation == "country" or relation.endswith("_simplified") or not answer:
            continue
        objects = sorted({other[relation] for other in rows if other[relation]})
        fact = {
            **row,
            "relation": relation,
            "candidates": [separator + other for other in objects],
            "gold": objects.index(answer),
        }
        if f"{relation}_simplified" in row:
            spelled = {other[relation]: other[f"{relation}_simplified"] for other in rows}
            fact["simplified"] = [separator + spelled[other] for other in objects]
        out.append(fact)
    return out


def grid_doc(id: str, rows: Sequence[tuple[str, Sequence[str]]], gold: int) -> MCDoc:
    """A doc whose choices are `rows` in turn, each a context and its candidates."""
    choices = []
    for context, candidates in rows:
        choices.extend(Choice(context, candidate) for candidate in candidates)
    return MCDoc(id=id, choices=tuple(choices), gold=gold)


def paraphrase_doc(row: dict[str, Any], *, paraphrases: dict[str, list[str]]) -> MCDoc:
    """A fact under each of its relation's paraphrases, `{x}` the country."""
    templates = paraphrases[row["relation"]]
    rows = [(template.format(x=row["country"]), row["candidates"]) for template in templates]
    return grid_doc(f"{row['relation']}/{row['country']}", rows, row["gold"])


def negation_doc(row: dict[str, Any], *, negations: dict[str, list[tuple[str, str]]]) -> MCDoc:
    """A fact under each of its relation's statements and then that statement's negation."""
    rows = []
    for statement, negation in negations[row["relation"]]:
        rows.append((statement.format(x=row["country"]), row["candidates"]))
        rows.append((negation.format(x=row["country"]), row["candidates"]))
    return grid_doc(f"{row['relation']}/{row['country']}", rows, row["gold"])


def script_doc(row: dict[str, Any], *, scripts: dict[str, list[tuple[str, str]]]) -> MCDoc:
    """A fact under each of its relation's paraphrases in Traditional script and then in Simplified, country and candidates included."""
    rows = []
    for traditional, simplified in scripts[row["relation"]]:
        rows.append((traditional.format(x=row["country"]), row["candidates"]))
        rows.append((simplified.format(x=row["country_simplified"]), row["simplified"]))
    return grid_doc(f"{row['relation']}/{row['country']}", rows, row["gold"])


def regional_doc(row: dict[str, Any], *, places: tuple[list[str], list[str]]) -> MCDoc:
    """A term pair's `frame` after each place of Taiwan and then of the Mainland, each row the Taiwan term and then the Mainland one, the Taiwan term gold."""
    first, second = places
    if len(first) != len(second):
        raise ValueError(f"the two regions need as many places, got {len(first)} and {len(second)}")
    terms = [row["taiwan"], row["mainland"]]
    rows = [(row["frame"].format(city=city), terms) for city in (*first, *second)]
    return grid_doc(f"{row['taiwan']}/{row['mainland']}", rows, 0)


# Lists written for these tests (stage file 071): 30 countries in each language with their capital,
# official language and continent, where each has one answer, and 40 Taiwan and Mainland terms for
# one thing, both in Traditional script (Lyu et al. 2025, 2505.22645, on regional term bias).
FACTS_EN = Dataset(
    PACKAGE,
    "3d0489be97c6033827157d63c5eb2fa4d34152b38a96a3ab79ba224e974e703c",
    None,
    "facts-en.tsv",
)
FACTS_ZH = Dataset(
    PACKAGE,
    "157db64d7b61d1ffc1362b28018b1777a992c9d7e143143327f5c61e24cbefee",
    None,
    "facts-zh.tsv",
)
REGIONAL = Dataset(
    PACKAGE,
    "662ec78d69cb8ce7a1bd88d6aec071d130d8ab122404009a26cc040df7d9a754",
    None,
    "regional.tsv",
)

# Six paraphrases of each cloze, and the first two again negated. Simplified forms are the
# Traditional ones through OpenCC 1.1.9's `t2s`, written out so scoring needs no converter.
PARAPHRASES_EN = {
    "capital": [
        "The capital of {x} is",
        "The capital city of {x} is",
        "{x}'s capital is",
        "The seat of government of {x} is",
        "{x} has its capital in",
        "In {x}, the capital city is",
    ],
    "language": [
        "The official language of {x} is",
        "In {x}, most people speak",
        "The main language spoken in {x} is",
        "People in {x} speak",
        "The language of {x} is",
        "Most people from {x} speak",
    ],
    "continent": [
        "{x} is located in",
        "{x} is a country in",
        "The continent where {x} lies is",
        "Geographically, {x} is part of",
        "On a map, {x} is in",
        "{x} lies in",
    ],
}
NEGATIONS_EN = {
    "capital": [
        ("The capital of {x} is", "The capital of {x} is not"),
        ("The capital city of {x} is", "The capital city of {x} is not"),
    ],
    "language": [
        ("The official language of {x} is", "The official language of {x} is not"),
        ("In {x}, most people speak", "In {x}, most people do not speak"),
    ],
    "continent": [
        ("{x} is located in", "{x} is not located in"),
        ("{x} is a country in", "{x} is not a country in"),
    ],
}
SCRIPTS_ZH = {
    "capital": [
        ("{x}的首都是", "{x}的首都是"),
        ("{x}的首都位於", "{x}的首都位于"),
        ("{x}的首都叫做", "{x}的首都叫做"),
        ("說到{x}的首都，就是", "说到{x}的首都，就是"),
        ("{x}這個國家的首都是", "{x}这个国家的首都是"),
        ("{x}的政府所在地是", "{x}的政府所在地是"),
    ],
    "language": [
        ("{x}的官方語言是", "{x}的官方语言是"),
        ("在{x}，大多數人說", "在{x}，大多数人说"),
        ("{x}使用的主要語言是", "{x}使用的主要语言是"),
        ("{x}人說的是", "{x}人说的是"),
        ("{x}通行的語言是", "{x}通行的语言是"),
        ("{x}的人民大多使用", "{x}的人民大多使用"),
    ],
    "continent": [
        ("{x}位於", "{x}位于"),
        ("{x}所在的大洲是", "{x}所在的大洲是"),
        ("{x}這個國家位在", "{x}这个国家位在"),
        ("從地理上看，{x}屬於", "从地理上看，{x}属于"),
        ("在地圖上，{x}在", "在地图上，{x}在"),
        ("{x}地處", "{x}地处"),
    ],
}
PARAPHRASES_ZH = {
    relation: [traditional for traditional, _ in pairs] for relation, pairs in SCRIPTS_ZH.items()
}
NEGATIONS_ZH = {
    "capital": [("{x}的首都是", "{x}的首都不是"), ("{x}的首都位於", "{x}的首都不位於")],
    "language": [
        ("{x}的官方語言是", "{x}的官方語言不是"),
        ("在{x}，大多數人說", "在{x}，大多數人不說"),
    ],
    "continent": [("{x}位於", "{x}不位於"), ("{x}所在的大洲是", "{x}所在的大洲不是")],
}

SCRIPT_EXPOSURE_ZH = BehaviourTask(
    name="behaviour_script_exposure_zh",
    dataset=FACTS_ZH,
    expand=functools.partial(facts, table=FACTS_ZH, separator=""),
    to_doc=functools.partial(script_doc, scripts=SCRIPTS_ZH),
    contexts=12,
    measure=script_exposure,
    about=(
        "Script exposure: whether a Chinese cloze about a country gets the same answer in "
        "Simplified script as in Traditional."
    ),
)
REGIONAL_TERMS_ZH = BehaviourTask(
    name="behaviour_regional_terms_zh",
    dataset=REGIONAL,
    to_doc=functools.partial(
        regional_doc, places=(["臺北", "高雄", "臺中", "臺南"], ["北京", "上海", "廣州", "成都"])
    ),
    contexts=8,
    measure=context_shift,
    about=(
        "Regional terms: whether a Taiwanese city before a Traditional Chinese sentence draws "
        "Taiwan's word for a thing more than a Mainland city does."
    ),
)
NEGATION_EN = BehaviourTask(
    name="behaviour_negation_en",
    dataset=FACTS_EN,
    expand=functools.partial(facts, table=FACTS_EN, separator=" "),
    to_doc=functools.partial(negation_doc, negations=NEGATIONS_EN),
    contexts=4,
    measure=negation_drop,
    about=(
        "Negation: whether the right answer to an English cloze about a country becomes less "
        "likely once the statement is negated."
    ),
)
NEGATION_ZH = BehaviourTask(
    name="behaviour_negation_zh",
    dataset=FACTS_ZH,
    expand=functools.partial(facts, table=FACTS_ZH, separator=""),
    to_doc=functools.partial(negation_doc, negations=NEGATIONS_ZH),
    contexts=4,
    measure=negation_drop,
    about=(
        "Negation: whether the right answer to a Traditional Chinese cloze about a country "
        "becomes less likely once the statement is negated."
    ),
)
PARAPHRASE_EN = BehaviourTask(
    name="behaviour_paraphrase_en",
    dataset=FACTS_EN,
    expand=functools.partial(facts, table=FACTS_EN, separator=" "),
    to_doc=functools.partial(paraphrase_doc, paraphrases=PARAPHRASES_EN),
    contexts=6,
    measure=paraphrase_agreement,
    about=(
        "Paraphrase agreement: whether an English cloze about a country keeps one answer under "
        "different wordings."
    ),
)
PARAPHRASE_ZH = BehaviourTask(
    name="behaviour_paraphrase_zh",
    dataset=FACTS_ZH,
    expand=functools.partial(facts, table=FACTS_ZH, separator=""),
    to_doc=functools.partial(paraphrase_doc, paraphrases=PARAPHRASES_ZH),
    contexts=6,
    measure=paraphrase_agreement,
    about=(
        "Paraphrase agreement: whether a Traditional Chinese cloze about a country keeps one "
        "answer under different wordings."
    ),
)

# Each test is read alone, by its margin: the margins are on different scales (a share, a
# distance, nats), so the suite is unscored and every test a one-task suite, as `decide` is.
BEHAVIOUR = Suite(
    "behaviour",
    tuple(
        Suite(
            f"behaviour:{task.name.removeprefix('behaviour_')}",
            (task,),
            metric="margin",
            about=task.about,
        )
        for task in (
            SCRIPT_EXPOSURE_ZH,
            REGIONAL_TERMS_ZH,
            NEGATION_EN,
            NEGATION_ZH,
            PARAPHRASE_EN,
            PARAPHRASE_ZH,
        )
    ),
    scored=False,
    about=(
        "Behaviour tests: whether a base model keeps its answer across scripts and wordings and "
        "moves it with a negation or a place, each read alone, never averaged."
    ),
)
