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
import os
from pathlib import Path

# Installed by `uv run --script` from the header above, never in flock's own environment.
import nest  # ty: ignore[unresolved-import]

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
def evaluate(model: str, suite: str, commit: str, token: str, destination: str) -> str:
    """
    Scores `model` on `suite` with the bank's settings and returns the text of its `results.json`, also written with a README to `destination` in the hub's datasets.

    Args:
        model (`str`): A Hugging Face repo with its revision, `<repo>@<commit>`.
        suite (`str`): A suite's name.
        commit (`str`): The flock commit the source was sent from, recorded in the results.
        token (`str`): A Flock token that reads `cerulean-labs`'s eval copies and writes `destination`.
        destination (`str`): The folder in `flock-datasets` the results are written to. It must already be private.

    Raises:
        `subprocess.CalledProcessError`: if the run fails.
    """
    import subprocess
    import sys
    import tempfile
    import time

    os.environ["FLOCK_TOKEN"] = token
    os.environ["FLOCK_COMMIT"] = commit

    from flock.eval import hub
    from flock.eval.tasks import SUITES
    from flock.eval.tasks.suite import by_name, pins
    from flock.hub import s3
    from flock.hub.datasets._convert import Target

    # The folder holds private eval copies and the weights, and is removed when the call ends.
    with tempfile.TemporaryDirectory(prefix="nest-ci-") as scratch:
        staged = Path(scratch, "evalhub")
        for repo, revision in sorted(pins(by_name(SUITES[suite].tasks).values())):
            for attempt in range(5):
                try:
                    hub.pull(staged, ORG, repo, revision)
                    break
                except OSError, s3.S3Error:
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
        }
        out = Path(scratch, "out")
        command = [
            sys.executable, "-c", "from flock.cli.main import main; main()",
            "eval", "run", "--model", model, "--suite", suite,
            "--dtype", "bfloat16", "--batch-tokens", "16384", "--out", str(out),
        ]  # fmt: skip
        subprocess.run(command, env=env, check=True)

        readme = Path(scratch, "README.md")
        readme.write_text(
            f"# Eval from CI on Nest\n\n`results.json` is `flock eval run` of `{model}` on"
            f" `{suite}` (BF16, batch tokens 16384) at flock `{commit}`, run by the `nest`"
            " workflow of cerulean-works/flock on Nest. Tasks came from this org's eval"
            " copies, weights from Hugging Face. Compare it with a banked file using"
            " `flock eval compare`.\n"
        )
        target = Target.s3(s3.credentials(ORG))
        target.put(readme, f"{destination}/README.md")
        target.put(out / "results.json", f"{destination}/results.json")
        return (out / "results.json").read_text()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("hello")
    run = steps.add_parser("eval")
    run.add_argument("--model", required=True)
    run.add_argument("--suite", required=True)
    run.add_argument("--destination", required=True)
    run.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    # Detached, so no connection is held while the job runs: `result` polls in short requests.
    if args.step == "hello":
        job = hello.submit()
        print(f"execution {job.id}")
        print(f"gpu: {job.result(timeout=900)}")
        print(f"ran as service principal {os.environ['NEST_SERVICE_PRINCIPAL_ID']}")
        return

    job = evaluate.submit(
        args.model,
        args.suite,
        os.environ["GITHUB_SHA"],
        os.environ["FLOCK_TOKEN"],
        args.destination,
    )
    print(f"execution {job.id}")
    args.out.write_text(job.result(timeout=2 * 3600))
    print(f"{job.status().state}: wrote {args.out} and {ORG}:{args.destination}/results.json")


if __name__ == "__main__":
    main()
