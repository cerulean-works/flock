"""Run tasks against a model: the one entry point the CLI and job runners call."""

import dataclasses
import hashlib
import json
import math
import os
import shutil
import stat
import statistics
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

import torch

from flock.eval import hub, store
from flock.eval.defaults import DEFAULT_BATCH_TOKENS, Dtype, Quant
from flock.eval.metrics import (
    best_choice,
    bits_per_byte,
    multiple_choice,
    pass_at_k,
    ranking_scores,
)
from flock.eval.model import Encoded, FlockCausalLM, ScoringModel
from flock.eval.provenance import Provenance
from flock.eval.results import (
    PARTIAL,
    Results,
    Sample,
    SuiteResult,
    TaskResult,
    WrittenResults,
    predictions_name,
    read_results,
    scale,
    tokens_name,
    write_generation_predictions,
    write_perplexity_predictions,
    write_predictions,
    write_tokens,
)
from flock.eval.tasks import (
    SUITES,
    TASKS,
    BehaviourTask,
    GenerativeTask,
    MCRequests,
    MultipleChoiceTask,
    PerplexityTask,
    Task,
    TextDoc,
    Truncation,
)
from flock.eval.tasks.suite import Suite, by_name, pins
from flock.eval.tokenizer import Tokenizer

# Why `evaluate` and `score_task` refuse an output that is already there, and what to do.
_ONE_RUN = (
    "one directory holds one run, and a run that crashed leaves its predictions behind. "
    "Pass a new out directory or delete this one."
)


@dataclass(frozen=True, slots=True)
class EvalConfig:
    """
    One eval run. Plain data, so it pickles to a remote worker.

    Args:
        model (`str`):
            The model as `repo@revision`, or a version in the Flock registry as `flock:org/path`, `flock:org/path@{number}`, `flock:org/path@{tag}` or `flock:org/path@primary`, with folders in the path, for a project's model in your default org `flock:project:path[@version]`, or a local folder as `local:folder@digest`.
        tasks (`tuple[str, ...]`, *optional*):
            Registry names of the tasks to run, in order.
        out (`Path`, *optional*):
            Where to write `results.json` and `predictions/<task>.jsonl`. Nothing is written if not set.
        limit (`int`, *optional*):
            Score only each task's first `limit` docs, for quick checks.
        batch_tokens (`int`, *optional*):
            Passed to [`~eval.model.ScoringModel`].
        dtype (`Dtype`, *optional*, defaults to `"bfloat16"`):
            The weights' dtype, `"bfloat16"` or `"float32"`. Log-softmax always runs in FP32.
        device (`str`, *optional*):
            Where to run. Defaults to CUDA when available.
        wandb_project (`str`, *optional*):
            Also log the summary to this tracker project through the `wandb` SDK.
        command (`str`, *optional*):
            The command line recorded in the provenance, or `None` if not given. The CLI passes its own command line.
        suites (`tuple[str, ...]`, *optional*):
            Registry names of the suites to run. Their tasks run after `tasks`, each task once, and each suite and the suites it holds are scored.
        add_bos (`bool`, *optional*, defaults to `False`):
            Passed to [`~eval.model.ScoringModel`]. Set it for Gemma models, as OLMES does.
        tokens (`bool`, *optional*, defaults to `True`):
            With `out`, write each multiple-choice task's per-token values beside its predictions, as `predictions/<task>.tokens.parquet`: each choice's tokens with their values (see [Per-token values](results#per-token-values)).
        run_code (`bool`, *optional*, defaults to `False`):
            Score tasks that run the model's continuations as programs (`runs_code`, such as `lbpp`). Their guard is not a sandbox: the programs run as the evaluating user, so set it only where that user's files and network access can be risked. Without it, a run with such a task fails before the model loads.
        shard (`tuple[int, int]`, *optional*):
            Score only shard `i` of `n`, given as `(i, n)` with `i` from 1: the tasks [`shard_tasks`] puts there. Its results hold those tasks and no suite; [`merge_shards`] joins the shards' folders into the run's results.
        seconds (`dict[str, float]`, *optional*):
            With `shard`, each task's scoring seconds as a run measured them (`TaskResult.seconds`), which balance the shards. Every shard of a run must get the same.
        quant (`Quant`, *optional*):
            Score the model with its linear layers in this 4-bit format, emulated (see [`~eval.quant.FORMATS`]). Every task and suite name gets `@<format>`, so the results are never compared with an unquantized run's.
        resume (`bool`, *optional*, defaults to `False`):
            Finish the run a killed process left in `out`: keep the tasks its `partial.json` holds and score the rest. Those must be the first tasks of this run, with the same settings, flock commit, GPU type and library versions. The tasks still to score and the suites are this run's. A new or empty `out` starts a run as usual, so a job that may be restarted before it finishes can always set it. A finished run is refused. Only one process may use `out` at a time.

    Raises:
        `ValueError`: if no task or suite is given, a task or suite repeats, `limit` or `batch_tokens` is less than 1, `dtype` is not `"bfloat16"` or `"float32"`, `shard` is not `(i, n)` with `1 <= i <= n`, `seconds` is given without `shard` or holds a value that isn't a number of at least 0, `resume` is set without `out`, a shard would log to the tracker, or `quant` isn't a format, is given with `"float32"`, with `shard` or with `wandb_project`, or `resume` is set with a learned format (`w4_flip256`), before any model loads.
    """

    model: str
    tasks: tuple[str, ...] = ()
    out: Path | None = None
    limit: int | None = None
    batch_tokens: int = DEFAULT_BATCH_TOKENS
    dtype: Dtype = "bfloat16"
    device: str | None = None
    wandb_project: str | None = None
    command: str | None = None
    suites: tuple[str, ...] = ()
    add_bos: bool = False
    tokens: bool = True
    run_code: bool = dataclasses.field(default=False, kw_only=True)
    shard: tuple[int, int] | None = dataclasses.field(default=None, kw_only=True)
    seconds: dict[str, float] = dataclasses.field(default_factory=dict, kw_only=True)
    quant: Quant | None = dataclasses.field(default=None, kw_only=True)
    resume: bool = dataclasses.field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if not self.tasks and not self.suites:
            raise ValueError("give at least one task or suite")
        if len(set(self.tasks)) != len(self.tasks):
            raise ValueError(f"tasks repeat: {self.tasks}")
        if len(set(self.suites)) != len(self.suites):
            raise ValueError(f"suites repeat: {self.suites}")
        # `MultipleChoiceTask.load` and `ScoringModel` check these too, but a config is plain data
        # that may be built where no task or model loads, such as before it goes to a worker.
        if self.limit is not None and self.limit < 1:
            raise ValueError(f"limit must be at least 1, got {self.limit}")
        if self.batch_tokens < 1:
            raise ValueError(f"batch_tokens must be at least 1, got {self.batch_tokens}")
        if self.dtype not in get_args(Dtype):
            raise ValueError(f"dtype must be bfloat16 or float32, got {self.dtype}")
        if self.shard is not None and not 1 <= self.shard[0] <= self.shard[1]:
            raise ValueError(f"shard must be (i, n) with 1 <= i <= n, got {self.shard}")
        if self.seconds and self.shard is None:
            raise ValueError("seconds balance shards: give shard too")
        # A bool is an int to Python but no time; a negative time would pull tasks onto a shard.
        wrong = [name for name, value in self.seconds.items() if type(value) not in (int, float)]
        if wrong or any(not value >= 0 for value in self.seconds.values()):
            raise ValueError(
                f"seconds must be numbers of at least 0; check {wrong or 'the values'}"
            )
        if self.resume and self.out is None:
            raise ValueError("resume needs out, the folder of the run to finish")
        # A shard's results are part of a run: the tracker would show them as a whole one.
        if self.shard is not None and self.wandb_project is not None:
            raise ValueError("a shard isn't logged: merge the shards, then flock eval log")
        if self.quant is not None and self.quant not in get_args(Quant):
            raise ValueError(f"quant must be one of {get_args(Quant)}, got {self.quant}")
        # The 4-bit values are exact in BF16, and the format's own rounding is what is scored.
        if self.quant is not None and self.dtype != "bfloat16":
            raise ValueError("a quantized run loads its weights in bfloat16")
        # `merge_shards` plans the run's names again, without the format.
        if self.quant is not None and self.shard is not None:
            raise ValueError("a quantized run isn't sharded")
        # 4-bit scores never sit beside BF16 ones, and the tracker's notes and boards read BF16.
        if self.quant is not None and self.wandb_project is not None:
            raise ValueError("a quantized run isn't logged to the tracker")
        # A resumed process learns the tile map again, and it may not be the killed one's.
        if self.quant == "w4_flip256" and self.resume:
            raise ValueError(f"a {self.quant} run can't be resumed: its map is learned per process")


