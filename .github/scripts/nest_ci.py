# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "nest @ git+https://github.com/cerulean-works/nest@701ceae3dcd996aae3038901d80a885db2c704e8",
# ]
# ///
"""Runs calls on Nest from GitHub Actions: `hello` proves the job's sign-in on one GPU; `submit`, `wait` and `cancel` run one eval of a model on a suite across the GPUs of one node.

Run it with `uv run --script`, so only Nest is installed on the runner. The job signs in with the OIDC token GitHub issues for the run (`.github/workflows/nest.yml` sets the `NEST_*` variables). The eval reads its tasks from the Flock hub's eval copies and its weights from Hugging Face, so the worker needs no shared filesystem. Its shards are balanced by `seconds/<suite>.json`, each task's scoring seconds from a run on one H200 at the bank's settings; a suite without one is split by task count.
"""

import argparse
import json
import os
import time
from pathlib import Path

# Installed by `uv run --script` from the header above, never in flock's own environment.
import nest  # ty: ignore[unresolved-import]
import nest.errors  # ty: ignore[unresolved-import]
from nest.execution import Execution  # ty: ignore[unresolved-import]

ORG = "cerulean-labs"
# The uv project whose lockfile builds the worker's environment: this checkout.
FLOCK = Path(__file__).resolve().parents[2]
# One shard per GPU of the node.
SHARDS = 8


class ShardFailed(Exception):
    """A shard's `flock eval run` exited with an error. Its message names only the shard and its exit code, so the public log prints it."""


@nest.remote(gpu=1, cpu=1, time="0:05:00", source=False)
def hello() -> str:
    """The worker's GPU, as `name, memory`."""
    import subprocess

    query = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"]
    return subprocess.run(query, capture_output=True, text=True, check=True).stdout.strip()


