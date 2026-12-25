import hashlib
import json
import logging
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Self

import lance
import numpy as np
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict

from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.mix import LabelMask, LabelRule

logger = logging.getLogger(__name__)


class Cell(BaseModel):
    """The rows one arm draws from one source at one size.

    Args:
        rows (`int`): Drawn rows.
        tokens (`int`): Their tokens, no special tokens, uncut.
        targets (`int`): Their trained targets in one pass, with BOS and EOS and the context cut.
        passes (`int`): Reads of each drawn row.
        picked (`str`): `.npy` of the drawn row ordinals, ascending, relative to the workdir.
        picked_sha256 (`str`): SHA-256 of that file.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rows: int
    tokens: int
    targets: int
    passes: int
    picked: str
    picked_sha256: str


class ArmPlan(BaseModel):
    """One arm at one size: its cells, its shares as drawn and the batch that gives the size's updates.

    Args:
        arm (`str`): Arm name.
        size (`str`): Size name.
        cells (`dict[str, Cell]`): Drawn rows per source.
        batch_rows (`int`): Rows per rank per update, chosen so every arm takes the size's updates.
        gpus (`int`): Ranks of the run.
        micro_batches (`int`, *optional*, defaults to `1`): Batches of `batch_rows` each rank joins in an update.
        updates (`int`): Updates of the run.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    arm: str
    size: str
    cells: dict[str, Cell]
    batch_rows: int
    gpus: int
    updates: int
    micro_batches: int = 1

    @property
    def rows(self) -> int:
        """Rows of all passes of all sources."""
        return sum(cell.rows * cell.passes for cell in self.cells.values())

    @property
    def targets(self) -> int:
        """Trained targets of all passes of all sources."""
        return sum(cell.targets * cell.passes for cell in self.cells.values())

    @property
    def read(self) -> float:
        """Part of the drawn rows the run reads: whole batches of `batch_rows` on every rank."""
        return self.batch_rows * self.gpus * self.micro_batches * self.updates / self.rows

    @property
    def shares(self) -> dict[str, float]:
        """Each source's share of the trained targets, as drawn."""
        return {s: c.targets * c.passes / self.targets for s, c in self.cells.items()}


class Save(BaseModel):
    """The kept save the runs of one size and seed start from, in a second stage.

    Args:
        size (`str`): Size of this comparison.
        seed (`int`): Seed of the runs, the earlier run's own.
        path (`str`): The earlier run's kept save.
        sha256 (`str`): Its digest by [`save_digest`], checked again before a run loads it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    size: str
    seed: int
    path: str
    sha256: str


class Plan(BaseModel):
    """Every arm at every size, bound to the config it was drawn from.

    Args:
        config_sha256 (`str`): Digest of the config; later stages refuse another.
        supply (`dict[str, int]`): Trained targets each source holds in one pass, exclusions out.
        versions (`dict[str, int]`): The numeric Lance version each drawn source resolved to; the build clones it.
        floors (`dict[str, dict[str, float]]`): Per size, each metric's pooled SD as its floors file held it when planned.
        arms (`list[ArmPlan]`): One entry per arm and size.
        saves (`list[Save]`, *optional*): The kept saves a second stage starts from, one per size and seed; empty for a comparison that trains from initialization.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    config_sha256: str
    supply: dict[str, int]
    versions: dict[str, int]
    floors: dict[str, dict[str, float]]
    arms: list[ArmPlan]
    saves: list[Save] = []

    @classmethod
    def load(cls, config: CompareConfig) -> Self:
        """Read the comparison's plan, refusing one drawn from another config."""
        plan = cls.model_validate_json((Path(config.workdir) / "plan.json").read_text())
        if plan.config_sha256 != config.digest:
            raise ValueError(
                f"{config.workdir} was planned from config {plan.config_sha256[:12]}, "
                f"not this one ({config.digest[:12]}); use a new workdir for a new config"
            )
        return plan

    def arm(self, arm: str, size: str) -> ArmPlan:
        (found,) = [a for a in self.arms if (a.arm, a.size) == (arm, size)]
        return found


def save_digest(save: Path) -> str:
    """SHA-256 of a save's files, weights and training state, each by its path in the save."""
    digest = hashlib.sha256()
    for path in sorted(p for p in save.rglob("*") if p.is_file()):
        with open(path, "rb") as handle:
            file = hashlib.file_digest(handle, "sha256").hexdigest()
        digest.update(f"{path.relative_to(save)}\t{file}\n".encode())
    return digest.hexdigest()


