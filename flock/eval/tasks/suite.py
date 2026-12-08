import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from flock.eval.hub import Pair
from flock.eval.results import scale
from flock.eval.tasks.base import Dataset, MultipleChoiceTask
from flock.eval.tasks.perplexity import PerplexityTask

# Every kind of task a suite can hold and a run can score.
type Task = MultipleChoiceTask | PerplexityTask


def by_name[T: Task | Suite](items: Iterable[T]) -> dict[str, T]:
    """
    Returns `items` by name, in order, each once.

    Raises:
        `ValueError`: if two different items share a name. Results are keyed by name, so they would score as one.
    """
    named: dict[str, T] = {}
    for item in items:
        if item.name not in named:
            named[item.name] = item
        elif named[item.name] != item:
            raise ValueError(f"two different definitions are named {item.name}")

    return named


def pins(tasks: Iterable[Task]) -> dict[tuple[str, str], set[Pair]]:
    """The (subset, split) pairs `tasks` read, scored or few-shot, by pinned `(repo, revision)`."""
    pinned: dict[tuple[str, str], set[Pair]] = {}
    for task in tasks:
        pinned.setdefault((task.dataset.repo, task.dataset.revision), set()).update(task.reads)
    return pinned


@dataclass(frozen=True, slots=True)
class Suite:
    """
    A named group of tasks and suites. A scored suite's score is the unweighted mean of its members' scores, as OLMES's `macro` aggregate (`oe_eval/tasks/aggregate_tasks.py`), or with `micro` their mean weighted by each task's docs, as its `micro` aggregate, or with `pooled` the bits per byte of every task under it over all their bytes.

    A member task's score is its `metric`, or its primary metric if `metric` isn't set. A member suite's score is its own score, under its own `metric`. A scored suite's members share one scale: all accuracies, or all one other metric such as `bpb`, since those don't average.

    Args:
        name (`str`):
            The suite's registry name.
        members (`tuple[MultipleChoiceTask | PerplexityTask | Suite, ...]`):
            The tasks and suites it groups, each name once.
        metric (`str`, *optional*):
            The metric read from every member task. Each task's primary metric if not set. Member suites keep their own, so a suite with a `metric` holds only tasks and suites with the same `metric`, such as MMLU's `bpb` group inside `base_easy:qa_bpb`.
        scored (`bool`, *optional*, defaults to `True`):
            Whether the suite has a score. An unscored suite only groups suites whose scores don't average, such as an accuracy and a `bpb`, so that one name runs them all.
        micro (`bool`, *optional*, defaults to `False`):
            Whether the score weighs each member task by the docs it scored, so that it is the mean over all their docs, as OLMES scores BBH, MMLU-Pro and DeepMind Math. Its members are tasks only.
        pooled (`bool`, *optional*, defaults to `False`):
            Whether the score is total bits over total bytes across every task under the suite, at any depth: each task's `bits_per_byte` weighed by the bytes it scored, as Paloma's "ordinary perplexity" over all data (sec. 4.1) weighs a domain by its size. A task counts by its bytes, so the large ones decide the score, and member suites keep their own scores. Its `metric` is `bits_per_byte`, which only perplexity tasks report.

    Raises:
        `ValueError`: if `members` is empty or repeats a name, a member task doesn't report the metric read from it, members mix scales, `metric` is set next to a member suite with another `metric`, `scored` is `False` with a `metric` or a direct member task, `micro` is set on an unscored suite or one holding a suite, or `pooled` is set with `micro` or without the `bits_per_byte` metric. Also if a scored suite holds an unscored one, or two different tasks, or two different suites, under it share a name.
    """

    name: str
    members: tuple[Task | Suite, ...]
    metric: str | None = None
    scored: bool = True
    micro: bool = False
    pooled: bool = False

    def __post_init__(self) -> None:
        names = [member.name for member in self.members]
        if not names:
            raise ValueError(f"{self.name}: a suite needs members")
        if len(set(names)) != len(names):
            raise ValueError(f"{self.name}: members repeat a name: {names}")

        # A suite's docs are its tasks' docs only when it holds no suite.
        if self.micro and (not self.scored or any(isinstance(m, Suite) for m in self.members)):
            raise ValueError(f"{self.name}: a micro suite is scored and holds only tasks")
        # Only bits per byte weighed by bytes is bits over bytes, and only a perplexity task
        # reports it, with the bytes it scored. An unscored suite has no metric, so it is
        # refused here too.
        if self.pooled and (self.micro or self.metric != "bits_per_byte"):
            raise ValueError(f"{self.name}: a pooled suite reads bits_per_byte and is never micro")
        if not self.scored:
            # An unscored suite only groups suites whose scores don't average, so one name runs
            # them all.
            if self.metric is not None or any(not isinstance(m, Suite) for m in self.members):
                raise ValueError(
                    f"{self.name}: an unscored suite groups only suites and has no metric"
                )
        else:
            # Every member must give a score under this suite, and all on one scale. OLMES
            # doesn't check the scale: its suites keep `rc` and `bpb` apart by name only.
            scales = set()
            for member in self.members:
                if isinstance(member, Suite):
                    # A member suite is scored under its own metric, so another one here would
                    # misname the score.
                    if self.metric is not None and member.metric != self.metric:
                        raise ValueError(
                            f"{self.name}: member {member.name} isn't scored by {self.metric}"
                        )
                    if not member.scored:
                        raise ValueError(f"{self.name}: member {member.name} has no score")
                    scales.add(member.scale)
                else:
                    metric = self.metric or member.primary_metric
                    if metric not in member.reported_metrics:
                        raise ValueError(
                            f"{self.name}: member {member.name} doesn't report {metric}"
                        )
                    scales.add(scale(metric))
            if len(scales) > 1:
                mixed = " and ".join(sorted(scales))
                raise ValueError(f"{self.name}: members mix {mixed}, which don't average")

        # Results are keyed by name, so two definitions under one name would score as one.
        # Each member suite checked its own tree when it was built, so only this merge is
        # checked, by building `tasks` and `suites` once.
        try:
            _ = self.tasks, self.suites
        except ValueError as error:
            raise ValueError(f"{self.name}: {error}") from None

    @property
    def scale(self) -> str:
        """
        The scale a scored suite's mean is on: `accuracy`, or the one other metric its members share.

        Raises:
            `ValueError`: if the suite is unscored, since its members may be on different scales.
        """
        if not self.scored:
            raise ValueError(f"{self.name}: an unscored suite has no scale")
        # Every member is on one scale, checked when the suite was built, so the first stands for all.
        first = self.members[0]
        if isinstance(first, Suite):
            return first.scale

        return scale(self.metric or first.primary_metric)

    @property
    def tasks(self) -> tuple[Task, ...]:
        """Every task under the suite, depth first, each once."""
        tasks = []
        for member in self.members:
            if isinstance(member, Suite):
                tasks.extend(member.tasks)
            else:
                tasks.append(member)

        return tuple(by_name(tasks).values())

    @property
    def suites(self) -> tuple[Suite, ...]:
        """This suite and every suite under it, each after its own members and each once."""
        suites = []
        for member in self.members:
            if isinstance(member, Suite):
                suites.extend(member.suites)
        suites.append(self)

        return tuple(by_name(suites).values())

    def score(
        self,
        metrics: Mapping[str, Mapping[str, float]],
        num_docs: Mapping[str, int] | None = None,
        num_bytes: Mapping[str, int] | None = None,
    ) -> float:
        """
        Returns the mean of the members' scores, with `micro` their mean weighted by their docs, or with `pooled` the bits per byte over all the bytes of the tasks under the suite (NaN if they scored no bytes), given each task's metrics, for a `micro` suite at any depth each task's doc count, and for a `pooled` one each task's byte count, by task name.

        Raises:
            `ValueError`: if the suite is unscored, a `micro` suite gets no `num_docs`, or a `pooled` suite gets no `num_bytes`.
            `KeyError`: if `metrics` lacks a member task or the metric read from it, `num_docs` a member of a `micro` suite, or `num_bytes` a task under a `pooled` one.
        """
        if not self.scored:
            raise ValueError(f"{self.name}: an unscored suite has no score")
        if self.micro and num_docs is None:
            raise ValueError(f"{self.name}: a micro suite weighs its tasks by num_docs")
        if self.pooled:
            if num_bytes is None:
                raise ValueError(f"{self.name}: a pooled suite weighs its tasks by num_bytes")
            # A task's bits per byte times its bytes is its bits, so this is the bits of every
            # doc under the suite over their bytes, as each task divides its own (Paloma, App. B).
            bits, total_bytes = 0.0, 0
            for task in self.tasks:
                bpb = metrics[task.name]["bits_per_byte"]
                # Named, since a bare task name reads as a task without a result.
                if task.name not in num_bytes:
                    raise KeyError(f"{self.name}: {task.name} has no num_bytes to weigh it by")
                bits += bpb * num_bytes[task.name]
                total_bytes += num_bytes[task.name]
            # No bytes, no score: NaN, as a mean of nothing, so a training loop's step goes on.
            return bits / total_bytes if total_bytes else math.nan

        member_scores, weights = [], []
        for member in self.members:
            if isinstance(member, Suite):
                member_scores.append(member.score(metrics, num_docs, num_bytes))
            else:
                member_scores.append(metrics[member.name][self.metric or member.primary_metric])
            weights.append(num_docs[member.name] if num_docs is not None and self.micro else 1)

        return sum(s * w for s, w in zip(member_scores, weights, strict=True)) / sum(weights)