def evaluate(config: EvalConfig) -> Results:
    """
    Loads the model, collects the provenance, scores every task and suite and writes the results, then logs them to the tracker if `wandb_project` is set. With `shard`, scores only that shard's tasks and no suite.

    With `out`, each finished task is kept in `out/partial.json` until `results.json` is written, so a run that is killed loses only the task it was scoring: `resume` finishes it. The results of a resumed run are those of an uninterrupted one but for its clock and its provenance's `created_at`, the start of the process that finished its first task, and `command`, the last one.

    Raises:
        `KeyError`: if a task or suite name isn't in its registry.
        `ValueError`: if a task runs code and `config.run_code` isn't set, two different tasks, or two different suites, to run share a name, a task and a suite share a name, a task is named `suites`, a perplexity task's window is above the model's `max_length`, a request's continuation changes its context's tokens on a [`~eval.tokenizer.SentencePieceTokenizer`], or the run to resume isn't this one: its tasks, limit, task hashes, files or provenance differ, or its flock commit doesn't name its code.
        `TypeError`: if a generative task is run on a Flock model, which can't generate.
        `FileExistsError`: if `config.out` exists and isn't an empty directory, unless `config.resume` is set and it holds an unfinished run.
        `FileNotFoundError`, `OSError`: if `FLOCK_EVAL_HUB` is set and a dataset a task reads isn't staged there, or can't be read there (see `hub.check_staged`).
        `PermissionError`: if `FLOCK_EVAL_STORE` names a folder that isn't only yours (see [`~eval.store.root`]).
    """
    tasks, held = _plan(config.tasks, config.suites, config.quant)
    # `results.json` is written whole after the last task, so a folder that has one is finished,
    # even if the process died before it removed `partial.json`.
    earlier = None
    if config.resume and config.out is not None and (config.out / "results.json").exists():
        (config.out / PARTIAL).unlink(missing_ok=True)
        raise FileExistsError(
            f"{config.out} holds a finished run, so there is nothing to resume. To put it on the "
            "tracker, use `flock eval log`."
        )
    if config.out is not None and (config.out / PARTIAL).exists():
        partial = config.out / PARTIAL
        earlier = WrittenResults.read(str(partial), lambda _: partial.read_text())
        # A run that stopped in its first task and wrote no predictions left nothing to keep.
        if not config.resume and (earlier.tasks or _has_outputs(config.out)):
            raise FileExistsError(
                f"{config.out} holds an unfinished run: finish it with `resume` (`--resume`), "
                "pass a new out directory or delete this one."
            )
    else:
        _check_out(config.out)

    # Running model-written programs is never implied by a suite's name, so it fails here.
    runs_code = [task.name for task in tasks if isinstance(task, GenerativeTask) and task.runs_code]
    if runs_code and not config.run_code:
        raise ValueError(
            f"{runs_code} run the model's programs; pass run_code (`--run-code`) to allow it"
        )
    if config.shard is not None:
        index, count = config.shard
        tasks = shard_tasks(tasks, count, config.seconds)[index - 1]
        # A suite's members may be scored in other shards, so `merge_shards` scores the suites.
        held = []

    # Every staged copy the run reads is checked before the model loads, so a missing one costs
    # no GPU time and no tasks scored for nothing.
    if root := hub.root():
        hub.check_staged(root, pins(tasks))
    # So is the request store's folder.
    store.root()
    if earlier is not None and earlier.tasks:
        _check_finished(earlier, tasks, config)

    model = ScoringModel.from_pretrained(
        config.model,
        device=config.device,
        dtype=getattr(torch, config.dtype),
        batch_tokens=config.batch_tokens,
        add_bos=config.add_bos,
    )
    if config.quant is not None:
        # Imported here: only a quantized run needs it.
        from flock.eval.quant import FORMATS, quantize_model

        quantize_model(model, FORMATS[config.quant])
    # Checked before scoring, so a model too short for a perplexity task, or one that can't
    # generate, fails in seconds rather than after every task before it.
    for task in tasks:
        if isinstance(task, PerplexityTask) and task.window > model.max_length:
            raise ValueError(
                f"{task.name}: window {task.window} is above {model.name}'s max_length "
                f"{model.max_length}"
            )
        if isinstance(task, GenerativeTask) and isinstance(model.model, FlockCausalLM):
            raise TypeError(f"{task.name}: a Flock model can't generate; export it to score")
    # A resegmented context fails the same way, not after the tasks before it. Preparing twice
    # costs less than holding every task's tokens at once, and only such a model refuses.
    if model.checks_resegmentation:
        for task in tasks:
            if isinstance(task, MultipleChoiceTask):
                try:
                    prepare_task(model, task, config.limit)
                except ValueError as error:
                    raise ValueError(f"{task.name}: {error}") from error
    # Collected before scoring, so the commit's dirty flag describes the tree as scoring starts
    # and `created_at` is when scoring started, as lm-evaluation-harness records `start_date`.
    provenance = Provenance.collect(
        model=model.name,
        model_digest=model.digest,
        model_org=model.flock_ref.org if model.flock_ref else None,
        model_project=model.flock_ref.project if model.flock_ref else None,
        model_path=model.flock_ref.path if model.flock_ref else None,
        command=config.command,
        device=model.device,
        dtype=model.dtype,
        batch_tokens=model.batch_tokens,
        max_length=model.max_length,
        tokenizer=model.tokenizer_name,
        tokenizer_hash=model.tokenizer_hash,
        add_bos=model.add_bos,
        attention=model.attention,
        sdpa_backend=model.sdpa_backend,
    )
    # Another process may have started in `out` while this one loaded the model.
    if config.out is not None and not config.resume and _has_outputs(config.out):
        raise FileExistsError(f"{config.out} is in use by another run: {_ONE_RUN}")
    task_results = []
    if earlier is not None and config.out is not None and config.resume:
        # A run with no finished task has nothing another instrument could mix with.
        differs = _provenance_differs(earlier.provenance, provenance) if earlier.tasks else []
        if differs:
            changes = [
                f"{name} {getattr(earlier.provenance, name)!r}, now {getattr(provenance, name)!r}"
                for name in differs
            ]
            raise ValueError(f"can't resume {config.out}: it ran with {'; '.join(changes)}")
        if earlier.tasks:
            provenance = dataclasses.replace(provenance, created_at=earlier.provenance.created_at)
        task_results = list(earlier.tasks)
        # Files of a task the killed process hadn't finished. This run may no longer plan it, so
        # they are found in the folder and not by name.
        kept = {predictions_name(result.task) for result in task_results}
        kept |= {tokens_name(result.task) for result in task_results}
        for pattern in ("*.jsonl", "*.tokens.parquet"):
            for path in (config.out / "predictions").glob(pattern):
                if f"predictions/{path.name}" not in kept:
                    path.unlink()

    # Written before the first task too, so a run killed while scoring it can be resumed.
    if config.out is not None:
        Results(provenance, task_results).write_partial(config.out)
    for task in tasks[len(task_results) :]:
        result = score_task(
            model,
            task,
            config.limit,
            config.out,
            config.tokens,
            run_code=config.run_code,
        )
        task_results.append(result)
        if config.out is not None:
            Results(provenance, task_results).write_partial(config.out)

    results = Results(provenance, task_results, score_suites(held, task_results))

    if config.out is not None:
        results.write(config.out)
        (config.out / PARTIAL).unlink()
    if config.wandb_project is not None:
        # Imported here so importing this module, as training loops do for `prepare_task` and
        # `score_prepared`, doesn't import wandb.
        from flock.eval.tracking import log_to_tracker

        log_to_tracker(
            results.to_dict(),
            config.wandb_project,
            results_file=config.out / "results.json" if config.out is not None else None,
            # One process scores on one device.
            gpus=1 if model.device.type == "cuda" else None,
        )

    return results