def _flags(path: str, rows: int) -> np.ndarray:
    """One flag per row of a source, set on the row ordinals the `.npy` file at `path` lists."""
    ordinals = np.load(path)
    flags = np.zeros(rows, bool)
    if len(ordinals) == 0:  # `np.save(path, np.array([]))` writes FP64, which cannot index
        return flags
    # Indexing would wrap a negative ordinal to a row at the end, where a search matched none.
    if ordinals.dtype.kind not in "iu" or ordinals.min() < 0 or ordinals.max() >= rows:
        raise ValueError(f"{path} lists ordinals outside the {rows:,} rows of its source")
    flags[ordinals] = True
    return flags


def _counts(
    files: list[Path], excluded: np.ndarray, column: str, context: int
) -> Iterator[tuple[int, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Per counts file: its index, row ordinals, tokens, trained targets and which rows may be drawn."""
    first = 0
    for index, path in enumerate(files):
        table = pq.read_table(path, columns=["row", column])
        rows = table["row"].to_numpy()
        if not np.array_equal(rows, np.arange(first, first + len(rows))):
            raise ValueError(f"{path} does not continue the ordinals at row {first}")
        if first + len(rows) > len(excluded):
            raise ValueError(f"{path} counts rows past the {len(excluded):,} the source holds")
        tokens = table[column].to_numpy().astype(np.int64)
        first += len(rows)
        yield index, rows, tokens, np.minimum(tokens + 2, context) - 1, ~excluded[rows]


def plan(config: CompareConfig) -> Plan:
    """Draw every arm's rows, check supply and write `plan.json` with the drawn ordinals.

    For each source one seeded uniform number per row orders the rows; every arm takes the shortest prefix of that order holding its targets. Arms that share a source therefore share rows (the smaller draw is inside the larger), as 343's arms took prefixes of one stream per source. An arm with a `keep` rule on a source skips the rows the rule drops in that same order, so it holds every row an arm with the same targets and no rule draws, but the dropped ones; the rule is resolved into a label mask under `plan/masks/`. A trained target counts BOS and EOS and the context cut: a row of `n` tokens trains `min(n + 2, context) - 1`.

    Raises:
        `ValueError`: If the workdir holds a plan of another config, an exclusion or label mask lists ordinals outside its source, a source cannot supply an arm's unique targets from the rows its rule keeps, or a drawable row of a leave-one-out source holds a value the config does not list.
    """
    workdir = Path(config.workdir)
    if (workdir / "plan.json").exists():
        return Plan.load(config)
    bench, arms = config.bench, config.all_arms

    # A second stage reads fresh rows: the earlier arm's draws, by source URI and version. A
    # local path is compared resolved, so `data/en` and `./data/en/` are one dataset.
    def where(uri: str) -> str:
        return uri.rstrip("/") if "://" in uri else str(Path(uri).resolve())

    drawn_before: dict[tuple[str, int], list[Path]] = {}
    saves = []
    if (start := config.start) is not None:
        first = CompareConfig.load(start.config)
        # A start's own start would need its decay-only window and its earlier draws too.
        if first.start is not None:
            raise ValueError(f"{start.config} continues another comparison itself")
        # The model's config must be the save's, or no run loads it, and an anneal's optimizer
        # settings too.
        loaded = ("context", "tokenizer")
        if start.mode == "anneal":
            loaded += ("betas", "weight_decay", "muon_weight_decay", "muon_momentum")
        if differ := [f for f in loaded if getattr(first.bench, f) != getattr(bench, f)]:
            raise ValueError(f"the bench's {differ} differ from {start.config}'s")
        first_plan = Plan.load(first)
        for earlier in first_plan.arms:
            if earlier.arm == start.arm:
                for name, cell in earlier.cells.items():
                    key = (where(first.sources[name].uri), first_plan.versions[name])
                    drawn_before.setdefault(key, []).append(Path(first.workdir) / cell.picked)
        if not drawn_before:
            raise ValueError(f"{start.config} planned no arm {start.arm}")
        for size_name, size in config.sizes.items():
            save = start.saves[size_name]
            if save.size not in first.sizes:
                raise ValueError(f"{start.config} has no size {save.size}")
            earlier_size = first.sizes[save.size]
            if earlier_size.model != size.model:
                raise ValueError(f"{size_name} is not of {save.size}'s shape")
            # A start from weights may take the final save, which retention keeps beside the export.
            last = start.mode == "weights" and save.update == earlier_size.updates
            if save.update not in earlier_size.keep and not last:
                raise ValueError(f"{save.size} keeps no save of update {save.update}")
            # The learning rate holds at its peak from the warm-up's end to the decay's start.
            peak = (
                int(first.bench.warmup * earlier_size.updates),
                int((1 - first.bench.decay) * earlier_size.updates),
            )
            if start.mode == "anneal" and not peak[0] <= save.update <= peak[1]:
                raise ValueError(f"update {save.update} of {save.size} is outside its peak {peak}")
            if missing := sorted(set(size.seeds) - set(earlier_size.seeds)):
                raise ValueError(f"{save.size} trained no seed {missing}")
            for seed in size.seeds:
                run = first.run_name(start.arm, save.size, seed)
                kept = "checkpoints" if last else "early"
                path = Path(first.workdir) / "runs" / run / kept / f"checkpoint-{save.update}"
                if not path.is_dir():
                    raise ValueError(f"{path} is not kept yet")
                saves.append(
                    Save(size=size_name, seed=seed, path=str(path), sha256=save_digest(path))
                )

    # Unique targets each (arm, size) needs from each source.
    needs: dict[str, dict[tuple[str, str], int]] = {source: {} for source in config.sources}
    for size_name, size in config.sizes.items():
        for arm_name, arm in arms.items():
            for source, share in arm.shares.items():
                if share > 0:
                    passes = arm.passes.get(source, 1)
                    need = math.ceil(share * size.targets / passes)
                    needs[source][arm_name, size_name] = need

    supply, versions, cells = {}, {}, {}
    for source_name, wanted in needs.items():
        if not wanted:
            continue
        source = config.sources[source_name]
        # A tag can move; the build clones the version the counts were drawn against.
        dataset = lance.dataset(source.uri, version=source.version)
        versions[source_name] = dataset.version
        files = sorted((Path(source.counts) / "fragments").glob("*.parquet"))
        # One flag per row of the source, for the exclusion and each keep rule below: a file's rows
        # are looked up, where a search re-sorted a 69M-row mask for every file, a minute each.
        count = dataset.count_rows()
        excluded = (
            np.zeros(count, bool) if source.exclude is None else _flags(source.exclude, count)
        )
        # The earlier draws are ordinals of one version: another version of the same dataset
        # may hold other rows at them.
        at = where(source.uri)
        if other := [v for uri, v in drawn_before if uri == at and v != dataset.version]:
            raise ValueError(f"{source_name} is version {dataset.version}, the start drew {other}")
        for picked in drawn_before.get((at, dataset.version), []):
            excluded |= _flags(str(picked), count)

        # An arm with a keep rule on this source draws only the rows that rule keeps. Each rule is
        # resolved once into the ordinals it drops (a mix label mask); arms without one drop none.
        rule_of = {key: arms[key[0]].keep.get(source_name) for key in wanted}
        rules = {rule for rule in rule_of.values() if rule is not None}
        loo = config.leave_one_out
        every, left_out = None, set()
        if loo is not None and loo.source == source_name:
            every = LabelRule(column=loo.column, values=loo.values)
            rules.add(every)
            left_out = {(f"{loo.prefix}{v}", size) for v in loo.values for size in config.sizes}
        dropped: dict[LabelRule | None, np.ndarray] = {None: np.zeros(count, bool)}
        for rule in rules:
            # The config refuses a keep rule on a source without a label table.
            assert source.labels is not None
            name = hashlib.sha256(rule.model_dump_json().encode()).hexdigest()[:16]
            mask_path = workdir / "plan" / "masks" / f"{source_name}-{name}.npy"
            mask_path.parent.mkdir(parents=True, exist_ok=True)
            mask = LabelMask.resolve(
                source.uri, dataset.version, source.labels, rule, str(mask_path)
            )
            dropped[rule] = _flags(mask.exclude, count)
        # Leaving each listed value out covers the source only if no drawable row holds another.
        if every is not None and (stray := np.count_nonzero(dropped[every] & ~excluded)):
            raise ValueError(
                f"{stray:,} drawable rows of {source_name} hold a {every.column} "
                f"outside leave_one_out's values"
            )
        # A left-out value no drawable row holds would make its arm the base under another name.
        # Other keep rules may keep every row: their arms differ from the base in other ways.
        for key in left_out & set(rule_of):
            if not np.any(dropped[rule_of[key]] & ~excluded):
                raise ValueError(f"{key[0]} drops no drawable row of {source_name}")

        # Unique targets the largest arm under each rule needs, and what the rule leaves drawable.
        largest: dict[LabelRule | None, int] = {}
        for key, need in wanted.items():
            largest[rule_of[key]] = max(largest.get(rule_of[key], 0), need)
        held = dict.fromkeys(largest, 0)
        supply[source_name], counted = 0, 0
        for _, rows, _, targets, kept in _counts(
            files, excluded, bench.tokens_column, bench.context
        ):
            supply[source_name] += int(targets[kept].sum())
            for rule in held:
                held[rule] += int(targets[kept & ~dropped[rule][rows]].sum())
            counted += len(rows)
        # A missing counts file at the end would leave its rows out of every draw unseen.
        if counted != dataset.count_rows():
            raise ValueError(
                f"{source.counts} counts {counted:,} rows, {source.uri} holds {dataset.count_rows():,}"
            )
        for rule, need in largest.items():
            if need > held[rule]:
                kept_by = "" if rule is None else f" that {rule} keeps"
                raise ValueError(
                    f"{source_name} holds {held[rule]:,} trained targets{kept_by}, "
                    f"an arm needs {need:,}"
                )
        # Rows are taken in the order of their seeded numbers. Only rows whose number is below
        # `p` are held, so memory holds a few times the largest draw, not the whole source;
        # `p` doubles until those rows hold every rule's draw, which leaves the drawn rows
        # unchanged.
        p = min(1.0, 1.25 * max(need / held[rule] for rule, need in largest.items()) + 1e-4)
        while True:
            parts = []
            for index, rows, tokens, targets, kept in _counts(
                files, excluded, bench.tokens_column, bench.context
            ):
                order = np.random.default_rng([bench.draw_seed, index, *source_name.encode()])
                draws = order.random(len(rows))
                keep = kept & (draws < p)
                parts.append((draws[keep], rows[keep], tokens[keep], targets[keep]))
            draws, rows, tokens, targets = (np.concatenate(column) for column in zip(*parts))
            enough = all(
                targets[~dropped[rule][rows]].sum() >= need for rule, need in largest.items()
            )
            if p == 1.0 or enough:
                break
            p = min(1.0, 2 * p)
        by_draw = np.argsort(draws, kind="stable")
        rows, tokens, targets = rows[by_draw], tokens[by_draw], targets[by_draw]

        for rule in largest:
            # A rule's dropped rows are skipped in the one order, so its arms still hold every
            # row that an arm with the same targets and no rule draws, but the dropped ones.
            allowed = ~dropped[rule][rows]
            rule_rows, rule_tokens = rows[allowed], tokens[allowed]
            reached = np.cumsum(targets[allowed])
            for (arm_name, size_name), need in wanted.items():
                if rule_of[arm_name, size_name] != rule:
                    continue
                count = int(np.searchsorted(reached, need)) + 1
                picked = np.sort(rule_rows[:count])
                path = Path("plan") / size_name / arm_name / f"{source_name}.npy"
                (workdir / path).parent.mkdir(parents=True, exist_ok=True)
                np.save(workdir / path, picked)
                cells[arm_name, size_name, source_name] = Cell(
                    rows=count,
                    tokens=int(rule_tokens[:count].sum()),
                    targets=int(reached[count - 1]),
                    passes=arms[arm_name].passes.get(source_name, 1),
                    picked=str(path),
                    picked_sha256=hashlib.sha256((workdir / path).read_bytes()).hexdigest(),
                )
        logger.info(f"Drew {len(wanted)} arms from {source_name} ({supply[source_name]:,})")

    planned = []
    for size_name, size in config.sizes.items():
        for arm_name, arm in arms.items():
            # Sorted, so the manifest's source order does not follow the config's key order.
            arm_cells = {
                s: cells[arm_name, size_name, s]
                for s, share in sorted(arm.shares.items())
                if share > 0
            }
            rows = sum(cell.rows * cell.passes for cell in arm_cells.values())
            # A few spare batches per rank: each stream rounds its rows down to whole batches.
            batch_rows = rows // ((size.updates + bench.workers) * size.gpus * size.micro_batches)
            if batch_rows < 1:
                raise ValueError(f"{arm_name} at {size_name} has too few rows for its updates")
            arm_plan = ArmPlan(
                arm=arm_name,
                size=size_name,
                cells=arm_cells,
                batch_rows=batch_rows,
                gpus=size.gpus,
                updates=size.updates,
                micro_batches=size.micro_batches,
            )
            # The reader takes sources in proportion all run long, so the unread rows keep the
            # shares; only the total shrinks, and arms are compared at nearly equal totals.
            if arm_plan.read < bench.min_read:
                raise ValueError(
                    f"{arm_name} at {size_name} reads {arm_plan.read:.4f} of its rows, below "
                    f"{bench.min_read}: give the size more tokens per update"
                )
            planned.append(arm_plan)

    floors = {}
    for size_name, size in config.sizes.items():
        if size.floors is not None:
            measured = json.loads(Path(size.floors).read_text())["floors"]
            floors[size_name] = {m: f["pooled_sd"] for m, f in measured.items()}
    result = Plan(
        config_sha256=config.digest,
        supply=supply,
        versions=versions,
        floors=floors,
        arms=planned,
        saves=saves,
    )
    staged = workdir / "plan.json.incomplete"
    staged.write_text(json.dumps(result.model_dump(mode="json"), indent=1) + "\n")
    staged.rename(workdir / "plan.json")
    return result