def source_suite(benchmark: str, dataset: Dataset, domains: tuple[str, ...]) -> Suite:
    """
    Returns one source of a Paloma-style benchmark as a suite of one task per domain, scored as the unweighted mean of their `bits_per_byte`.

    Paloma macro-averages a source's domains (sec. 4), averaging perplexity. The mean here is over bits per byte, the log of a per-byte perplexity, which has no precedent: it keeps one domain with a very high perplexity from dominating its source, and it is the scale every other suite averages on. The source is the dataset's configuration. A domain's task is named `<benchmark>_<source>__<domain>`, the shape of OLMES's domain key (`PerplexityMetric` in `oe_eval/metrics/perplexity.py`), and the suite `<benchmark>:<source>`. A source with one domain has the one task `<benchmark>_<source>`: listed with no domain, it scores rows without a `subdomain`, as Paloma's do; listed with one, it scores the rows of that domain.

    Args:
        benchmark (`str`):
            The prefix of every name, such as `paloma`.
        dataset (`Dataset`):
            The source's split, with the source as its `subset`.
        domains (`tuple[str, ...]`):
            The `subdomain` values of the source's rows, one task each.

    Raises:
        `ValueError`: if the dataset has no `subset`.
    """
    source = dataset.subset
    if source is None:
        raise ValueError(f"{benchmark}: a source is a dataset configuration, and this has none")

    if len(domains) > 1:
        tasks = tuple(
            PerplexityTask(f"{benchmark}_{source}__{domain}", dataset, domain=domain)
            for domain in domains
        )
    else:
        domain = domains[0] if domains else None
        tasks = (PerplexityTask(f"{benchmark}_{source}", dataset, domain=domain),)

    return Suite(f"{benchmark}:{source}", tasks, metric="bits_per_byte")