def score_suites(suites: Iterable[Suite], tasks: Iterable[TaskResult]) -> list[SuiteResult]:
    """
    Scores and hashes `suites` from their tasks' results, as [`evaluate`] does, so a training loop that scores tasks between steps gets the same suite scores and hashes.

    Args:
        suites (`Iterable[Suite]`):
            The suites, each after the suites it holds, as a `Suite`'s `suites` lists them.
        tasks (`Iterable[TaskResult]`):
            The results of every task under them.

    Raises:
        `KeyError`: if a task or member suite under a suite has no result, or comes later in `suites`.
    """
    # Suite scores are means of the per-task means already on the host. A suite's hash covers
    # each member's hash, and members come first, so equal hashes mean the same members scored
    # the same requests all the way down.
    tasks = list(tasks)
    metrics = {result.task: result.metrics for result in tasks}
    num_docs = {result.task: result.num_docs for result in tasks}
    hashes = {result.task: result.task_hash for result in tasks}
    results = []
    for suite in suites:
        score = suite.score(metrics, num_docs) if suite.scored else None
        members = [member.name for member in suite.members]
        definition = {
            "suite": suite.name,
            "metric": suite.metric,
            "scored": suite.scored,
            "members": [[name, hashes[name]] for name in members],
        }
        # Only where it is set, so the hashes of suites defined before it stay.
        if suite.micro:
            definition["micro"] = True
        if suite.flat:
            definition["flat"] = True
        hashes[suite.name] = hashlib.sha256(
            json.dumps(definition, sort_keys=True).encode()
        ).hexdigest()
        results.append(SuiteResult(suite.name, hashes[suite.name], members, suite.metric, score))
    return results


