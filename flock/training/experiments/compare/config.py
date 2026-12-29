import hashlib
import json
import re
import string
from pathlib import Path
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from flock.training.experiments.mix import LabelRule
from flock.training.experiments.precision import PrecisionConfig

type Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
# Names become path components and run names: one safe component, no `-` run-name ambiguity
# is left to chance (run names are also checked unique).
type Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceConfig(_Frozen):
    """One pinned dataset arms draw rows from, with its per-row token counts.

    Args:
        uri (`str`): Local Lance dataset, the version that `counts` counted.
        version (`int` or `str`): Lance version number or tag.
        column (`str`, *optional*, defaults to `"text"`): The text column.
        counts (`str`): Directory of the counts table: Parquet files under `fragments/`, in row order, with the row's ordinal in `row` and its tokens (no special tokens) in the bench's `tokens_column`.
        exclude (`str`, *optional*): A `.npy` file of row ordinals no arm may draw, such as rows flagged for a phone number or email.
        labels (`str`, *optional*): Label table of the dataset at `version` (the layout [`LabelMask.resolve`] reads), which an arm's `keep` rules test.
    """

    uri: str
    version: int | str
    column: str = "text"
    counts: str
    exclude: str | None = None
    labels: str | None = None


class SizeConfig(_Frozen):
    """One proxy size: its Llama 3.2 shape, length, GPUs and the floors its verdicts use.

    Args:
        model (`dict[str, int]`): The shape: `hidden_size`, `intermediate_size`, `num_hidden_layers`, `num_attention_heads` and `num_key_value_heads`, replaced in Meta's Llama 3.2 1B config; RoPE and the vocabulary stay Meta's, as the scoring export assumes.
        updates (`int`): Optimizer updates of every run at this size.
        tokens_per_update (`int`): Mean trained targets per update; a run trains `updates * tokens_per_update` targets.
        gpus (`int`): GPUs per run: up to one node's, or whole nodes, which the job spans.
        seeds (`tuple[int, ...]`): Model initialization seeds; every seed reads the same rows.
        floors (`str`, *optional*): JSON file whose `floors` map each metric to its `pooled_sd`; `None` means no floor measured, and verdicts read so.
        h200_hours_per_run (`float`): Planned H200-h of one run, training and scoring, for the budget.
        lr (`float`, *optional*): AdamW's rate at this size, in place of the bench's.
        muon_lr (`float`, *optional*): Muon's rate at this size, in place of the bench's.
        keep (`tuple[int, ...]`, *optional*): Updates whose saves are kept and exported beside the final, as `runs/<run>/early/export-<update>`, to score how an early save ranks; each a multiple of the bench's `save_steps` below `updates`.
    """

    model: dict[str, int]
    updates: int = Field(gt=0)
    tokens_per_update: int = Field(gt=0)
    gpus: int = Field(gt=0)
    seeds: tuple[int, ...] = Field(min_length=1)
    floors: str | None = None
    h200_hours_per_run: float = Field(gt=0)
    lr: float | None = Field(default=None, gt=0)
    muon_lr: float | None = Field(default=None, gt=0)
    keep: tuple[int, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        shape = {
            "hidden_size",
            "intermediate_size",
            "num_hidden_layers",
            "num_attention_heads",
            "num_key_value_heads",
        }
        if set(self.model) != shape:
            raise ValueError(f"model must set exactly {sorted(shape)}")
        if min(self.model.values()) < 1:
            raise ValueError(f"model dimensions must be positive: {self.model}")
        heads, groups = self.model["num_attention_heads"], self.model["num_key_value_heads"]
        if self.model["hidden_size"] % heads or heads % groups:
            raise ValueError("heads must divide hidden_size and KV heads must divide heads")
        if self.model["hidden_size"] // heads % 2:
            raise ValueError("RoPE needs an even head width (hidden_size / heads)")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError(f"seeds repeat: {self.seeds}")
        return self

    @property
    def targets(self) -> int:
        return self.updates * self.tokens_per_update


class BenchConfig(_Frozen):
    """The fixed settings every run of a comparison shares; the defaults are the 400M bench of record (Ak's preset as swept at 20 tokens per parameter).

    A departure from a default is written in the config file, so it is named where it is read.

    Args:
        context (`int`, *optional*, defaults to `4096`): Tokens per row, BOS and EOS included; longer rows are cut.
        lr (`float`, *optional*, defaults to `3e-3`): AdamW's rate, for parameters Muon does not update.
        muon_lr (`float`, *optional*, defaults to `3e-3`): Muon's rate.
        betas (`tuple[float, float]`, *optional*, defaults to `(0.9, 0.99)`): AdamW's betas.
        weight_decay (`float`, *optional*, defaults to `0.0`): AdamW's weight decay.
        muon_weight_decay (`float`, *optional*, defaults to `0.1`): Muon's weight decay.
        muon_momentum (`float`, *optional*, defaults to `0.95`): Muon's momentum.
        warmup (`float`, *optional*, defaults to `0.01`): Fraction of the run warming up linearly; `1.0` with `decay` at `0` is a warm-up alone, ending at the peak.
        decay (`float`, *optional*, defaults to `0.2`): Final fraction of the run decaying linearly to zero.
        data_seed (`int`, *optional*, defaults to `0`): The reader's seed (fragment orders, block shuffles), the same for every run.
        draw_seed (`int`, *optional*, defaults to `0`): Seeds which rows arms draw.
        block_rows (`int`, *optional*, defaults to `262144`): The reader's shuffle block.
        fragment_lanes (`int`, *optional*, defaults to `16`): The reader's lanes per source.
        workers (`int`, *optional*, defaults to `4`): Loader workers (streams) per rank, at least one.
        tokens_column (`str`, *optional*, defaults to `"llama"`): Counts column of the model's tokenizer.
        tokenizer (`str`, *optional*): The counted tokenizer as `repo@revision`, recorded in each manifest.
        save_steps (`int`, *optional*, defaults to `3000`): Updates between resumable saves.
        min_read (`float`, *optional*, defaults to `0.98`): Smallest part of an arm's drawn rows its run may read; whole batches leave the rest unread.
    """

    context: int = 4096
    lr: float = 3e-3
    muon_lr: float = 3e-3
    betas: tuple[float, float] = (0.9, 0.99)
    weight_decay: float = 0.0
    muon_weight_decay: float = 0.1
    muon_momentum: float = 0.95
    warmup: float = Field(default=0.01, ge=0, le=1)
    decay: float = Field(default=0.2, ge=0, le=1)
    data_seed: int = 0
    draw_seed: int = 0
    block_rows: int = 1 << 18
    fragment_lanes: int = 16
    workers: int = Field(default=4, ge=1)
    tokens_column: str = "llama"
    tokenizer: str = "meta-llama/Llama-3.2-1B@4e20de362430cd3b72f300e6b0f18e50e7166e08"
    save_steps: int = 3000
    min_read: float = Field(default=0.98, gt=0, le=1)

    @property
    def phases(self) -> list[tuple[float, float, float, float]]:
        """The schedule from initialization as `(start, end, start ratio, end ratio)` in fractions of the run: a linear warm-up, a hold and a linear decay to zero (WSD), each left out when it has no width."""
        # Rounded so that a warm-up and a decay summing to 1 leave no sliver of a hold.
        stable = round(1 - self.decay, 12)
        phases = [(0.0, self.warmup, 0.0, 1.0), (self.warmup, stable, 1.0, 1.0)]
        phases.append((stable, 1.0, 1.0, 0.0))
        return [phase for phase in phases if phase[1] > phase[0]]


class ArmConfig(_Frozen):
    """One arm: each source's share of the trained targets, and how often its drawn rows are read.

    Args:
        shares (`dict[str, float]`): Trained share per source; they sum to one.
        passes (`dict[str, int]`, *optional*): Reads of each drawn row, by source (default one): a share of `s` at `p` passes draws `s / p` of the targets as unique rows.
        base (`str`, *optional*): Arm this one is judged against, in place of the comparison's `base`.
        keep (`dict[str, LabelRule]`, *optional*): By source, a rule on its label table: the arm draws only rows that pass it, so the source's share is filled from those rows alone.
        precision (`PrecisionConfig`, *optional*): Low-precision GEMMs for the arm's decoder linears, emulated; `None` trains in BF16 as every other run. Arms with the same shares draw the same rows, so two arms that differ only here compare precisions.
    """

    shares: dict[str, Share]
    passes: dict[str, Annotated[int, Field(ge=1)]] = Field(default_factory=dict)
    base: str | None = None
    keep: dict[str, LabelRule] = Field(default_factory=dict)
    precision: PrecisionConfig | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if abs(sum(self.shares.values()) - 1) > 1e-6:
            raise ValueError(f"shares sum to {sum(self.shares.values())}, not 1")
        if not set(self.passes) <= set(self.shares):
            raise ValueError("passes name a source the arm has no share of")
        if not set(self.keep) <= {source for source, share in self.shares.items() if share > 0}:
            raise ValueError("keep names a source the arm draws no rows from")
        return self


class LeaveOneOutConfig(_Frozen):
    """Arms that each leave one value of a labelled column out of one source of a base arm, such as one writer of a synthetic source.

    Each arm copies the base's shares and passes and keeps only the source's rows whose label is another of `values`. The draw is uniform over the rows left, so the other values fill the freed share in proportion to what they held in the base, and the source's share and the total stay the base's.

    Args:
        base (`str`): A named arm.
        source (`str`): A source of the base with a label table.
        column (`str`): Column of the label table.
        values (`tuple[str, ...]` or `tuple[int, ...]`): Every value the column holds over the source's drawable rows; the plan refuses a row with another. One arm per value.
        prefix (`str`, *optional*, defaults to `"no-"`): Arms are named `<prefix><value>`.
    """

    base: str
    source: str
    column: str
    values: tuple[str, ...] | tuple[int, ...] = Field(min_length=2)
    prefix: str = "no-"

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(set(self.values)) != len(self.values):
            raise ValueError(f"values repeat: {self.values}")
        return self


class SampleConfig(_Frozen):
    """A seeded swarm of arms whose shares are drawn from a Dirichlet distribution (as 343's swarm, after Olmix).

    Args:
        center (`dict[str, float]`): Mean share per source.
        concentration (`float`): Sum of the Dirichlet parameters; larger keeps draws nearer `center`.
        count (`int`): Arms drawn, named `<prefix>00`, `<prefix>01` and so on.
        seed (`int`): Seeds the draw.
        prefix (`str`, *optional*, defaults to `"s"`): Name prefix of the drawn arms.
    """

    center: dict[str, Share]
    concentration: float = Field(gt=0)
    count: int = Field(gt=0, le=1000)
    seed: int
    prefix: Name = "s"


class StartSave(_Frozen):
    """The earlier size and kept update one size of a second stage starts from.

    Args:
        size (`str`): The earlier comparison's size whose runs are continued, seed by seed.
        update (`int`): One of that size's `keep` updates; for an anneal, before its decay, where the learning rate is at its peak; for a start from weights, its last update too.
    """

    size: Name
    update: int = Field(gt=0)


class StartConfig(_Frozen):
    """The earlier comparison a second stage continues, such as an anneal after a base, or a mix after a warm-up on other text.

    Each run starts from the kept save of `arm`'s run of the same seed and draws no row the earlier comparison drew. An `anneal` takes the save's weights and optimizer state and decays the learning rate linearly from the size's peak to zero over its own updates. A start from `weights` takes the weights alone and trains with a fresh optimizer on the bench's own schedule, as a run from initialization would.

    Args:
        config (`str`): The earlier comparison's config file; its plan, in its workdir, pins what it drew.
        arm (`str`): The earlier arm whose runs are continued.
        saves (`dict[str, StartSave]`): For each size of this comparison, the earlier size and kept update its runs start from.
        mode (`str`, *optional*, defaults to `"anneal"`): `"anneal"` or `"weights"`.
    """

    config: str
    arm: Name
    saves: dict[Name, StartSave] = Field(min_length=1)
    mode: Literal["anneal", "weights"] = "anneal"


class CompareConfig(_Frozen):
    """A data comparison: sources, arms, sizes and the bench they share, with where it runs and what it may spend.

    Args:
        name (`str`): Comparison name; runs are `<name>.<arm>-<size>-s<seed>`.
        workdir (`str`): Directory every stage reads and writes.
        sources (`dict[str, SourceConfig]`): Datasets by name.
        sizes (`dict[str, SizeConfig]`): Proxy sizes; every arm runs at every size.
        arms (`dict[str, ArmConfig]`, *optional*): Named arms.
        sample (`SampleConfig`, *optional*): A drawn swarm, added to `arms`.
        leave_one_out (`LeaveOneOutConfig`, *optional*): Arms leaving one labelled value out of a base arm, added to `arms`.
        bench (`BenchConfig`, *optional*): Fixed settings; the defaults are the bench of record.
        base (`str`, *optional*): Arm the verdicts are against, unless an arm names its own.
        metrics (`tuple[str, ...]`, *optional*): Metrics of the verdict, named before any run.
        budget_h200h (`float`): The submit stage refuses a job that would pass it.
        submit (`str`): Command that submits one job, formatted with `name`, `gpus` (GPUs on each node), `nodes`, `hours` and `command`; it must use `nodes` once a size spans nodes.
        node_gpus (`int`, *optional*, defaults to `8`): GPUs on one node of the cluster `submit` sends to (8 H200, 4 GB200); a job packs as many runs of a size as fit, and a run on more GPUs spans whole nodes.
        score (`str`): Command that scores the listed runs' exports, formatted with `workdir` and `runs`.
        results (`str`): The results table (JSON lines) the read-out appends to.
        wandb_project (`str`, *optional*, defaults to `"proxy-recipe"`): Tracker project of the runs.
        start (`StartConfig`, *optional*): The earlier comparison every run continues from a kept save; `None` trains from initialization with the bench's warm-up, hold and decay.
    """

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    workdir: str
    sources: dict[Name, SourceConfig] = Field(min_length=1)
    sizes: dict[Name, SizeConfig] = Field(min_length=1)
    arms: dict[Name, ArmConfig] = Field(default_factory=dict)
    sample: SampleConfig | None = None
    leave_one_out: LeaveOneOutConfig | None = None
    bench: BenchConfig = BenchConfig()
    base: str | None = None
    metrics: tuple[str, ...] = (
        "base_easy:qa_bpb",
        "fineweb_en",
        "tw_text",
        "fineweb_zh_hant",
        "zh_tw:bpb",
    )
    budget_h200h: float = Field(gt=0)
    submit: str
    node_gpus: int = Field(default=8, gt=0, le=8)
    score: str
    results: str
    wandb_project: str = "proxy-recipe"
    start: StartConfig | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        arms = self.all_arms
        if not arms:
            raise ValueError("a comparison needs at least one arm")
        # Each source's clone sits beside its arm's manifest.
        if "manifest.json" in self.sources:
            raise ValueError("manifest.json is the arm manifest's name, not a source's")
        for name, arm in arms.items():
            if unknown := set(arm.shares) - set(self.sources):
                raise ValueError(f"arm {name} names unknown sources {sorted(unknown)}")
            if unlabelled := [s for s in arm.keep if self.sources[s].labels is None]:
                raise ValueError(f"arm {name} keeps rows of {unlabelled} by a label they lack")
        for name, size in self.sizes.items():
            if size.gpus > self.node_gpus and size.gpus % self.node_gpus:
                raise ValueError(
                    f"size {name} runs on {size.gpus} GPUs: past a node's {self.node_gpus}, "
                    "so whole nodes"
                )
            fields = {field for _, field, _, _ in string.Formatter().parse(self.submit)}
            if size.gpus > self.node_gpus and "nodes" not in fields:
                raise ValueError(f"size {name} spans nodes, and the submit line has no {{nodes}}")
            # `{gpus}` is a node's: as a job's total, Slurm would spread it over the nodes.
            if size.gpus > self.node_gpus and re.search(r"--gpus[ =]\{gpus\}", self.submit):
                raise ValueError(f"size {name} spans nodes: ask for --gpus-per-node {{gpus}}")
        if self.sample is not None and abs(sum(self.sample.center.values()) - 1) > 1e-6:
            raise ValueError("the sample's center must sum to 1")
        for name in arms:
            base = self.base_of(name)
            if base is not None and base not in arms:
                raise ValueError(f"base {base} is not an arm")
        runs = [
            self.run_name(arm, size_name, seed)
            for size_name, size in self.sizes.items()
            for arm in arms
            for seed in size.seeds
        ]
        if len(set(runs)) != len(runs):
            raise ValueError("two runs would share a name; rename an arm or a size")
        if self.start is not None and set(self.start.saves) != set(self.sizes):
            raise ValueError("start's saves must name each size once")
        for size_name, size in self.sizes.items():
            # The Trainer saves only every `save_steps` updates, and the final save is the export.
            if any(
                step % self.bench.save_steps or not 0 < step < size.updates for step in size.keep
            ):
                raise ValueError(
                    f"{size_name} keeps {size.keep}: each must be a multiple of "
                    f"{self.bench.save_steps} below {size.updates}"
                )
            # One spelling per meaning, so one choice has one digest.
            if list(size.keep) != sorted(set(size.keep)):
                raise ValueError(f"{size_name} keeps {size.keep}: list each update once, in order")
            # An anneal only decays. Otherwise the schedule rounds fractions down to whole updates,
            # and each phase of some width needs one.
            if self.start is not None and self.start.mode == "anneal":
                continue
            bench = self.bench
            if round(bench.warmup + bench.decay, 12) > 1:
                raise ValueError(f"{size_name}'s bench warmup and decay overlap")
            if any(
                int(end * size.updates) <= int(start * size.updates)
                for start, end, _, _ in bench.phases
            ):
                raise ValueError(
                    f"{size_name}'s {size.updates} updates leave a schedule phase empty"
                )
        return self

    @classmethod
    def load(cls, path: str | Path) -> Self:
        """Read a comparison from a JSON file."""
        return cls.model_validate_json(Path(path).read_text())

    @property
    def digest(self) -> str:
        """SHA-256 of what decides the rows, runs and verdicts, whatever the file's layout.

        The budget, the node size and the commands that submit, score and record are left out: raising a budget or moving the results table does not void a plan.
        """
        operational = {"budget_h200h", "submit", "node_gpus", "score", "results"}
        decided = self.model_dump(mode="json", exclude=operational)
        # Fields left unset hash as before they existed, so earlier plans still hold.
        for field in ("leave_one_out", "start"):
            if decided[field] is None:
                del decided[field]
        if self.start is not None and self.start.mode == "anneal":
            del decided["start"]["mode"]
        for source in decided["sources"].values():
            if source["labels"] is None:
                del source["labels"]
        for size in decided["sizes"].values():
            if not size["keep"]:
                del size["keep"]
        for arm in decided["arms"].values():
            if not arm["keep"]:
                del arm["keep"]
            if arm["precision"] is None:
                del arm["precision"]
            elif not arm["precision"]["native"]:
                del arm["precision"]["native"]
        return hashlib.sha256(json.dumps(decided, sort_keys=True).encode()).hexdigest()

    @property
    def all_arms(self) -> dict[str, ArmConfig]:
        """The named arms, then those leaving one value out, then the sampled ones in draw order."""
        arms = dict(self.arms)
        if (loo := self.leave_one_out) is not None:
            if loo.base not in self.arms:
                raise ValueError(f"leave_one_out's base {loo.base} is not a named arm")
            base = self.arms[loo.base]
            if base.shares.get(loo.source, 0) == 0 or loo.source in base.keep:
                raise ValueError(f"{loo.base} must draw {loo.source} with no keep rule of its own")
            for value in loo.values:
                # Arm names become paths and run names, so they pass the name pattern too.
                name = TypeAdapter(Name).validate_python(f"{loo.prefix}{value}")
                if name in arms:
                    raise ValueError(f"leave_one_out's arm {name} clashes with a named arm")
                others = tuple(v for v in loo.values if v != value)
                rule = LabelRule(column=loo.column, values=others)
                # The base's rules on other sources stay, so only the left-out value differs.
                keep = base.keep | {loo.source: rule}
                arms[name] = base.model_copy(update={"keep": keep, "base": loo.base})
        if self.sample is None:
            return arms
        sources = sorted(self.sample.center)
        alpha = [self.sample.concentration * self.sample.center[s] for s in sources]
        # A zero center keeps that source out of every drawn arm.
        drawn = np.zeros((self.sample.count, len(sources)))
        positive = [i for i, a in enumerate(alpha) if a > 0]
        rng = np.random.default_rng(self.sample.seed)
        drawn[:, positive] = rng.dirichlet([alpha[i] for i in positive], self.sample.count)
        width = len(str(self.sample.count - 1))
        sampled = {
            f"{self.sample.prefix}{k:0{width}d}": ArmConfig(
                shares={s: float(v) for s, v in zip(sources, row, strict=True) if v > 0}
            )
            for k, row in enumerate(drawn)
        }
        if clash := set(sampled) & set(arms):
            raise ValueError(f"sampled arm names clash with other arms: {sorted(clash)}")
        return arms | sampled

    def base_of(self, arm: str) -> str | None:
        """The arm `arm` is judged against: its own `base`, else the comparison's; none for the base itself."""
        # Named and leave-one-out arms carry their own base; sampled arms take the comparison's.
        # Read from the config, not `all_arms`, which redraws the whole swarm on every call.
        loo = self.leave_one_out
        if arm in self.arms and self.arms[arm].base is not None:
            base = self.arms[arm].base
        elif loo is not None and arm in {f"{loo.prefix}{value}" for value in loo.values}:
            base = loo.base
        else:
            base = self.base
        return None if base == arm else base

    def run_name(self, arm: str, size: str, seed: int) -> str:
        return f"{self.name}.{arm}-{size}-s{seed}"
