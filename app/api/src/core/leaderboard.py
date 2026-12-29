import math
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched
from typing import Any, ClassVar, Literal

import numpy as np

from app.api.src import telemetry
from app.api.src.core.history import History
from app.api.src.core.models import display
from app.api.src.core.store import RUN_COLUMNS, Org, Run, Store
from app.api.src.utils import loads_lenient
from flock.eval.results import lower_is_better
from flock.eval.results import scale as metric_scale

log = telemetry.logger(__name__)

# The settings an eval run was scored under that make it one instrument with others (D212).
INSTRUMENT = ("dtype", "attention", "sdpa_backend", "batch_tokens")
# The tiers of ``flock.eval`` (``decide``, ``report``, ``topics``, ``behaviour``): a part of one,
# ``report:zh:mathematics``, is a default column only on a board of that tier (D281).
TIERS = ("decide", "report", "topics", "behaviour")
# Suites shown for reference and never compared (D281): off by default and out of every mean
# rank, as held-out ones are.
REFERENCE = ("ceval",)


@dataclass
class Scored:
    """One pinned run's eval scores as the leaderboard reads them (D253): an eval run's summary
    and config as ``flock eval log`` writes them, or a training run's in-loop evals at one step,
    with ``eval/`` dropped from their keys and its ``validation`` config in their place.

    ``scores`` holds ``<task>/<metric>`` and ``suites/<suite>``, finite values only.
    """

    project: str
    run: str
    name: str
    created_at: float
    source: Literal["eval", "training"]
    # The model the run scored (E10): an eval run's model ref, or the training run itself.
    model: str
    scores: dict[str, float]
    members: dict[str, list[str]]
    suite_hashes: dict[str, str]
    task_hashes: dict[str, str]
    settings: dict[str, Any]
    # The run's state, so a training row says whether it is still training.
    state: str = "finished"
    step: int | None = None
    pinned_by: dict[str, Any] | None = None
    pinned_at: float = 0.0
    # The boards its config names (D279), and whether a member also added it by hand.
    declared: list[str] = field(default_factory=list)
    added: bool = True
    # An eval run of a registry checkpoint: the project, run and step of the training run that
    # saved the version its config names now (D283).
    saved: tuple[str, str, int] | None = None
    # Each suite's scale once ``SuiteScales`` has read it: the scores and members decide it alone.
    scales: dict[str, str | None] = field(default_factory=dict)

    @property
    def verified(self) -> bool:
        """Whether every task and suite behind its scores names the docs it was scored on: a
        hash of each (D254). Older training runs logged none."""
        for key in self.scores:
            kind, _, name = key.rpartition("/")
            if kind == "suites" and name not in self.suite_hashes:
                return False
            if kind != "suites" and kind not in self.task_hashes:
                return False
        return bool(self.scores)

    def hash_of(self, column: str) -> str | None:
        """The hash its value in ``column`` was scored under: a suite's, or a task's."""
        if "/" in column:
            return self.task_hashes.get(column.rpartition("/")[0])
        return self.suite_hashes.get(column)

    def column_value(self, column: str) -> float | None:
        return self.scores.get(column if "/" in column else f"suites/{column}")


def provenance(config: Mapping[str, Any]) -> tuple[dict, dict, dict]:
    """A config's ``suite_members``, ``suite_hashes`` and ``task_hashes`` as ``flock eval log``
    writes them, keeping only entries of their shape: a run's config is anything its script
    logged, and one odd value must leave the row unverified, not the leaderboard unreadable."""
    members, suite_hashes, task_hashes = {}, {}, {}
    found = config.get("suite_members")
    for suite, names in found.items() if isinstance(found, dict) else []:
        if isinstance(names, list) and all(isinstance(name, str) for name in names):
            members[suite] = names
    for found, kept in (
        (config.get("suite_hashes"), suite_hashes),
        (config.get("task_hashes"), task_hashes),
    ):
        for name, value in found.items() if isinstance(found, dict) else []:
            if isinstance(value, str):
                kept[name] = value
    return members, suite_hashes, task_hashes


def heldout(suites: Iterable[str], members: Mapping[str, Sequence[str]]) -> set[str]:
    """The held-out suites among ``suites``, with every suite and task ``members`` lists under
    them. They are OLMo 3's held-out benchmarks (2512.13961), ``flock.eval``'s suite
    ``heldout`` and its ``heldout:<name>`` members: reported beside the others and never used
    for a decision, so the app shows them only when asked and never counts them in a mean rank
    (040)."""
    named = [suite for suite in suites if suite == "heldout" or suite.startswith("heldout:")]
    return with_members(named, members)


def with_members(names: Iterable[str], members: Mapping[str, Sequence[str]]) -> set[str]:
    """``names`` with every suite and task ``members`` lists under them."""
    todo = list(names)
    found = set()
    while todo:
        name = todo.pop()
        # Each name opened once: an uploaded config may nest suites in a loop.
        if name not in found:
            found.add(name)
            todo.extend(members.get(name, ()))
    return found