@nest.remote(gpu=SHARDS, cpu=12 * SHARDS, time="1:30:00", project=FLOCK)
def evaluate(
    model: str,
    suite: str,
    seconds: dict[str, float],
    commit: str,
    token: str,
    tracker_key: str,
    tracker_run: str,
    destination: str,
) -> dict[str, float]:
    """
    Scores `model` on `suite` with the bank's settings as one shard per GPU, merges the shards and writes the run's `results.json`, with a README, to `destination` in the hub's datasets. Each shard's progress, then the scores, go to one run on the tracker. Returns the seconds each stage of the worker took.

    Args:
        model (`str`): A Hugging Face repo with its revision, `<repo>@<commit>`.
        suite (`str`): A suite's name.
        seconds (`dict[str, float]`): Each task's scoring seconds, which balance the shards; empty to split them by task count.
        commit (`str`): The flock commit the source was sent from, recorded in the results.
        token (`str`): A Flock token that reads `cerulean-labs`'s eval copies and writes `destination`.
        tracker_key (`str`): A Flock tracker key that logs to `cerulean-labs/eval-ci`, a private project.
        tracker_run (`str`): The tracker run's id, chosen before the call so the workflow can say where to watch it.
        destination (`str`): Where in `flock-datasets` the results are written, as `<folder>/<name>`: `<name>.json` beside the folder's `README.md`. The folder must already be private.

    Raises:
        `ShardFailed`: if a shard's run fails; the other shards are stopped.
        `subprocess.CalledProcessError`: if the merge fails.
        `Exception`: whatever the fifth attempt to stage a pin raised.
    """
    import shutil
    import signal
    import subprocess
    import sys
    import tempfile

    os.environ["FLOCK_TOKEN"] = token
    os.environ["FLOCK_COMMIT"] = commit
    os.environ["WANDB_API_KEY"] = tracker_key

    stages, clock = {}, time.monotonic()
    # A Slurm cancel or time limit sends SIGTERM, which skips the cleanup below unless it
    # becomes an exit.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # The folder holds private eval copies, the weights and the sign-in `hub.pull` keeps,
    # and is removed when the call ends.
    with tempfile.TemporaryDirectory(prefix="nest-ci-") as scratch:
        # Every later temporary file of this process lands inside it too.
        tempfile.tempdir = scratch
        # Hugging Face reads its cache folders once, when it is first imported, and flock
        # imports it: set here, they hold this call's files only, never the shared account's
        # cache (whose leftovers failed a download there).
        os.environ["HF_HOME"] = str(Path(scratch, "hf"))
        # These would win over `HF_HOME` for the hub's files, here and in the offline shards.
        for name in ("HF_HUB_CACHE", "HF_XET_CACHE", "HUGGINGFACE_HUB_CACHE"):
            os.environ.pop(name, None)

        import huggingface_hub
        import wandb

        from flock.eval import hub
        from flock.eval.run import shard_tasks
        from flock.eval.tasks import SUITES
        from flock.eval.tasks.suite import by_name, pins
        from flock.eval.tracking import tracker_summary
        from flock.hub import s3
        from flock.hub.datasets._convert import Target

        tasks = list(by_name(SUITES[suite].tasks).values())
        planned = [len(shard) for shard in shard_tasks(tasks, SHARDS, seconds)]
        # Opened before anything is staged, so a refused key fails first. It ends failed if
        # the call raises.
        with wandb.init(
            entity=ORG,
            project="eval-ci",
            id=tracker_run,
            name=tracker_run,
            job_type="eval-ci",
            config={"model": model, "suite": suite, "flock_commit": commit, "shards": planned},
            settings=wandb.Settings(base_url="https://flock-api.cerulean.works"),
            resume="never",
        ) as run:
            # Written first, so a token that cannot write the folder fails before the run.
            readme = Path(scratch, "README.md")
            readme.write_text(
                "# Evals from CI on Nest\n\nEach `<run id>.json` is the `results.json` of one"
                " `flock eval run` (BF16, batch tokens 16384) started by the `nest` workflow of"
                " cerulean-works/flock and run on Nest, its tasks scored as shards on the GPUs of"
                " one node and joined with `flock eval merge`; the id is the workflow run's. The"
                " file records its model, suite and flock commit. Tasks came from this org's eval"
                " copies, weights from Hugging Face. Compare a file with a banked one using"
                " `flock eval compare`.\n"
            )
            target = Target.s3(s3.credentials(ORG))
            target.put(readme, f"{destination.rpartition('/')[0]}/README.md")

            # Staged and downloaded once, for every shard.
            staged = Path(scratch, "evalhub")
            for repo, revision in sorted(pins(tasks)):
                for attempt in range(5):
                    try:
                        hub.pull(staged, ORG, repo, revision)
                        break
                    # Any failure is retried: a storage read can fail under many names.
                    except Exception:
                        if attempt == 4:
                            raise
                        time.sleep(10 * 2**attempt)
            stages["staging"], clock = time.monotonic() - clock, time.monotonic()
            repo, _, revision = model.partition("@")
            # Into `HF_HOME`, where the shards find them.
            huggingface_hub.snapshot_download(repo, revision=revision)
            stages["weights"], clock = time.monotonic() - clock, time.monotonic()

            # With the staged copies required and every Hugging Face read offline, a task that
            # would read anything but the hub's copy, or a shard that would fetch weights, fails.
            # The tracker key stays with this process, which alone logs.
            env = {
                **{name: value for name, value in os.environ.items() if name != "WANDB_API_KEY"},
                "FLOCK_EVAL_HUB": str(staged),
                "HF_DATASETS_OFFLINE": "1",
                "HF_HUB_OFFLINE": "1",
                "TMPDIR": scratch,
                # The call's CPUs, shared out by shard. Every pool is capped: left to size
                # itself by the node's CPUs, eight shards' pools passed the account's thread
                # limit and a tokenizer could not start its own.
                "OMP_NUM_THREADS": "12",
                "MKL_NUM_THREADS": "12",
                "OPENBLAS_NUM_THREADS": "1",
                "RAYON_NUM_THREADS": "8",
                "LANCE_CPU_THREADS": "2",
                "LANCE_IO_THREADS": "4",
                "TOKIO_WORKER_THREADS": "2",
            }
            # The environment holds flock's dependencies, not its `flock` command, so the command
            # starts from the sent source in the working directory, under its name.
            start = "import sys; sys.argv[0] = 'flock'; from flock.cli.main import main; main()"
            flock = [sys.executable, "-c", start]
            balance = Path(scratch, "seconds.json")
            balance.write_text(json.dumps(seconds))
            folders = [Path(scratch, "out", f"shard-{index}") for index in range(1, SHARDS + 1)]
            shards = []
            try:
                for index, folder in enumerate(folders, start=1):
                    command = [
                        *flock, "eval", "run", "--model", model, "--suite", suite,
                        "--dtype", "bfloat16", "--batch-tokens", "16384",
                        "--shard", f"{index}/{SHARDS}", "--balance", str(balance),
                        "--out", str(folder),
                    ]  # fmt: skip
                    device = {"CUDA_VISIBLE_DEVICES": str(index - 1)}
                    # The shard writes to its own copy of the file, so this one closes at once.
                    with Path(scratch, f"shard-{index}.log").open("w") as log:
                        shard = subprocess.Popen(
                            command, env=env | device, stdout=log, stderr=subprocess.STDOUT
                        )
                    shards.append(shard)

                # A task writes its predictions once it is scored, so their count is its shard's
                # progress.
                while True:
                    time.sleep(30)
                    done = [len(list(folder.glob("predictions/*.jsonl"))) for folder in folders]
                    progress = {f"shard_{i}/tasks_done": n for i, n in enumerate(done, start=1)}
                    run.log({"tasks_done": sum(done), "tasks": sum(planned), **progress})
                    codes = [shard.poll() for shard in shards]
                    failed = [(i, code) for i, code in enumerate(codes, start=1) if code]
                    if failed:
                        index, code = failed[0]
                        # Its log names hosts, so it goes to the private run, under `private/`
                        # (members only even if the project is made public), not to the message.
                        copy = Path(run.dir, "private", f"shard-{index}.log")
                        copy.parent.mkdir(exist_ok=True)
                        shutil.copy(Path(scratch, f"shard-{index}.log"), copy)
                        run.save(str(copy), base_path=run.dir, policy="now")
                        raise ShardFailed(f"shard {index} of {SHARDS} exited with {code}")
                    if all(code == 0 for code in codes):
                        break
            finally:
                for shard in shards:
                    if shard.poll() is None:
                        shard.kill()
            stages["scoring"], clock = time.monotonic() - clock, time.monotonic()

            merged = Path(scratch, "out", "merged")
            merge = [
                *flock,
                "eval",
                "merge",
                *map(str, folders),
                "--suite",
                suite,
                "--out",
                str(merged),
            ]
            subprocess.run(merge, env=env, check=True)
            stages["merge"] = time.monotonic() - clock

            target.put(merged / "results.json", f"{destination}.json")
            run.summary.update(tracker_summary(json.loads((merged / "results.json").read_text())))
            run.summary.update({f"stage_seconds/{name}": value for name, value in stages.items()})
            shutil.copy(merged / "results.json", Path(run.dir, "results.json"))
            run.save(str(Path(run.dir, "results.json")), base_path=run.dir, policy="now")
    return stages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("hello")
    submit = steps.add_parser("submit")
    submit.add_argument("--model", required=True)
    submit.add_argument("--suite", required=True)
    submit.add_argument("--destination", required=True)
    steps.add_parser("wait")
    steps.add_parser("cancel")
    args = parser.parse_args()

    if args.step == "hello":
        print(f"gpu: {hello.submit().result(timeout=900)}")
        print(f"ran as service principal {os.environ['NEST_SERVICE_PRINCIPAL_ID']}")
        return

    # One key per workflow run and attempt: the later steps find the call by it, and a rerun of
    # the workflow is a new call.
    key = f"flock-ci-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    if args.step == "submit":
        token, tracker_key = os.environ.get("FLOCK_TOKEN"), os.environ.get("TRACKER_KEY")
        if not token or not tracker_key:
            raise SystemExit("set the repository secrets FLOCK_EVAL_TOKEN and CI_WANDB_FLOCK")
        table = Path(__file__).parent / "seconds" / f"{args.suite}.json"
        seconds = json.loads(table.read_text()) if table.exists() else {}
        sha = os.environ["GITHUB_SHA"]
        job = evaluate.submit_with_key(
            key, args.model, args.suite, seconds, sha, token, tracker_key, key, args.destination
        )
        # This step ends here, so GitHub serves its log, and the id with it, while the call runs.
        where = f"execution {job.id}, tracker run {ORG}/eval-ci/{key}, results {args.destination}"
        print(where, flush=True)
        print(f"::notice title=Nest call::{where}")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(f"{where}\n")
        return

    # This log is public. From here a failure prints only its kind and the state: Nest's
    # message and the worker's traceback name hosts and jobs, and a member of the Project reads
    # them from Nest. A failed shard's message is the script's own. Every call to Nest below is
    # retried, as a lost connection or a refused poll says nothing about the call.
    if args.step == "cancel":
        # Run after every eval, so a cancelled, timed-out or failed workflow holds no GPU. Sent
        # whatever the state: a call that has finished keeps its own, and a cancel is safe to
        # repeat.
        for attempt in range(5):
            try:
                job = Execution.find(key)
                if job is not None:
                    job.cancel()
                print(f"execution {job.id if job else 'none'}: cancel sent", flush=True)
                return
            except Exception as error:  # noqa: BLE001
                print(f"cancel attempt {attempt + 1}: {type(error).__name__}", flush=True)
                if attempt < 4:
                    time.sleep(10 * 2**attempt)
        raise SystemExit(f"no cancel reached Nest for {key}")

    start, state, lost, job = time.monotonic(), None, 0, None
    while True:
        try:
            job = job or Execution.find(key)
            if job is None:
                raise SystemExit(f"no execution under {key}")
            status = job.status()
            lost = 0
        except SystemExit:
            raise
        except Exception as error:  # noqa: BLE001
            lost += 1
            if lost == 6:
                raise SystemExit(f"{key}: {type(error).__name__}") from None
            time.sleep(30)
            continue
        if status.state != state:
            state = status.state
            print(f"{time.monotonic() - start:6.0f} s  {state}", flush=True)
        # `UNKNOWN` is final for the caller too: an operator reconciles it.
        if status.terminal or state == "UNKNOWN":
            break
        time.sleep(30)
    for attempt in range(3):
        try:
            stages = job.result()
            break
        except nest.errors.RemoteExecutionError as error:
            shard = error.remote_message if error.remote_type.endswith(".ShardFailed") else ""
            raise SystemExit(f"execution {job.id}: {error.remote_type} {shard}") from None
        except Exception as error:  # noqa: BLE001
            # A call that did not succeed raises the same each time; only a lost read is new.
            if state == "SUCCEEDED" and attempt < 2:
                time.sleep(30)
                continue
            raise SystemExit(f"execution {job.id}: {type(error).__name__}") from None
    for name, value in stages.items():
        print(f"{name}: {value:.0f} s")


if __name__ == "__main__":
    main()
