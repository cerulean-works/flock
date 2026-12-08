# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "nest @ git+https://github.com/cerulean-works/nest@701ceae3dcd996aae3038901d80a885db2c704e8",
# ]
# ///
"""Runs one call on Nest from GitHub Actions: `hello` proves the job's sign-in on one GPU, `eval` scores one model on one suite.

Run it with `uv run --script`, so only Nest is installed on the runner. The job signs in with the OIDC token GitHub issues for the run (`.github/workflows/nest.yml` sets the `NEST_*` variables); nothing is stored. The eval reads its tasks from the Flock hub's eval copies and its weights from Hugging Face, so the worker needs no shared filesystem.
"""

import argparse
import contextlib
import os
import time
from pathlib import Path

# Installed by `uv run --script` from the header above, never in flock's own environment.
import nest  # ty: ignore[unresolved-import]
import nest.errors  # ty: ignore[unresolved-import]

ORG = "cerulean-labs"
# The uv project whose lockfile builds the worker's environment: this checkout.
FLOCK = Path(__file__).resolve().parents[2]


@nest.remote(gpu=1, cpu=1, time="0:05:00", source=False)
def hello() -> str:
    """The worker's GPU, as `name, memory`."""
    import subprocess

    query = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"]
    return subprocess.run(query, capture_output=True, text=True, check=True).stdout.strip()


@nest.remote(gpu=1, cpu=8, time="1:30:00", project=FLOCK)
def evaluate(model: str, suite: str, commit: str, token: str, destination: str) -> None:
    """
    Scores `model` on `suite` with the bank's settings and writes its `results.json`, with a README, to `destination` in the hub's datasets.

    Args:
        model (`str`): A Hugging Face repo with its revision, `<repo>@<commit>`.
        suite (`str`): A suite's name.
        commit (`str`): The flock commit the source was sent from, recorded in the results.
        token (`str`): A Flock token that reads `cerulean-labs`'s eval copies and writes `destination`.
        destination (`str`): Where in `flock-datasets` the results are written, as `<folder>/<name>`: `<name>.json` beside the folder's `README.md`. The folder must already be private.

    Raises:
        `subprocess.CalledProcessError`: if the run fails.
        `Exception`: whatever the fifth attempt to stage a pin raised.
    """
    import signal
    import subprocess
    import sys
    import tempfile

    os.environ["FLOCK_TOKEN"] = token
    os.environ["FLOCK_COMMIT"] = commit

    from flock.eval import hub
    from flock.eval.tasks import SUITES
    from flock.eval.tasks.suite import pins
    from flock.hub import s3
    from flock.hub.datasets._convert import Target

    # A Slurm cancel or time limit sends SIGTERM, which skips the cleanup below unless it
    # becomes an exit.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # The folder holds private eval copies, the weights and the sign-in `hub.pull` keeps,
    # and is removed when the call ends.
    with tempfile.TemporaryDirectory(prefix="nest-ci-") as scratch:
        # Every later temporary file of this process lands inside it too.
        tempfile.tempdir = scratch
        # Written first, so a token that cannot write the folder fails before the run.
        readme = Path(scratch, "README.md")
        readme.write_text(
            "# Evals from CI on Nest\n\nEach `<run id>.json` is the `results.json` of one"
            " `flock eval run` (BF16, batch tokens 16384) started by the `nest` workflow of"
            " cerulean-works/flock and run on Nest; the id is the workflow run's. The file"
            " records its model, suite and flock commit. Tasks came from this org's eval"
            " copies, weights from Hugging Face. Compare a file with a banked one using"
            " `flock eval compare`.\n"
        )
        target = Target.s3(s3.credentials(ORG))
        target.put(readme, f"{destination.rpartition('/')[0]}/README.md")

        staged = Path(scratch, "evalhub")
        for repo, revision in sorted(pins(SUITES[suite].tasks)):
            for attempt in range(5):
                try:
                    hub.pull(staged, ORG, repo, revision)
                    break
                # Any failure is retried: a storage read can fail under many names.
                except Exception:
                    if attempt == 4:
                        raise
                    time.sleep(10 * 2**attempt)

        # With the staged copies required and Hugging Face datasets offline, a task that
        # would read anything but the hub's copy fails.
        env = {
            **os.environ,
            "FLOCK_EVAL_HUB": str(staged),
            "HF_HOME": str(Path(scratch, "hf")),
            "HF_DATASETS_OFFLINE": "1",
            "TMPDIR": scratch,
        }
        out = Path(scratch, "out")
        command = [
            # The environment holds flock's dependencies, not its `flock` command, so the
            # command starts from the sent source in the working directory, under its name.
            sys.executable, "-c",
            "import sys; sys.argv[0] = 'flock'; from flock.cli.main import main; main()",
            "eval", "run", "--model", model, "--suite", suite,
            "--dtype", "bfloat16", "--batch-tokens", "16384", "--out", str(out),
        ]  # fmt: skip
        subprocess.run(command, env=env, check=True)

        target.put(out / "results.json", f"{destination}.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("hello")
    run = steps.add_parser("eval")
    run.add_argument("--model", required=True)
    run.add_argument("--suite", required=True)
    run.add_argument("--destination", required=True)
    args = parser.parse_args()

    # Detached, so no connection is held while the job runs: `result` polls in short requests.
    if args.step == "hello":
        job = hello.submit()
    else:
        token = os.environ.get("FLOCK_TOKEN")
        if not token:
            raise SystemExit("FLOCK_TOKEN is empty: set the repository secret FLOCK_EVAL_TOKEN")
        job = evaluate.submit(
            args.model, args.suite, os.environ["GITHUB_SHA"], token, args.destination
        )
    print(f"execution {job.id}", flush=True)
    # This log is public. A refused sign-in or submission above prints Nest's reason, which
    # names no machine. From here a failure prints only its kind: Nest's message and the
    # worker's traceback name hosts and jobs, and a member of the Project reads them from Nest.
    polls = 0
    while True:
        try:
            result = job.result(timeout=900 if args.step == "hello" else 2 * 3600)
            break
        except BaseException as error:  # noqa: BLE001
            polls += 1
            # A lost connection or a refused poll says nothing about the job: ask again.
            lost = isinstance(error, (nest.errors.InfrastructureError, ConnectionError))
            if lost and polls < 6:
                time.sleep(30)
                continue
            # A job nobody waits for would hold its GPU and could still write its results.
            with contextlib.suppress(Exception):
                job.cancel()
            raise SystemExit(f"execution {job.id}: {type(error).__name__}") from None

    if args.step == "hello":
        print(f"gpu: {result}")
        print(f"ran as service principal {os.environ['NEST_SERVICE_PRINCIPAL_ID']}")
    else:
        print(f"wrote {ORG}:{args.destination}.json")


if __name__ == "__main__":
    main()