def _plan(
    task_names: Iterable[str], suite_names: Iterable[str], quant: str | None = None
) -> tuple[list[Task], list[Suite]]:
    """The tasks a run of `task_names` and `suite_names` scores, in order, and the suites it scores, each after its members, checked against each other before any model loads. With `quant`, each task and suite is named `<name>@<quant>`, which also changes every hash."""
    task_names, suite_names = tuple(task_names), tuple(suite_names)
    _check_names("tasks", task_names, TASKS)
    _check_names("suites", suite_names, SUITES)

    # The named tasks run first, then each suite's tasks not yet listed, each task once. Every
    # suite reached is scored, each after its members.
    suites = [SUITES[name] for name in suite_names]
    tasks = [TASKS[name] for name in task_names]
    if quant is not None:
        # One copy per definition, so a member that two suites share stays one task.
        renamed: dict[int, Task | Suite] = {}

        def tagged[T: Task | Suite](item: T) -> T:
            if id(item) not in renamed:
                if isinstance(item, Suite):
                    members = tuple(tagged(member) for member in item.members)
                    renamed[id(item)] = dataclasses.replace(
                        item, name=f"{item.name}@{quant}", members=members
                    )
                else:
                    renamed[id(item)] = dataclasses.replace(item, name=f"{item.name}@{quant}")
            return renamed[id(item)]  # ty: ignore[invalid-return-type]

        suites = [tagged(suite) for suite in suites]
        tasks = [tagged(task) for task in tasks]
    for suite in suites:
        tasks.extend(suite.tasks)
    tasks = list(by_name(tasks).values())
    held = []
    for suite in suites:
        held.extend(suite.suites)
    held = list(by_name(held).values())
    # The tracker logs suite scores as `suites/<suite>` beside `<task>/<metric>`.
    if any(task.name == "suites" for task in tasks):
        raise ValueError("a task can't be named suites: suite scores are logged under that name")
    # Results and suite hashes look members up by name, so a suite can't share one with a task.
    clashes = sorted({task.name for task in tasks} & {suite.name for suite in held})
    if clashes:
        raise ValueError(f"a task and a suite share the names {clashes}")
    return tasks, held


def shard_tasks(
    tasks: Sequence[Task], count: int, seconds: Mapping[str, float]
) -> list[list[Task]]:
    """
    Splits `tasks` into `count` shards of about equal scoring time, each keeping the order of `tasks`. Every shard of a run computes the same split from the same arguments.

    The longest task goes first, each onto the shard with the least time so far, ties to the earlier task and the lower shard: Graham's longest-processing-time rule, whose longest shard is within 4/3 of the best split's. A task missing from `seconds` weighs the mean of the run's tasks that have one, or 1 when none has.

    Raises:
        `ValueError`: if `count` is less than 1.
    """
    if count < 1:
        raise ValueError(f"count must be at least 1, got {count}")
    known = [seconds[task.name] for task in tasks if task.name in seconds]
    fallback = statistics.fmean(known) if known else 1.0
    weights = [seconds.get(task.name, fallback) for task in tasks]

    # `sorted` is stable, so equal weights keep the run's order.
    loads = [0.0] * count
    positions: list[list[int]] = [[] for _ in range(count)]
    for position in sorted(range(len(tasks)), key=lambda p: -weights[p]):
        lightest = loads.index(min(loads))
        loads[lightest] += weights[position]
        positions[lightest].append(position)
    return [[tasks[p] for p in sorted(shard)] for shard in positions]


def merge_shards(
    folders: Sequence[Path],
    out: Path,
    tasks: tuple[str, ...] = (),
    suites: tuple[str, ...] = (),
) -> Results:
    """
    Joins the folders of a run's shards (see [`EvalConfig`]'s `shard`) into one run in `out`: a `results.json` with every task in the order one run scores them and every suite scored, as [`evaluate`] writes it, and the shards' predictions beside it.

    The provenance is the shards' own, which must agree in everything but `created_at`, the earliest shard's, and `command`, the first folder's.

    Args:
        folders (`Sequence[Path]`):
            Each shard's `out`.
        out (`Path`):
            A new or empty directory for the run.
        tasks (`tuple[str, ...]`, *optional*), suites (`tuple[str, ...]`, *optional*):
            The tasks and suites the shards were run with.

    Raises:
        `KeyError`: if a task or suite name isn't in its registry.
        `ValueError`: if no folder is given, the shards' provenance differs in another field, a shard's file isn't of the current schema, the shards used different doc limits, a task is in two shards, or the shards' tasks aren't the run's, before anything is written; or a folder's `results.json` isn't a results file.
        `FileNotFoundError`: if a folder has no `results.json`.
        `FileExistsError`: if `out` exists and isn't an empty directory.
    """
    planned, held = _plan(tasks, suites)
    _check_out(out)
    if not folders:
        raise ValueError("give at least one shard folder")
    shards = [read_results(str(folder)) for folder in folders]

    # Shards of one run are one instrument on one commit; only when and how each started differ.
    first = shards[0].provenance
    for folder, shard in zip(folders, shards, strict=True):
        if differs := _provenance_differs(first, shard.provenance):
            raise ValueError(f"{folder} and {folders[0]} differ in provenance {differs}")
    scored: dict[str, TaskResult] = {}
    for folder, shard in zip(folders, shards, strict=True):
        for result in shard.tasks:
            if result.task in scored:
                raise ValueError(f"{result.task} is in two shards; {folder} is the second")
            scored[result.task] = result
    # One run scores every task with one doc limit.
    limits = {result.limit for result in scored.values()}
    if len(limits) > 1:
        raise ValueError(f"the shards were scored with different limits {sorted(limits, key=str)}")
    names = [task.name for task in planned]
    missing, extra = sorted(set(names) - set(scored)), sorted(set(scored) - set(names))
    if missing or extra:
        raise ValueError(f"the shards miss the run's tasks {missing} and hold others {extra}")

    task_results = [scored[name] for name in names]
    provenance = dataclasses.replace(
        first, created_at=min(shard.provenance.created_at for shard in shards)
    )
    results = Results(provenance, task_results, score_suites(held, task_results))
    # A shard is written by this version of `evaluate`, so an older layout is no shard of it.
    for folder, shard in zip(folders, shards, strict=True):
        if shard.schema_version != results.schema_version:
            raise ValueError(f"{folder} has schema {shard.schema_version}, not a shard's")
    # Only the files of the tasks a folder scored, each in one shard, so no two names meet.
    # Each copy is created with its source's mode, so a private task's rows are never open to
    # others, not even while they are copied.
    (out / "predictions").mkdir(parents=True, exist_ok=True)
    for folder, shard in zip(folders, shards, strict=True):
        for result in shard.tasks:
            for name in (predictions_name(result.task), tokens_name(result.task)):
                if not (folder / name).exists():
                    continue
                with (folder / name).open("rb") as source:
                    mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)
                    copy = os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
                    os.fchmod(copy, mode)  # The umask may have cut the mode it was created with.
                    with open(copy, "wb") as target:
                        shutil.copyfileobj(source, target)
    results.write(out)
    return results