def eval_scored(run: Run, config: dict[str, Any], summary: dict[str, Any]) -> Scored:
    """An eval run's scores as ``flock eval log`` logged them: every ``<task>/<metric>`` and
    ``suites/<suite>`` of its summary, and its config's hashes and settings."""
    scores = {}
    for key, value in summary.items():
        # Finite numbers only: a written file holds a diverged score as null.
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if "/" in key and not key.startswith("_") and number and math.isfinite(value):
            scores[key] = float(value)
    # The model ref and its digest when the run names one (E10): checkpoints of one model are
    # different weights.
    ref = config.get("model")
    if config.get("model_org") and config.get("model_project") and config.get("model_path"):
        ref = f"{config['model_org']}/{config['model_project']}/{config['model_path']}"
    digest = config.get("model_digest")
    settings_keys = (*INSTRUMENT, "device", "add_bos", "max_length", "model")
    members, suite_hashes, task_hashes = provenance(config)
    return Scored(
        project=run.project.name,
        run=run.name,
        name=str(config.get("model") or run.display_name or run.name),
        created_at=run.created_at,
        source="eval",
        model=f"{ref}@{digest}" if digest else str(ref or f"run:{run.path}"),
        scores=scores,
        members=members,
        suite_hashes=suite_hashes,
        task_hashes=task_hashes,
        settings={key: config[key] for key in settings_keys if key in config},
        state=run.state,
    )


@dataclass
class EvalStep:
    """A training run's scores at one eval step, each with the history row (wandb's
    ``_step``) it came from, None when not logged: a run resumed from an earlier checkpoint
    evaluates a step again, and only the row tells the two apart."""

    values: dict[str, float] = field(default_factory=dict)
    rows: dict[str, int | None] = field(default_factory=dict)

    @property
    def row(self) -> int | None:
        """The earliest row any of its scores came from, or None if one's is unknown: a score
        kept from before a rewind must not pass for a later one."""
        rows = list(self.rows.values())
        return None if not rows or None in rows else min(row for row in rows if row is not None)


def training_scored(run: Run, config: dict[str, Any], step: int, found: EvalStep) -> Scored:
    """A training run's in-loop evals at ``step`` (E2): ``eval/<task>/<metric>`` read as
    ``<task>/<metric>``, with the ``validation`` config the Trainer writes (E3) when the
    scores' row is at or after its ``since_row``. Without one, as on older runs or scores
    logged before a resume changed it, its limit, dtype and batch tokens come from its Trainer
    config, unverified."""
    logged = config.get("validation")
    since_row = logged.get("since_row") if isinstance(logged, dict) else None
    holds = (
        isinstance(since_row, int)
        and not isinstance(since_row, bool)
        and found.row is not None
        and found.row >= since_row
    )
    validation: dict[str, Any] = logged if holds and isinstance(logged, dict) else {}
    dtype = validation.get("dtype", config.get("model_dtype"))
    members, suite_hashes, task_hashes = provenance(validation)
    return Scored(
        project=run.project.name,
        run=run.name,
        name=run.display_name or run.name,
        created_at=run.created_at,
        source="training",
        model=f"run:{run.path}",
        scores=found.values,
        members=members,
        suite_hashes=suite_hashes,
        task_hashes=task_hashes,
        settings={
            "limit": validation.get("limit", config.get("validation_limit")),
            "dtype": dtype.removeprefix("torch.") if isinstance(dtype, str) else dtype,
            "batch_tokens": validation.get("batch_tokens", config.get("validation_batch_tokens")),
        },
        state=run.state,
        step=step,
    )


def eval_steps(history: History) -> dict[int, EvalStep]:
    """The values a training run logged under ``eval/`` by step, read as ``<task>/<metric>``
    and ``suites/<suite>`` (E4). A step is the row's ``global_step``, as the Trainer logs it
    beside its evals, else its ``_step``; a step logged twice keeps its last values."""
    steps: dict[int, EvalStep] = {}
    # A run logs its evals together, so most metrics share their rows: each set is placed once.
    placed: dict[bytes, tuple[list[float], list[float]]] = {}
    keys = history.keys()
    for key in keys:
        series = history.get(key) if key.startswith("eval/") else None
        if series is None or series.n == 0:
            continue
        same_rows = series.rows.tobytes()
        if same_rows not in placed:
            rows = history.x_at("_step", series.rows)
            xs = history.x_at("global_step", series.rows)
            # History keeps infinities too: a step that isn't finite is no step.
            placed[same_rows] = np.where(np.isfinite(xs), xs, rows).tolist(), rows.tolist()
        for x, row, value in zip(*placed[same_rows], series.vals.tolist(), strict=True):
            if not math.isfinite(x) or not math.isfinite(value):
                continue
            found = steps.setdefault(int(x), EvalStep())
            found.values[key.removeprefix("eval/")] = value
            found.rows[key.removeprefix("eval/")] = int(row) if math.isfinite(row) else None
    return dict(sorted(steps.items()))


@dataclass(frozen=True)
class Board:
    """A named board of the org (D278): the runs that name it in their config or that a member
    added to it, on the columns of ``suite`` and ordered by ``key``, a suite's name or a task's
    metric as ``<task>/<metric>``."""

    pk: int
    name: str
    suite: str
    key: str


