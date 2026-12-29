import fcntl
import json
import logging
import math
import shlex
import statistics
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from flock.training.experiments.compare.config import CompareConfig
from flock.training.experiments.compare.plan import Plan

logger = logging.getLogger(__name__)


def exported(config: CompareConfig, run: str, updates: int) -> bool:
    return (
        Path(config.workdir) / "runs" / run / f"export-{updates:06d}" / "experiment.json"
    ).exists()


def launch(index: int, gpus: int, nodes: int, module: list[str]) -> str:
    """The job script's line that starts one run's ranks of `python -m <module>`: the `index`-th run's slice of the node's GPUs, or one `torchrun` per node across `nodes` whole nodes, meeting at the node that runs the job script (`$head`)."""
    if nodes == 1:
        devices = ",".join(f"${{gpus[{index * gpus + g}]}}" for g in range(gpus))
        torchrun = ["torchrun", f"--nproc-per-node={gpus}", "--standalone", "-m", *module]
        return f"CUDA_VISIBLE_DEVICES={devices} {shlex.join(torchrun)}"
    per_node = gpus // nodes
    # As trainer.md's multi-node launcher: a step takes one CPU unless told to take the job's on
    # its node, and ends everywhere when one node fails. Of the job's limits it takes the core dump
    # limit (a job holding tokens sets 0) and the open-file one, not the process or locked-memory
    # ones (NCCL wants the node's own), and the whole environment even under `sbatch --export=NONE`; it waits for rank
    # 0's export however early the other nodes finish.
    srun = f"srun --nodes={nodes} --ntasks={nodes} --ntasks-per-node=1 --gpus-per-node={per_node}"
    srun += ' --cpus-per-task="$SLURM_CPUS_ON_NODE" --propagate=CORE,NOFILE'
    srun += " --export=ALL --cpu-bind=none --kill-on-bad-exit=1 --wait=0"
    # Each node's rank is its task's; rank 0 listens on the script's node, at a port by job id.
    torchrun = f"exec torchrun --nnodes={nodes} --nproc-per-node={per_node}"
    torchrun += ' --node-rank="$SLURM_PROCID" --master-addr="$0" --master-port="$1" -m "${@:2}"'
    where = '"$head" "$((29500 + SLURM_JOB_ID % 1000))"'
    return f"{srun} bash -c {shlex.quote(torchrun)} {where} {shlex.join(module)}"