def _check_names(kind: str, names: tuple[str, ...], registry: Mapping[str, object]) -> None:
    """Raises `KeyError` if a name isn't in its registry, before any model loads."""
    # Checked here, not in `EvalConfig`: a config is plain data that may be built where the
    # registry differs from the worker's.
    unknown = [name for name in names if name not in registry]
    if unknown:
        raise KeyError(f"unknown {kind} {unknown}; known: {sorted(registry)}")


def _has_outputs(out: Path) -> bool:
    """Whether a run has written predictions or results in `out`."""
    return (out / "predictions").exists() or (out / "results.json").exists()


def _provenance_differs(a: Provenance, b: Provenance) -> list[str]:
    """The fields in which two parts of one run can't differ and do: all but when and how each was started."""
    return [
        field.name
        for field in dataclasses.fields(a)
        if field.name not in ("created_at", "command")
        and getattr(a, field.name) != getattr(b, field.name)
    ]


def _check_finished(earlier: WrittenResults, tasks: Sequence[Task], config: EvalConfig) -> None:
    """Raises `ValueError` unless the tasks in `earlier`, a killed run's `partial.json`, are the first of `tasks` and scored what this run would score. Its provenance is compared once the model has loaded."""
    assert config.out is not None  # `earlier` was read there.
    # Two runs of changed or unnamed code can share these labels.
    commit = earlier.provenance.flock_commit
    if commit == "unknown" or commit.endswith("-dirty"):
        raise ValueError(
            f"can't resume {config.out}: its flock commit is {commit!r}, which doesn't name the "
            "code that ran; run it again in a new directory"
        )
    finished = [result.task for result in earlier.tasks]
    planned = [task.name for task in tasks]
    if finished != planned[: len(finished)]:
        raise ValueError(
            f"can't resume {config.out}: it finished {finished}, but this run starts with "
            f"{planned[: len(finished)]}"
        )

    for task, result in zip(tasks, earlier.tasks, strict=False):
        if result.limit != config.limit:
            raise ValueError(
                f"can't resume {config.out}: {task.name} was scored with limit {result.limit}, "
                f"now {config.limit}"
            )
        # Every task writes predictions; only one that scores choices writes per-token values.
        tokens = config.tokens and not isinstance(task, PerplexityTask | GenerativeTask)
        for name, expected in (
            (predictions_name(task.name), True),
            (tokens_name(task.name), tokens),
        ):
            if (config.out / name).exists() != expected:
                state = "is missing" if expected else "is there, and this run writes none"
                raise ValueError(f"can't resume {config.out}: {name} {state}")
        # The rows may have changed under one pin, as a staged copy can.
        if isinstance(task, PerplexityTask):
            task_hash = task.task_hash(task.load(config.limit))
        else:
            task_hash = task.requests(*task.load(config.limit)).hash
        if result.task_hash != task_hash:
            raise ValueError(
                f"can't resume {config.out}: {task.name} has task hash {result.task_hash}, "
                f"now {task_hash}"
            )


def _check_out(out: Path | None) -> None:
    """Raises `FileExistsError` if `out` exists and isn't an empty directory."""
    if out is None or not out.exists():
        return
    # Old predictions next to a new results.json would mix two runs. A run killed while it first
    # wrote `partial.json` leaves only its temporary file, which holds no task.
    if not out.is_dir() or any(path.name != f"{PARTIAL}.tmp" for path in out.iterdir()):
        raise FileExistsError(f"{out} is not an empty directory: {_ONE_RUN}")


@dataclass(frozen=True, slots=True)
class PreparedMultipleChoice:
    """
    A multiple-choice task's requests and their token ids, built once by [`prepare_task`].

    Args:
        task (`MultipleChoiceTask`):
            The task.
        limit (`int` or `None`):
            The doc limit it was prepared with, `None` for every doc.
        tokenizer (`PreTrainedTokenizerBase` or `SentencePieceTokenizer`):
            The tokenizer `encoded` comes from.
        add_bos (`bool`):
            Whether `encoded`'s contexts start with BOS, as the model's `add_bos` said.
        requests (`MCRequests`):
            The docs, their requests and the task hash.
        encoded (`tuple[Encoded, ...]`):
            Each request's token ids, in request order.
        stages (`dict[str, float]`):
            Wall seconds of each stage of preparing it, as [`TaskResult`]'s `stages`.
    """

    task: MultipleChoiceTask
    limit: int | None
    tokenizer: Tokenizer
    add_bos: bool
    requests: MCRequests
    encoded: tuple[Encoded, ...]
    stages: dict[str, float]