@dataclass
class Column:
    key: str
    scale: str | None
    hash: str | None
    children: list[str] = field(default_factory=list)

    @property
    def lower(self) -> bool:
        return self.scale is not None and lower_is_better(self.scale)


def most_common(entries: Iterable[Scored], value_of: Callable[[Scored], Any]) -> Any:
    """The value most entries hold, None aside; a tie goes to the oldest entry's (D212)."""
    counts: dict[Any, tuple[int, float]] = {}
    for entry in entries:
        value = value_of(entry)
        if value is None:
            continue
        n, oldest = counts.get(value, (0, entry.created_at))
        counts[value] = (n + 1, min(oldest, entry.created_at))
    best = None
    for value, (n, oldest) in counts.items():
        if (
            best is None
            or n > counts[best][0]
            or (n == counts[best][0] and oldest < counts[best][1])
        ):
            best = value
    return best


class SuiteScales:
    """The scale of each suite's score on each entry, read from its members as the Evals preset
    reads it (D211): a scale fits exactly when the score is the mean of the members' values of
    its metric (a member suite's score when its scale is the same), up to float rounding; for
    accuracy, one ``acc_*`` metric for every member task. Exactly one exact fit decides. With
    none, the score reads as accuracy when it lies within what the means of the members'
    accuracies allow, since a task's primary accuracy isn't logged. With none still, a suite
    of suites that share one lower-is-better scale is on it, as a flat suite is, whose score
    is no mean of its members. A suite that holds itself has no scale."""

    ACCURACY: ClassVar[re.Pattern[str]] = re.compile(r"^(.+)/(acc[^/]*)$")
    # The scales other than accuracy a suite's mean can be on, lower is better.
    LOWER: ClassVar[tuple[str, ...]] = ("bpb", "loss_per_token", "perplexity")

    def __init__(self) -> None:
        # Each entry's accuracies by task (`acc_raw`, `acc_per_char`, ...), read once.
        self.accuracies: dict[int, dict[str, dict[str, float]]] = {}

    def of(self, entry: Scored, suite: str) -> str | None:
        # A suite met again while its own scale is being read lists itself: no scale.
        if suite in entry.scales:
            return entry.scales[suite]
        entry.scales[suite] = None
        members = entry.members.get(suite)
        score = entry.scores.get(f"suites/{suite}")
        if not isinstance(members, list) or not members or score is None:
            return None

        def near(low: float, high: float) -> bool:
            slack = 1e-9 * max(1.0, abs(score))
            return low - slack <= score <= high + slack

        fits = []
        for suite_scale in self.LOWER:
            values = []
            for member in members:
                if member in entry.members:
                    same = self.of(entry, member) == suite_scale
                    values.append(entry.scores.get(f"suites/{member}") if same else None)
                elif suite_scale == "bpb":
                    bpb = entry.scores.get(f"{member}/bpb")
                    values.append(
                        bpb if bpb is not None else entry.scores.get(f"{member}/bits_per_byte")
                    )
                else:
                    values.append(entry.scores.get(f"{member}/{suite_scale}"))
            if values and all(v is not None for v in values):
                mean = sum(v for v in values if v is not None) / len(values)
                if near(mean, mean):
                    fits.append(suite_scale)

        # Each member's accuracies by metric; a member accuracy suite's score stands for any
        # metric (`*`). A member with none leaves accuracy out.
        if id(entry) not in self.accuracies:
            by_task: dict[str, dict[str, float]] = {}
            for key, value in entry.scores.items():
                match = self.ACCURACY.match(key)
                if match:
                    by_task.setdefault(match[1], {})[match[2]] = value
            self.accuracies[id(entry)] = by_task
        by_member: list[dict[str, float]] = []
        for member in members:
            if member in entry.members:
                value = entry.scores.get(f"suites/{member}")
                is_accuracy = self.of(entry, member) == "accuracy"
                by_member.append({"*": value} if is_accuracy and value is not None else {})
            else:
                by_member.append(self.accuracies[id(entry)].get(member, {}))
        if all(by_member):
            exact = False
            for name in {name for metrics in by_member for name in metrics}:
                values = [metrics.get(name, metrics.get("*")) for metrics in by_member]
                if all(v is not None for v in values):
                    mean = sum(v for v in values if v is not None) / len(values)
                    exact = exact or near(mean, mean)
            # Bounds only where nothing fits exactly: they are wide, and bits per byte can lie
            # in them.
            low = sum(min(metrics.values()) for metrics in by_member) / len(members)
            high = sum(max(metrics.values()) for metrics in by_member) / len(members)
            if exact or (not fits and near(low, high)):
                fits.append("accuracy")

        # A flat suite (eval's ``Suite.flat``, ``paloma``) is the mean of every task under it,
        # which is no mean of member suites of unequal size. A scored suite's members
        # share one scale, so where nothing fits it is on the scale its member suites share.
        if not fits and all(member in entry.members for member in members):
            shared = {self.of(entry, member) for member in members}
            only = next(iter(shared))
            if len(shared) == 1 and only in self.LOWER:
                fits.append(only)

        found = fits[0] if len(fits) == 1 else None
        entry.scales[suite] = found
        return found