def submit(
    config: CompareConfig,
    retry: tuple[str, ...] = (),
    dry_run: bool = False,
    arms: tuple[str, ...] = (),
    shapes: Mapping[str, int] | None = None,
) -> None:
    """Submit every planned run that has no export and was never submitted, plus `retry`, packed onto nodes; with `arms`, only those arms' runs; with `shapes`, a size's runs on that many GPUs each instead of its `gpus`.

    A job holds as many runs of one size as fit on one node (`node_gpus`), or one run past a node on whole nodes, one `torchrun` a node through `srun`. A run on fewer GPUs than its size plans trains the same updates on the same rows, the rest of its ranks as micro-batches (`train`), and gets its planned hours spread over the GPUs it has. Its planned cost is its runs times the size's `h200_hours_per_run`; the stage refuses a job that would take the ledger (`ledger.jsonl`, one line per submitted job) past `budget_h200h`. Each job runs `train` once per run, side by side, on a copy of the config named by its digest (`jobs/config-<digest>.json`), then exits with the first failure. The job script holds only those runs: the cluster's settings (thread caps, network, compile caches, a check that the GPUs are free) belong to the `submit` command, which wraps the script.

    Raises:
        `ValueError`: If a run to retry is not planned or would move with its saves to another number of GPUs than its last job's, a shape names no size or does not divide its size's `gpus`, an arm is not built, another submit holds the workdir, or the budget would be passed.
        `subprocess.CalledProcessError`: If the `submit` command fails; what it printed is logged, and the jobs before it stay in the ledger.
    """
    plan = Plan.load(config)
    workdir = Path(config.workdir)
    shapes = dict(shapes or {})
    for size_name, gpus in shapes.items():
        if (
            size_name not in config.sizes
            or gpus < 1
            or config.sizes[size_name].gpus % gpus
            or (gpus > config.node_gpus and gpus % config.node_gpus)
        ):
            raise ValueError(f"no run of {size_name} trains on {gpus} GPUs")
    # One submitter at a time: two reading the same ledger would both pass the budget.
    with open(workdir / "submit.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"another submit holds {workdir}; wait for it") from None
        ledger_path = workdir / "ledger.jsonl"
        ledger = (
            [json.loads(line) for line in ledger_path.read_text().splitlines()]
            if ledger_path.exists()
            else []
        )
        submitted = {run for job in ledger for run in job["runs"]}
        spent = sum(job["h200h"] for job in ledger)

        pending: dict[str, list[tuple[str, str, int]]] = {size: [] for size in config.sizes}
        planned: dict[str, str] = {}
        for arm in plan.arms:
            if not (workdir / "arms" / arm.size / arm.arm / "manifest.json").exists():
                raise ValueError(f"{arm.arm} at {arm.size} is not built; run the build stage")
            size = config.sizes[arm.size]
            for seed in size.seeds:
                run = config.run_name(arm.arm, arm.size, seed)
                planned[run] = arm.size
                if arms and arm.arm not in arms:
                    continue
                if run in retry or (
                    run not in submitted and not exported(config, run, size.updates)
                ):
                    pending[arm.size].append((arm.arm, arm.size, seed))
        if unknown := set(retry) - planned.keys():
            raise ValueError(f"not planned: {sorted(unknown)}")
        # A retried run with saves resumes from them, made at its last job's width.
        width = {run: job.get("gpus_per_run") for job in ledger for run in job["runs"]}
        for run in retry:
            if not any((workdir / "runs" / run / "checkpoints").glob("checkpoint-*")):
                continue
            size_name = planned[run]
            had = width.get(run) or config.sizes[size_name].gpus
            if had != shapes.get(size_name, config.sizes[size_name].gpus):
                raise ValueError(f"{run} trained on {had} GPUs a run; retry it on as many")
        if unknown := set(arms) - {arm.arm for arm in plan.arms}:
            raise ValueError(f"not planned: {sorted(unknown)}")

        # Jobs read a copy of the config named by its digest: a queued job cannot pick up a file
        # edited or reused for another comparison after submission.
        snapshot = workdir / "jobs" / f"config-{config.digest[:16]}.json"
        snapshot.parent.mkdir(exist_ok=True)
        snapshot.write_text(config.model_dump_json(indent=1) + "\n")
        for size_name, runs in pending.items():
            size = config.sizes[size_name]
            run_gpus = shapes.get(size_name, size.gpus)
            # A run past one node spans whole nodes, alone in its job.
            nodes = max(1, run_gpus // config.node_gpus)
            per_job = max(1, config.node_gpus // run_gpus)
            for first in range(0, len(runs), per_job):
                group = runs[first : first + per_job]
                names = [config.run_name(*run) for run in group]
                cost = len(group) * size.h200_hours_per_run
                if spent + cost > config.budget_h200h:
                    raise ValueError(
                        f"{names} would take the ledger to {spent + cost:.1f} H200-h, "
                        f"past the budget of {config.budget_h200h}"
                    )
                lines = ["set -u"]
                if nodes == 1:
                    # Runs split the GPUs the scheduler gave the job, in its order.
                    lines.append('IFS=, read -ra gpus <<< "$CUDA_VISIBLE_DEVICES"')
                else:
                    # The batch host, where srun places task 0: the node list sorts by name.
                    lines.append('head="$SLURMD_NODENAME"')
                lines.append("pids=()")
                for index, (arm, size_label, seed) in enumerate(group):
                    train = ["flock.training.experiments.compare", "train", str(snapshot)]
                    train += [arm, size_label, str(seed)]
                    lines.append(launch(index, run_gpus, nodes, train) + " &")
                    lines.append("pids+=($!)")
                lines += [
                    "code=0",
                    'for pid in "${pids[@]}"; do wait "$pid" || code=1; done',
                    "exit $code",
                ]
                job = f"{config.name}-{size_name}-{len(ledger):03d}"
                script = workdir / "jobs" / f"{job}.sh"
                script.write_text("\n".join(lines) + "\n")
                # Wall hours: the runs' planned GPU-hours per GPU, with half again for margin.
                hours = math.ceil(1.5 * size.h200_hours_per_run / run_gpus)
                command = config.submit.format(
                    name=job,
                    gpus=len(group) * run_gpus // nodes,
                    nodes=nodes,
                    hours=hours,
                    command=shlex.join(["bash", str(script)]),
                )
                print(command)
                if dry_run:
                    # The ledger is left alone; later jobs are numbered and costed as if submitted.
                    ledger.append({"job": job, "runs": names, "h200h": cost})
                    spent += cost
                    continue
                answer = subprocess.run(
                    command, shell=True, capture_output=True, text=True, check=False
                )
                if answer.returncode:
                    # The error raised names only the command and its exit code.
                    logger.error(f"{job} was not submitted:\n{answer.stderr}{answer.stdout}")
                    answer.check_returncode()
                entry = {
                    "job": job,
                    "runs": names,
                    "h200h": cost,
                    "gpus_per_run": run_gpus,
                    "command": command,
                    "answer": answer.stdout.strip(),
                    "submitted": datetime.now(UTC).isoformat(),
                }
                with open(ledger_path, "a") as handle:
                    handle.write(json.dumps(entry) + "\n")
                ledger.append(entry)
                spent += cost
        logger.info(f"Ledger: {spent:.1f} of {config.budget_h200h} H200-h planned")


def watch(config: CompareConfig) -> list[dict[str, str | int | float]]:
    """Read every planned run's `loss.jsonl` and list rising or nonfinite losses (reported, never stopped).

    The rule of the data-comparison standard: the mean loss over the 100 updates ending at a logged update is above the mean over the 100 updates ending 1,000 updates earlier by more than max(0.3 nats, 5 SD), the SD (ddof 1) being that of the run's non-overlapping 100-update means over the 5,000 updates ending at the earlier window (at least ten of them; with fewer the limit is 0.3). A window needs every logged update in it. A resumed run's lines from its save on replace everything the abandoned attempt logged after it.
    """
    plan = Plan.load(config)
    trips: list[dict[str, str | int | float]] = []
    runs = []
    for arm in plan.arms:
        runs += [config.run_name(arm.arm, arm.size, seed) for seed in config.sizes[arm.size].seeds]
    for run in runs:
        log = Path(config.workdir) / "runs" / run / "loss.jsonl"
        if not log.exists():
            continue
        losses: dict[int, float] = {}
        for line in log.read_text().splitlines():
            entry = json.loads(line)
            step = int(entry["global_step"])
            # A resumed run logs again from its save: what the abandoned attempt logged after goes.
            while losses and next(reversed(losses)) >= step:
                losses.popitem()
            losses[step] = float(entry["train/loss_mean"])
        if not losses:
            continue
        steps = sorted(losses)
        every = steps[1] - steps[0] if len(steps) > 1 else 1

        # The mean over the 100 updates ending at each logged update whose window is whole.
        means = {}
        for end in steps:
            ends = range(end - 100 + every, end + 1, every)
            window = [losses[step] for step in ends if step in losses]
            if len(window) == len(ends):
                means[end] = statistics.fmean(window)

        for step in steps:
            if not math.isfinite(losses[step]):
                trips.append({"run": run, "update": step, "kind": "nonfinite"})
                break
            if step not in means or step - 1000 not in means:
                continue
            now, before = means[step], means[step - 1000]
            history = [means[end] for end in range(step - 1000, step - 6000, -100) if end in means]
            limit = max(0.3, 5 * statistics.stdev(history)) if len(history) >= 10 else 0.3
            if now - before > limit:
                trips.append(
                    {
                        "run": run,
                        "update": step,
                        "kind": "rising",
                        "rise": now - before,
                        "limit": limit,
                    }
                )
        print(json.dumps({"run": run, "last_update": steps[-1], "loss": losses[steps[-1]]}))
    for trip in trips:
        print(json.dumps(trip), file=sys.stderr)
    return trips


def score(config: CompareConfig, dry_run: bool = False) -> None:
    """Run the score command once per size on every run whose export exists and has no results yet (one call scores runs of one final update)."""
    workdir = Path(config.workdir)
    plan = Plan.load(config)
    for size_name, size in config.sizes.items():
        runs = []
        for arm in plan.arms:
            if arm.size != size_name:
                continue
            for seed in size.seeds:
                run = config.run_name(arm.arm, size_name, seed)
                done = (workdir / "runs" / "eval" / run / "results.json").exists()
                if exported(config, run, size.updates) and not done:
                    runs.append(run)
        if not runs:
            continue
        command = config.score.format(workdir=shlex.quote(str(workdir)), runs=shlex.join(runs))
        print(command)
        if not dry_run:
            subprocess.run(command, shell=True, check=True)