@dataclass(frozen=True, slots=True)
class PreparedPerplexity:
    """
    A perplexity task's docs and their token ids, built once by [`prepare_task`].

    Args:
        task (`PerplexityTask`):
            The task.
        limit (`int` or `None`):
            The doc limit it was prepared with, `None` for every doc.
        tokenizer (`PreTrainedTokenizerBase` or `SentencePieceTokenizer`):
            The tokenizer `token_ids` comes from.
        docs (`tuple[TextDoc, ...]`):
            The scored docs, in order.
        task_hash (`str`):
            The task hash over `docs`.
        token_ids (`tuple[list[int], ...]`):
            Each doc's token ids, in doc order.
        stages (`dict[str, float]`):
            Wall seconds of each stage of preparing it, as [`TaskResult`]'s `stages`.
    """

    task: PerplexityTask
    limit: int | None
    tokenizer: Tokenizer
    docs: tuple[TextDoc, ...]
    task_hash: str
    token_ids: tuple[list[int], ...]
    stages: dict[str, float]


@dataclass(frozen=True, slots=True)
class PreparedGenerative:
    """
    A generative task's requests and their contexts' token ids, built once by [`prepare_task`].

    Args:
        task (`GenerativeTask`):
            The task.
        limit (`int` or `None`):
            The doc limit it was prepared with, `None` for every doc.
        tokenizer (`PreTrainedTokenizerBase` or `SentencePieceTokenizer`):
            The tokenizer `contexts` comes from.
        add_bos (`bool`):
            Whether `contexts` start with BOS, as the model's `add_bos` said.
        requests (`MCRequests`):
            The docs, one request per reference answer (the doc's context and the reference) and the task hash.
        prompts (`tuple[str, ...]`):
            Each doc's context, few-shot examples included, in doc order.
        contexts (`tuple[list[int], ...]`):
            Each doc's context token ids, in doc order.
        stages (`dict[str, float]`):
            Wall seconds of each stage of preparing it, as [`TaskResult`]'s `stages`.
    """

    task: GenerativeTask
    limit: int | None
    tokenizer: Tokenizer
    add_bos: bool
    requests: MCRequests
    prompts: tuple[str, ...]
    contexts: tuple[list[int], ...]
    stages: dict[str, float]


# What `prepare_task` returns for each kind of task.
type PreparedTask = PreparedMultipleChoice | PreparedPerplexity | PreparedGenerative


def score_task(
    model: ScoringModel,
    task: Task,
    limit: int | None = None,
    out: Path | None = None,
    tokens: bool = False,
    *,
    run_code: bool = False,
) -> TaskResult:
    """
    Scores one task with an already loaded model. A training loop that scores the same task at many steps calls [`prepare_task`] once and [`score_prepared`] at each step instead, which gives the same result.

    Args:
        model (`ScoringModel`):
            The model to score.
        task (`MultipleChoiceTask` or `PerplexityTask`):
            The task.
        limit (`int`, *optional*):
            Score only the first `limit` docs.
        out (`Path`, *optional*):
            Write per-doc scores to `out/predictions/<task>.jsonl`. A training loop gives each step its own `out`. No `results.json` is written: that is [`evaluate`]'s job.
        tokens (`bool`, *optional*, defaults to `False`):
            With `out`, also write a multiple-choice task's per-token values, as [`EvalConfig`]'s `tokens`.
        run_code (`bool`, *optional*, defaults to `False`):
            Allow a task that runs the model's continuations as programs, as [`EvalConfig`]'s `run_code`.

    Raises:
        `ValueError`: if a task runs code without `run_code`, `limit` is less than 1, or a request's continuation changes its context's tokens on a [`~eval.tokenizer.SentencePieceTokenizer`].
        `FileExistsError`: if the predictions file already exists, before anything is scored.
    """
    prepared = prepare_task(model, task, limit)
    return score_prepared(model, prepared, out, tokens, run_code=run_code)


def prepare_task(model: ScoringModel, task: Task, limit: int | None = None) -> PreparedTask:
    """
    Loads a task's docs and tokenizes everything it scores with `model`'s tokenizer, for [`score_prepared`] to score at every evaluation step without loading or tokenizing again.

    Args:
        model (`ScoringModel`):
            The model whose tokenizer and `add_bos` to use. Any model with the same tokenizer object and `add_bos` can score the result.
        task (`MultipleChoiceTask` or `PerplexityTask`):
            The task.
        limit (`int`, *optional*):
            Prepare only the first `limit` docs.

    Raises:
        `ValueError`: if `limit` is less than 1, or a request's continuation changes its context's tokens on a [`~eval.tokenizer.SentencePieceTokenizer`].
    """
    # Each stage's wall seconds, for `TaskResult.stages`: what a store of rows and token ids
    # saves shows in `load` and `encode`.
    start = time.perf_counter()
    if isinstance(task, PerplexityTask):
        docs = task.load(limit)
        loaded = time.perf_counter()
        token_ids = tuple(model.tokenize([doc.text for doc in docs]))
        return PreparedPerplexity(
            task=task,
            limit=limit,
            tokenizer=model.tokenizer,
            docs=tuple(docs),
            task_hash=task.task_hash(docs),
            token_ids=token_ids,
            stages={"load": loaded - start, "encode": time.perf_counter() - loaded},
        )

    docs, shots = task.load(limit)
    loaded = time.perf_counter()
    requests = task.requests(docs, shots)
    built = time.perf_counter()
    stages = {"load": loaded - start, "requests": built - loaded}
    if isinstance(task, GenerativeTask):
        # A doc's references aren't scored, so only its context is tokenized, once: the context
        # of its first request, as its choices are consecutive requests.
        prompts, first = [], 0
        for doc in docs:
            if len({choice.context for choice in doc.choices}) != 1:
                raise ValueError(f"{task.name}: doc {doc.id}: references with different contexts")
            prompts.append(requests.requests[first].context)
            first += len(doc.choices)
        contexts = tuple(model.encode_contexts(prompts))
        return PreparedGenerative(
            task=task,
            limit=limit,
            tokenizer=model.tokenizer,
            add_bos=model.add_bos,
            requests=requests,
            prompts=tuple(prompts),
            contexts=contexts,
            stages={**stages, "encode": time.perf_counter() - built},
        )
    encoded = tuple(model.encode_requests(requests.requests))
    return PreparedMultipleChoice(
        task=task,
        limit=limit,
        tokenizer=model.tokenizer,
        add_bos=model.add_bos,
        requests=requests,
        encoded=encoded,
        stages={**stages, "encode": time.perf_counter() - built},
    )