def leaderboard(
    entries: list[Scored],
    headline: list[str] | None,
    board: Board | None = None,
    values: bool = True,
) -> dict[str, Any]:
    """The org leaderboard over its pinned runs (D252 to D256), ready to send: one row per
    model at its newest comparable run, its older runs nested; columns, ranks and mean ranks as
    the Evals preset makes them (D211 to D213); in-loop rows always ranked (E11); eval runs on
    other settings hidden and unranked (D212); held-out columns shown only when the headline
    names them and never in a mean rank (040). With ``board``, its runs on its suite's columns
    in place of the headline, best in its key column first (D280). ``values`` off leaves out
    every row's full scores, most of the answer's size."""
    # One instrument: the settings most eval runs share, taken whole. In-loop rows are exempt
    # and carry their own settings instead.
    evals = [entry for entry in entries if entry.source == "eval"]

    def settings_of(entry: Scored) -> tuple[str, ...]:
        return tuple(repr(entry.settings.get(key)) for key in INSTRUMENT)

    usual = most_common(evals, settings_of)
    usual_entry = next((entry for entry in evals if settings_of(entry) == usual), None)
    differs: dict[int, list[str]] = {}
    for entry in entries:
        settings = settings_of(entry)
        differs[id(entry)] = (
            [key for key, a, b in zip(INSTRUMENT, settings, usual, strict=True) if a != b]
            if entry.source == "eval" and usual is not None
            else []
        )

    # One row per model (E10): its newest run on the usual settings, else its newest; the
    # others nest under it, unranked.
    by_model: dict[str, list[Scored]] = {}
    for entry in entries:
        by_model.setdefault(entry.model, []).append(entry)
    rows: list[Scored] = []
    older: dict[int, list[Scored]] = {}
    for runs in by_model.values():
        runs.sort(key=lambda e: e.created_at, reverse=True)
        like = [entry for entry in runs if not differs[id(entry)]]
        head = like[0] if like else runs[0]
        rows.append(head)
        older[id(head)] = [entry for entry in runs if entry is not head]
    comparable = [row for row in rows if row.source == "eval" and not differs[id(row)]]

    # A board's key column orders it, unless it names a suite with no score of its own, which
    # runs list members for but never score (a tier such as `report`, whose parts are on unlike
    # scales): such a board reads in mean-rank order, as the org's does (D285).
    order = None
    if board is not None and (
        "/" in board.key
        or any(row.column_value(board.key) is not None for row in rows)
        or not any(board.key in entry.members for entry in entries)
    ):
        order = board.key
    # In-loop scores are a preview: a limit of docs, on the Trainer's settings. A checkpoint's
    # eval run is that checkpoint scored in full, so where it is ranked it stands for the run
    # that saved it, up to the checkpoint's step (D283): a finished model row on the usual
    # settings that scores a suite the in-loop row scores, on a board the column it is
    # ordered by under the hash that column settles on. A row a member added by hand stays.
    key_hash = None
    if order is not None:
        voters = [row for row in comparable if row.column_value(order) is not None]
        key_hash = most_common(voters, lambda row: row.hash_of(order))
    stands: dict[tuple[str, str], list[Scored]] = {}
    for row in comparable:
        if row.saved is None or row.state != "finished":
            continue
        if order is not None and (
            row.column_value(order) is None or key_hash is None or row.hash_of(order) != key_hash
        ):
            continue
        stands.setdefault(row.saved[:2], []).append(row)
    shown = []
    for row in rows:
        stood = False
        if row.source == "training" and not row.added and row.step is not None:
            suites = {key for key in row.scores if key.startswith("suites/")}
            for full in stands.get((row.project, row.run), []):
                assert full.saved is not None
                if row.step <= full.saved[2] and suites & full.scores.keys():
                    stood = True
        if not stood:
            shown.append(row)
    rows = shown

    scales = SuiteScales()
    suites = set()
    for row in rows:
        for key in row.scores:
            if key.startswith("suites/"):
                suites.add(key.removeprefix("suites/"))
    # The columns asked for by name: the org's headline, or on a board its key column.
    asked = [board.key] if board is not None else list(headline or [])
    tasks = [key for key in asked if "/" in key]
    # Each run's own members, so no path one run never logged hides a task; a suite named only
    # by its members (unscored) or by the headline counts too.
    named = [*suites, *(key for key in asked if "/" not in key)]
    held_out = heldout(named, {})
    # Held-out and reference suites with what they hold: never a default column, never counted.
    uncounted = set(REFERENCE)
    for entry in entries:
        held_out |= heldout([*named, *entry.members], entry.members)
        uncounted |= with_members(REFERENCE, entry.members)
    uncounted |= held_out

    columns: dict[str, Column] = {}
    held = set()
    for key in [*sorted(suites), *tasks]:
        scored = [row for row in rows if row.column_value(key) is not None]
        voters = [row for row in comparable if row.column_value(key) is not None] or scored
        column_hash = most_common(voters, lambda row, key=key: row.hash_of(key))
        under = [
            row for row in voters if column_hash is not None and row.hash_of(key) == column_hash
        ]
        if "/" in key:
            columns[key] = Column(key, metric_scale(key.rpartition("/")[2]), column_hash)
            continue
        # Every run under the column's hash must read the same scale, or the scale is unknown.
        read = {scales.of(row, key) for row in under}
        members = next(
            (row.members[key] for row in under or scored if isinstance(row.members.get(key), list)),
            [],
        )
        # A tier's part is never a default column (D281), so what it holds stays a root.
        if key.partition(":")[0] not in TIERS:
            held.update(members)
        children = [member for member in members if member in suites]
        columns[key] = Column(
            key, next(iter(read)) if len(read) == 1 else None, column_hash, children
        )

    # Suites that hold each other with no top suite above them get one top column, the first by
    # name among those no other unreached suite leads to from outside their group.
    def below(suite: str, out: set[str] | None = None) -> set[str]:
        out = set() if out is None else out
        for child in columns[suite].children:
            if child not in out:
                out.add(child)
                below(child, out)
        return out

    roots = [suite for suite in suites if suite not in held]
    reached = set(roots)
    for suite in roots:
        reached |= below(suite)
    for suite in sorted(suites):
        if suite in reached:
            continue
        fed = any(
            other not in reached and suite in below(other) and other not in below(suite)
            for other in suites
        )
        if fed:
            continue
        roots.append(suite)
        reached |= {suite, *below(suite)}
    # Held-out and reference suites are columns only when the headline names them, and a
    # tier's parts only on a board of that tier (D281).
    top = sorted(
        (
            suite
            for suite in roots
            if suite not in uncounted and suite.partition(":")[0] not in TIERS
        ),
        key=lambda suite: (columns[suite].scale != "accuracy", suite),
    )
    if board is None:
        shown = list(headline) if headline else top
    else:
        # The board's suite when a run scored it, else what its runs list under it: a suite with
        # no score of its own (``decide``, ``report``, ``paloma`` before eval scored it) opens
        # to its members in turn. The column it is ordered by comes first.
        # Every row's lists count, each member once: a run of an older tier lists fewer.
        listed: dict[str, list[str]] = {}
        for row in rows:
            for name, members in row.members.items():
                known = listed.setdefault(name, [])
                known.extend(member for member in members if member not in known)
        # A board on a held-out or reference suite asked for it: its columns show, uncounted.
        hidden = set() if board.suite in uncounted else uncounted
        tier: list[str] = []
        todo, opened = [board.suite], set()
        while todo:
            name = todo.pop(0)
            if name in suites and name not in hidden and name not in tier:
                tier.append(name)
            elif name not in suites and name not in opened:
                opened.add(name)
                todo = [*listed.get(name, []), *todo]
        shown = tier if order is None else [order, *(name for name in tier if name != order)]

    # Cells: ranked under the column's hash on the usual settings, and in-loop rows always
    # (E11), when the column's scale is known.
    cells: dict[int, dict[str, dict[str, Any]]] = {id(row): {} for row in rows}
    for row in rows:
        for entry in older[id(row)]:
            cells[id(entry)] = {}
    for key, column in columns.items():
        ranked: list[dict[str, Any]] = []
        for row in rows:
            for entry in [row, *older[id(row)]]:
                value = entry.column_value(key)
                scored_as = entry.hash_of(key)
                other = (
                    scored_as
                    if value is not None and scored_as and column.hash and scored_as != column.hash
                    else None
                )
                cell = {"value": value, "other_hash": other, "rank": None, "heat": None}
                cells[id(entry)][key] = cell
                if entry is not row or value is None or column.scale is None:
                    continue
                if row.source == "training" or (
                    not differs[id(row)] and column.hash is not None and scored_as == column.hash
                ):
                    ranked.append(cell)
        if not ranked:
            continue
        ordered = sorted(cell["value"] for cell in ranked)
        best, worst = (ordered[0], ordered[-1]) if column.lower else (ordered[-1], ordered[0])
        for cell in ranked:
            # Competition ranks: equal scores share the better rank (D213).
            if column.lower:
                better = bisect_left(ordered, cell["value"])
            else:
                better = len(ordered) - bisect_right(ordered, cell["value"])
            cell["rank"] = 1 + better
            cell["heat"] = None if best == worst else (cell["value"] - worst) / (best - worst)

    # One mean rank, a reading order no claim cites (D213), over the shown columns the eval
    # runs are ranked in: a suite only an in-loop row scored would take every eval run's mean
    # rank away (D256). With no eval run, over the in-loop rows' columns. A held-out column, a
    # held-out suite or its task's metric, never counts, shown or not (040).
    held_columns = {
        key for key in [*columns, *shown] if (key.rpartition("/")[0] or key) in held_out
    }
    anchors = comparable or rows
    mean_over = [
        key
        for key in shown
        if key in columns
        and (key.rpartition("/")[0] or key) not in uncounted
        and any(cells[id(row)][key]["rank"] is not None for row in anchors)
    ]

    def described(entry: Scored) -> dict[str, Any]:
        scores = {"values": entry.scores} if values else {}
        return {
            "project": entry.project,
            "run": entry.run,
            "name": entry.name,
            "source": entry.source,
            "state": entry.state,
            "step": entry.step,
            "created_at": entry.created_at,
            "verified": entry.verified,
            "settings": entry.settings,
            "differs": differs[id(entry)],
            **scores,
            "cells": cells[id(entry)],
            "pinned_by": entry.pinned_by,
            "pinned_at": entry.pinned_at,
            "declared": entry.declared,
            "added": entry.added,
        }

    out_rows, hidden = [], []
    for row in rows:
        ranks = [cells[id(row)][key]["rank"] for key in mean_over]
        mean = sum(ranks) / len(ranks) if ranks and None not in ranks else None
        described_row = {
            "model": row.model,
            **described(row),
            "mean_rank": None if differs[id(row)] else mean,
            "older": [described(entry) for entry in older[id(row)]],
        }
        (hidden if differs[id(row)] else out_rows).append(described_row)
    if order is None:
        out_rows.sort(
            key=lambda row: (row["mean_rank"] is None, row["mean_rank"] or 0, row["name"])
        )
    else:
        # A board reads in its key column's order; a row unranked there comes last.
        ranks = {id(row): row["cells"].get(order, {}).get("rank") for row in out_rows}
        out_rows.sort(key=lambda row: (ranks[id(row)] is None, ranks[id(row)] or 0, row["name"]))
    return {
        "board": None
        if board is None
        else {"name": board.name, "suite": board.suite, "key": board.key},
        "columns": [
            {
                "key": key,
                "scale": columns[key].scale,
                "hash": columns[key].hash,
                "children": columns[key].children,
                "heldout": key in held_columns,
            }
            if key in columns
            else {
                "key": key,
                "scale": None,
                "hash": None,
                "children": [],
                "heldout": key in held_columns,
            }
            for key in shown
        ],
        "suites": {
            key: {
                "scale": column.scale,
                "hash": column.hash,
                "children": column.children,
                "heldout": key in held_columns,
            }
            for key, column in columns.items()
            if "/" not in key
        },
        # Every task's metric a row holds, by name: what a column can be beside the suites.
        "metrics": sorted(
            {key for row in rows for key in row.scores if not key.startswith("suites/")}
        ),
        "headline": headline if board is None else None,
        "mean_over": mean_over,
        # The column the rows are in the order of; None for mean-rank order.
        "ordered_by": order,
        # The instrument the eval rows are ranked under, as one of them holds it.
        "settings": {key: usual_entry.settings.get(key) for key in INSTRUMENT}
        if usual_entry is not None
        else None,
        "rows": out_rows,
        "other_settings": hidden,
    }