def score_prepared(
    model: ScoringModel,
    prepared: PreparedTask,
    out: Path | None = None,
    tokens: bool = False,
    *,
    run_code: bool = False,
) -> TaskResult:
    """
    Scores a task from [`prepare_task`] with an already loaded model, as training loops do between steps. The result is the one [`score_task`] gives.

    Args:
        model (`ScoringModel`):
            The model to score. Its tokenizer must be the object the task was prepared with, and its `add_bos` the same.
        prepared (`PreparedMultipleChoice` or `PreparedPerplexity`):
            The prepared task. It can be scored any number of times.
        out (`Path`, *optional*):
            Write per-doc scores to `out/predictions/<task>.jsonl`. A training loop gives each step its own `out`.
        tokens (`bool`, *optional*, defaults to `False`):
            With `out`, also write a multiple-choice task's per-token values, as [`EvalConfig`]'s `tokens`. Off by default, so a training loop pays for them only when it asks.
        run_code (`bool`, *optional*, defaults to `False`):
            Allow a task that runs the model's continuations as programs, as [`EvalConfig`]'s `run_code`.

    Raises:
        `ValueError`: if the task runs code without `run_code`, `model`'s tokenizer isn't the one the task was prepared with, or a multiple-choice task was prepared with another `add_bos`.
        `FileExistsError`: if the predictions file or the per-token values already exist, before anything is scored.
    """
    task = prepared.task
    # Every route to a grader that runs programs passes here, so none runs them unasked.
    if isinstance(task, GenerativeTask) and task.runs_code and not run_code:
        raise ValueError(f"{task.name} runs the model's programs; pass run_code to allow it")
    # The token ids are this tokenizer's: another one would score other tokens without an error.
    # Identity, not equality: comparing two vocabularies at every step would cost more than the
    # tokenizing this skips.
    if model.tokenizer is not prepared.tokenizer:
        raise ValueError(
            f"{task.name} was prepared with another tokenizer than {model.name}'s; "
            "prepare it again with this model"
        )
    # A perplexity task is not checked: `add_bos` never changes its windows (024.D2).
    if not isinstance(prepared, PreparedPerplexity) and model.add_bos != prepared.add_bos:
        raise ValueError(
            f"{task.name} was prepared with add_bos={prepared.add_bos}, but {model.name} has "
            f"add_bos={model.add_bos}; prepare it again with this model"
        )
    predictions = out / "predictions" / f"{task.name}.jsonl" if out is not None else None
    if predictions is not None and predictions.exists():
        raise FileExistsError(f"{predictions} exists: {_ONE_RUN}")
    # Per-token values are written only beside a multiple-choice task's predictions. One left by
    # another run is refused whether or not this one writes its own, so no reader pairs them with
    # these predictions.
    if out is not None and (out / tokens_name(task.name)).exists():
        raise FileExistsError(f"{out / tokens_name(task.name)} exists: {_ONE_RUN}")
    if isinstance(prepared, PreparedPerplexity):
        return _score_perplexity(model, prepared, predictions)
    if isinstance(prepared, PreparedGenerative):
        return _score_generative(model, prepared, predictions)
    token_values = out / tokens_name(task.name) if out is not None and tokens else None

    requests = prepared.requests
    start = time.perf_counter()
    request_scores = model.loglikelihood(
        requests.requests, prepared.encoded, tokens=token_values is not None
    )
    scores = requests.choice_scores(request_scores)
    reported = task.reported_metrics
    # Ranked once: the metrics read it, and so does the pick written beside the predictions.
    ranked = ranking_scores(scores)
    if isinstance(task, BehaviourTask):
        per_doc = task.per_doc(requests.docs, scores)
        values = torch.stack(list(per_doc.values()))
        # Each mean, then its standard error over docs (NaN for one doc, as a generative task's).
        stderr = values.std(dim=1) / math.sqrt(values.shape[1])
        names = [key for name in per_doc for key in (name, f"{name}_stderr")]
        values = torch.stack([values.mean(dim=1), stderr], dim=1).flatten()
    else:
        per_doc = {
            name: values
            for name, values in multiple_choice(scores, ranked).items()
            if name in reported
        }
        names, values = list(per_doc), torch.stack(list(per_doc.values())).mean(dim=1)
    # One host copy for every metric. It also waits for the GPU, so `seconds` times the scoring.
    metrics = {
        name: value for name, value in zip(names, values.tolist(), strict=True) if name in reported
    }
    seconds = time.perf_counter() - start
    truncation = requests.truncation(request_scores)

    if predictions is not None:
        # Each doc's outcome under the primary metric, when it is an accuracy, from the values
        # just averaged, so models can be compared doc by doc.
        primary = per_doc[task.primary_metric]
        correct = primary if scale(task.primary_metric) == "accuracy" else None
        # The choice that metric picks, when it ranks choices (`acc_greedy` and `bpb` don't).
        primary_rank = ranked.get(task.primary_metric)
        pick = best_choice(primary_rank, scores.valid) if primary_rank is not None else None
        write_predictions(predictions, requests, scores, correct, pick, task.dataset.private)
    if token_values is not None:
        write_tokens(token_values, requests, request_scores, task.dataset.private)

    return TaskResult(
        task=task.name,
        task_hash=requests.hash,
        dataset=task.dataset,
        primary_metric=task.primary_metric,
        metrics=metrics,
        num_docs=len(requests.docs),
        limit=prepared.limit,
        seconds=seconds,
        stages={**prepared.stages, "score": seconds},
        truncation=truncation,
    )