class Leaderboard:
    """An org's leaderboard (035) and its named boards (041): the pinned runs and headline
    columns in ``leaderboard_pins`` and ``orgs.leaderboard_columns``, the boards and the runs
    added to them in ``leaderboard_boards`` and ``leaderboard_board_runs``."""

    def __init__(self, store: Store) -> None:
        self.store = store

    async def source(
        self, run: Run
    ) -> tuple[Literal["eval", "training"] | None, dict[int, EvalStep]]:
        """What a pin of ``run`` reads (D253), with a training run's eval steps: an eval run's
        summary, when ``flock eval log`` logged it (its config's ``task_hashes``), else in-loop
        evals at their steps; None for a run with no finite score to read."""
        if "task_hashes" in await self.store.read_config(run):
            entry = eval_scored(run, {}, await self.store.read_summary(run))
            return ("eval" if entry.scores else None), {}
        steps = await self.steps(run)
        return ("training" if steps else None), steps

    async def steps(self, run: Run) -> dict[int, EvalStep]:
        """A training run's in-loop evals by step, as ``eval_steps`` reads them."""
        return (await self.steps_of([run]))[run.pk]

    async def steps_of(self, runs: Sequence[Run]) -> dict[int, dict[int, EvalStep]]:
        """``steps`` of each of ``runs`` by its pk, read eight runs at a time: a long run's step columns are megabytes each, dropped once its evals are found."""
        out = {run.pk: {} for run in runs}
        keys = await self.store.run_keys(runs)
        evals = [[key for key in of_run if key.startswith("eval/")] for of_run in keys]
        # A run with no evals yet has no steps, however long its history is.
        scored = [run for run, own in zip(runs, evals, strict=True) if own]
        wanted = {key for own in evals for key in own}
        for batch in batched(scored, 8):
            found = await self.store.histories(batch, [*wanted, "global_step", "_step"])
            for run, history in zip(batch, found, strict=True):
                out[run.pk] = eval_steps(history)
        return out

    async def boards(self, org: Org) -> list[Board]:
        """The org's named boards, by name."""
        records = await self.store.db.fetch(
            "SELECT pk, name, suite, key_column FROM leaderboard_boards "
            "WHERE org_pk = $1 ORDER BY name",
            org.pk,
        )
        return [Board(*record) for record in records]

    async def set_board(self, org: Org, name: str, suite: str, key: str, user_pk: int) -> None:
        """Make the board ``name``, or change its suite and key column; its runs stay."""
        await self.store.db.execute(
            "INSERT INTO leaderboard_boards (org_pk, name, suite, key_column, created_by) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (org_pk, name) DO UPDATE SET suite = $3, key_column = $4",
            org.pk,
            name,
            suite,
            key,
            user_pk,
        )
        log.info("leaderboard board saved", org=org.name, board=name, suite=suite)

    async def delete_board(self, board: Board) -> None:
        await self.store.db.execute("DELETE FROM leaderboard_boards WHERE pk = $1", board.pk)
        log.info("leaderboard board deleted", board=board.name)

    async def pin(
        self, org: Org, run: Run, step: int | None, user_pk: int, board: Board | None = None
    ) -> None:
        """Pin ``run`` at ``step`` (None: its last eval step) to the org's board, or add it to
        ``board``; a run already there moves to ``step``."""
        if board is None:
            await self.store.db.execute(
                "INSERT INTO leaderboard_pins (org_pk, run_pk, step, added_by) "
                "VALUES ($1, $2, $3, $4) ON CONFLICT (org_pk, run_pk) DO UPDATE SET step = $3",
                org.pk,
                run.pk,
                step,
                user_pk,
            )
        else:
            await self.store.db.execute(
                "INSERT INTO leaderboard_board_runs (board_pk, run_pk, step, added_by) "
                "VALUES ($1, $2, $3, $4) ON CONFLICT (board_pk, run_pk) DO UPDATE SET step = $3",
                board.pk,
                run.pk,
                step,
                user_pk,
            )
        log.info(
            "run added to the leaderboard",
            org=org.name,
            project=run.project.name,
            run=run.name,
            board=None if board is None else board.name,
            step=step,
        )

    async def unpin(self, org: Org, run: Run, board: Board | None = None) -> None:
        if board is None:
            deleted = await self.store.db.execute(
                "DELETE FROM leaderboard_pins WHERE org_pk = $1 AND run_pk = $2", org.pk, run.pk
            )
        else:
            deleted = await self.store.db.execute(
                "DELETE FROM leaderboard_board_runs WHERE board_pk = $1 AND run_pk = $2",
                board.pk,
                run.pk,
            )
        if deleted != "DELETE 0":
            log.info(
                "run removed from the leaderboard",
                org=org.name,
                project=run.project.name,
                run=run.name,
                board=None if board is None else board.name,
            )

    async def pins(self, org: Org, board: Board | None = None) -> list[dict[str, Any]]:
        """The org's pinned runs still there, or the runs added to ``board``, without their
        scores: for a run's menu to say whether it is on the board."""
        records = await self.store.db.fetch(
            "SELECT pr.name, r.name, p.step FROM "
            + ("leaderboard_pins" if board is None else "leaderboard_board_runs")
            + " p JOIN runs r ON r.pk = p.run_pk JOIN projects pr ON pr.pk = r.project_pk "
            f"WHERE p.{'org_pk' if board is None else 'board_pk'} = $1 "
            "AND r.deleted_at IS NULL AND pr.deleted_at IS NULL ORDER BY p.added_at, p.run_pk",
            org.pk if board is None else board.pk,
        )
        return [{"project": project, "run": run, "step": step} for project, run, step in records]

    async def headline(self, org: Org) -> list[str] | None:
        return await self.store.db.fetchval(
            "SELECT leaderboard_columns FROM orgs WHERE pk = $1", org.pk
        )

    async def set_headline(self, org: Org, columns: list[str] | None) -> None:
        await self.store.db.execute(
            "UPDATE orgs SET leaderboard_columns = $2 WHERE pk = $1", org.pk, columns or None
        )
        log.info("leaderboard columns changed", org=org.name, columns=columns)

    async def read(
        self, org: Org, steps: Mapping[int, int | None], or_last: set[int]
    ) -> dict[int, Scored | None]:
        """The scores of each live run of ``org`` in ``steps``, by pk: a training run's at its step there, or at its last for a null step, and for a run in ``or_last`` when it has no such step. None for a training run with no step to read.

        A run's are kept under the version of its row (``xmin``), which every write to the run replaces, its history's included, so only runs written since the last visit are read."""
        kept = self.store.sampled
        keys = {pk: ("board scores", pk, steps[pk], pk in or_last) for pk in steps}
        # An org or project can be renamed without a write to its runs.
        kept_at = {
            pk: (version, org.name, project)
            for pk, version, project in await self.store.db.fetch(
                "SELECT r.pk, r.xmin::text, pr.name FROM runs r "
                "JOIN projects pr ON pr.pk = r.project_pk "
                "WHERE r.pk = ANY($1) AND r.deleted_at IS NULL AND pr.deleted_at IS NULL",
                list(steps),
            )
        }
        out = {pk: kept.get(keys[pk], version) for pk, version in kept_at.items()}
        missing = [pk for pk, scores in out.items() if scores is kept.MISSING]
        for pk in missing:
            del out[pk]
        if not missing:
            return out
        projects = {project.pk: project for project in await self.store.projects([org])}
        evals: list[tuple[Run, dict[str, Any], str | None]] = []
        trainings: list[tuple[Run, dict[str, Any]]] = []
        for record in await self.store.db.fetch(
            f"SELECT {RUN_COLUMNS}, r.config, r.summary FROM runs r "
            "WHERE r.pk = ANY($1) AND r.deleted_at IS NULL",
            missing,
        ):
            project = projects.get(record["project_pk"])
            if project is None:
                continue
            run, config = Run.load(record, project), record["config"]
            # wandb keeps each config entry as {"value": ...}.
            settings = {
                key: item["value"] if isinstance(item, dict) and "value" in item else item
                for key, item in (loads_lenient(config) if config else {}).items()
            }
            if "task_hashes" in settings:
                evals.append((run, settings, record["summary"]))
            else:
                trainings.append((run, settings))
        for run, settings, summary in evals:
            out[run.pk] = eval_scored(run, settings, loads_lenient(summary) if summary else {})
        found = await self.steps_of([run for run, _ in trainings])
        for run, settings in trainings:
            logged, at = found[run.pk], steps[run.pk]
            if at is None or (at not in logged and run.pk in or_last):
                at = max(logged, default=None)
            out[run.pk] = (
                training_scored(run, settings, at, logged[at])
                if at is not None and at in logged
                else None
            )
        for pk in missing:
            if pk in out:
                scores = out[pk]
                # About 200 bytes a score or hash, with its name, and the rest as long as its text.
                size = 200
                if scores:
                    size += 200 * (len(scores.scores) + len(scores.task_hashes))
                    size += len(str((scores.members, scores.suite_hashes, scores.settings)))
                kept.put(keys[pk], scores, size, kept_at[pk])
        return out

    async def scored(self, org: Org, board: Board | None = None) -> list[Scored]:
        """The runs of ``org`` still there that its board holds, as the leaderboard reads them:
        every pinned run and every run whose config names one of its boards (D279), or with
        ``board`` the runs added to it and those that name it. A training run with no eval step,
        or added at a step it no longer has, is left out, unless it names the board: then it
        reads at its last. An eval run of a registry checkpoint carries the training run and
        step that saved it (``Scored.saved``), for ``leaderboard`` to decide which in-loop rows
        it stands for (D283)."""
        store = self.store
        added = await store.db.fetch(
            "SELECT run_pk, step, added_by, extract(epoch FROM added_at)::float8 FROM "
            + ("leaderboard_pins" if board is None else "leaderboard_board_runs")
            + f" WHERE {'org_pk' if board is None else 'board_pk'} = $1 ORDER BY added_at, run_pk",
            org.pk if board is None else board.pk,
        )
        by_hand = {pk: (step, added_by, added_at) for pk, step, added_by, added_at in added}
        # A config is whatever a script logged: only a list's strings are board names. A name
        # with no board joins nothing, so a typo doesn't put a sweep on the org's board.
        made = {each.name for each in await self.boards(org)}
        declared: dict[int, list[str]] = {}
        joined = []
        # The live runs whose config names boards (D279), oldest first, with what each names.
        named = await store.db.fetch(
            "SELECT v.run_pk, v.obj::text FROM run_values v JOIN runs r ON r.pk = v.run_pk "
            "JOIN projects pr ON pr.pk = r.project_pk WHERE pr.org_pk = $1 "
            "AND v.key = 'config.leaderboards' AND v.obj IS NOT NULL "
            "AND r.deleted_at IS NULL AND pr.deleted_at IS NULL ORDER BY r.created_at, r.pk",
            org.pk,
        )
        for pk, obj in named:
            found = loads_lenient(obj)
            names = (
                [name for name in found if isinstance(name, str)] if isinstance(found, list) else []
            )
            declared[pk] = names
            if made.intersection(names) if board is None else board.name in names:
                joined.append(pk)
        pks = [*by_hand, *(pk for pk in joined if pk not in by_hand)]
        steps = {pk: by_hand[pk][0] if pk in by_hand else None for pk in pks}
        read = await self.read(org, steps, or_last=set(joined))
        users = await store.accounts.briefs(added_by for _, added_by, _ in by_hand.values())
        out: dict[int, Scored] = {}
        for pk in pks:
            scores = read.get(pk)
            # The pin route refuses a run with no score; one that only names a board is left out,
            # since no one could remove its empty row.
            if scores is None or (not scores.scores and pk not in by_hand):
                continue
            _, added_by, added_at = by_hand.get(pk, (None, None, None))
            out[pk] = replace(
                scores,
                pinned_by=users.get(added_by),
                pinned_at=added_at or 0.0,
                declared=declared.get(pk, []),
                added=pk in by_hand,
            )
        # Which training run saved the checkpoint each eval run scored. A run keeps the link
        # to every version it ever named, and the same bytes can be two versions, so only the
        # version its config names now counts: by name, number and digest.
        links = await store.db.fetch(
            "SELECT e.run_pk, v.run_pk, v.step, v.digest, m.name, v.number, p.name "
            "FROM model_version_runs e JOIN model_versions v ON v.pk = e.version_pk "
            "JOIN models m ON m.pk = v.model_pk LEFT JOIN projects p ON p.pk = m.project_pk "
            "WHERE e.kind = 'eval' AND e.run_pk = ANY($1) AND v.run_pk IS NOT NULL "
            "AND v.step IS NOT NULL AND v.deleted_at IS NULL",
            [pk for pk, entry in out.items() if entry.source == "eval"],
        )
        for pk, trainer, step, digest, name, number, project in links:
            written = f"flock:{display(org.name, project, name)}@{number}"
            now = out[pk].settings.get("model") == written
            if trainer in out and now and out[pk].model.endswith(f"@{digest}"):
                out[pk].saved = (out[trainer].project, out[trainer].run, step)
        return list(out.values())