def _score_perplexity(
    model: ScoringModel, prepared: PreparedPerplexity, predictions: Path | None
) -> TaskResult:
    """[`score_prepared`] for a perplexity task, writing its rows to `predictions` if given."""
    task, docs = prepared.task, prepared.docs
    texts = [doc.text for doc in docs]
    # Each whole text's UTF-8 bytes, as OLMES's `num_bytes` (`loglikelihood_rolling_verbose` in
    # `oe_eval/models/eleuther_huggingface.py`).
    num_bytes = [len(text.encode()) for text in texts]

    start = time.perf_counter()
    scores = model.rolling_loglikelihood(texts, task.window, prepared.token_ids)
    # Summed over all of the task's docs before dividing, as Paloma defines bits per byte
    # (App. B) and OLMES computes it per domain (`PerplexityMetric`), so a doc counts by its
    # bytes, and the loss is averaged over tokens as a trainer averages it over a batch. Every
    # token is predicted once, so a doc's token count is its number of predictions. One host
    # copy for both is the task's one wait for the GPU, so `seconds` times the scoring.
    logprob = scores.logprob.sum()
    total_bytes = torch.tensor(sum(num_bytes))
    loss = -logprob / scores.num_tokens.sum()
    bpb, loss_per_token = torch.stack([bits_per_byte(logprob, total_bytes), loss]).tolist()
    seconds = time.perf_counter() - start
    # `math.exp` raises past about 709.78 nats, which a diverged checkpoint can reach. Its
    # perplexity is infinite, so the run keeps its other results; OLMES writes `1e30`.
    try:
        perplexity = math.exp(loss_per_token)
    except OverflowError:
        perplexity = math.inf

    if predictions is not None:
        write_perplexity_predictions(
            predictions,
            docs,
            scores,
            num_bytes,
            task.window,
            task.dataset.subset,
            task.domain,
            task.dataset.private,
        )

    return TaskResult(
        task=task.name,
        task_hash=prepared.task_hash,
        dataset=task.dataset,
        primary_metric=task.primary_metric,
        metrics={
            "bits_per_byte": bpb,
            "loss_per_token": loss_per_token,
            "perplexity": perplexity,
        },
        num_docs=len(docs),
        limit=prepared.limit,
        seconds=seconds,
        stages={**prepared.stages, "score": seconds},
        # Every token is predicted once, in windows that fit the model, so nothing is cut.
        truncation=Truncation(requests=0, docs=0, max_tokens_cut=0),
    )


def _score_generative(
    model: ScoringModel, prepared: PreparedGenerative, predictions: Path | None
) -> TaskResult:
    """[`score_prepared`] for a generative task, writing its rows to `predictions` if given."""
    task, requests = prepared.task, prepared.requests
    # Each doc's samples in turn. A sample's draws are keyed by the task's name and sampling, the
    # doc's id and prompt, and the sample's index: not the task hash, which covers every doc
    # scored, so a run with `limit` draws what the full run draws for the same docs.
    contexts, seeds = [], []
    # A 4-bit run's task is named `<name>@<format>`: it draws what the BF16 run draws.
    setting = [task.name.partition("@")[0], dataclasses.asdict(task.sampling)]
    for doc, prompt, context in zip(
        requests.docs, prepared.prompts, prepared.contexts, strict=True
    ):
        for sample in range(task.samples):
            key = json.dumps([*setting, doc.id, prompt, sample]).encode()
            contexts.append(context)
            seeds.append(int.from_bytes(hashlib.sha256(key).digest()[:8]) >> 1)

    start = time.perf_counter()
    generations = model.generate(contexts, task.sampling, seeds)
    seconds = time.perf_counter() - start

    samples, per_doc = [], []
    for position, doc in enumerate(requests.docs):
        references = tuple(choice.continuation for choice in doc.choices)
        doc_samples = []
        for generation in generations[position * task.samples : (position + 1) * task.samples]:
            doc_samples.append(Sample(generation, task.grade(generation.text, references)))
        samples.append(doc_samples)
        scores = [sample.grade.score for sample in doc_samples]
        if task.primary_metric == "pass_at_1":
            per_doc.append(pass_at_k(task.samples, scores.count(1), 1))
        else:
            per_doc.append(statistics.fmean(scores))
    # The standard error of the mean over docs: more samples per doc shrink its sampling part,
    # not the docs' real differences. Undefined for one doc.
    stderr = math.nan
    if len(per_doc) > 1:
        stderr = statistics.stdev(per_doc) / math.sqrt(len(per_doc))

    if predictions is not None:
        write_generation_predictions(
            predictions, task, requests, prepared.prompts, samples, per_doc
        )

    metric = task.primary_metric
    metrics = {metric: statistics.fmean(per_doc), f"{metric}_stderr": stderr}
    # A doc's samples share its context, so the first one's cut is the doc's.
    cut = [generation.tokens_cut for generation in generations[:: task.samples]]
    return TaskResult(
        task=task.name,
        task_hash=requests.hash,
        dataset=task.dataset,
        primary_metric=task.primary_metric,
        metrics={name: value for name, value in metrics.items() if name in task.reported_metrics},
        num_docs=len(requests.docs),
        limit=prepared.limit,
        seconds=seconds,
        stages={**prepared.stages, "score": seconds},
        truncation=Truncation(
            requests=task.samples * sum(tokens > 0 for tokens in cut),
            docs=sum(tokens > 0 for tokens in cut),
            max_tokens_cut=max(cut, default=0),
        ),
    )
