# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "click",
#     "httpx",
#     "nest @ git+https://github.com/cerulean-works/nest@701ceae3dcd996aae3038901d80a885db2c704e8",
# ]
# ///
"""Runs calls on Nest from GitHub Actions: `hello` proves the job's sign-in on one GPU; `submit`, `wait` and `cancel` run one eval of a model on a suite across the GPUs of one node; `watch` starts the evals of the checkpoints [`flock.eval.watch.missing`] lists and leaves them to run: the next cycle finds each by its key; `gpu-tests` starts the GPU tests of `tests/training`, for `wait` and `cancel` to follow.

Run it with `uv run --script`, so only Nest and an HTTP client are installed on the runner. The job signs in with the OIDC token GitHub issues for the run (`.github/workflows/nest.yml` sets the `NEST_*` variables). The eval reads its tasks from the Flock hub's eval copies and its weights from Hugging Face, or from Flock for a checkpoint saved there, so the worker needs no shared filesystem. Its shards, one per GPU, are balanced by `seconds/<suite>.json`, each task's scoring seconds from a run of OLMo 2 1B on one H200 at the bank's settings; a suite without one is split by task count. With `--project`, the finished run is also logged there as `flock eval log` logs it, on the leaderboards `--leaderboard` names.

The worker says what it scores in plain lines of its own log, marked `SAY` or `SUMMARY`: the suite and what it measures, each task a shard starts and what it measures, and on a failure the task and the reason. `wait` copies only those lines to the public log, and the `SUMMARY` ones to the job summary too; `watch` shows the last one of each eval it finds. Every other line of the worker's log names hosts and paths and stays on Nest.
"""

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

import grpc  # ty: ignore[unresolved-import]

# Installed by `uv run --script` from the header above, never in flock's own environment.
import nest  # ty: ignore[unresolved-import]
import nest.errors  # ty: ignore[unresolved-import]
from nest.execution import Execution  # ty: ignore[unresolved-import]

ORG = "cerulean-labs"
# The uv project whose lockfile builds the worker's environment: this checkout.
FLOCK = Path(__file__).resolve().parents[2]
# A report on a 7B model is set by its longest task, about two hours.
TIME = "4:00:00"
# The Flock model classes at parity, each built with SDPA attention as `flock eval` builds it:
# `Olmo2` scores as the Hugging Face class of the same weights, and a `Llama32` checkpoint scores
# the same through this workflow as by a Slurm job. A checkpoint of any other class is refused:
# its row would rank beside models it was never compared with.
AT_PARITY = ("flock.training.core.models.olmo2:Olmo2", "flock.training.core.models.llama32:Llama32")
# The suite a Flock checkpoint is scored on when `--suite` is `auto`: `decide` below this many
# parameters, and from it up `report` without the tasks a Flock model can't generate for.
LARGE = 1_000_000_000
# A Hugging Face repo id, as a checkpoint's config names its tokenizer: never a folder.
REPO = re.compile(r"[\w-][\w.-]*/[\w-][\w.-]*")
BY_SIZE = ("decide", "report_no_generation")
# The watcher: the project whose eval runs say which suite hashes are current, and what one cycle
# may start. A checkpoint's eval gets 4 GPUs for the call's time limit and at most 2 start a
# cycle, so a cycle commits at most 32 H200-hours; a 1B checkpoint uses about 1. An eval that
# fails is sent again in a later cycle, 3 times in all.
BANK = "bank-evals"
CALLS = 2
WATCH_GPUS = 4
TRIES = 3
# The marks of the worker's lines meant for the public log, and also for the job summary. Each
# line is written here and says nothing of the model, its project or the node: a model's name
# may be private, and a watched checkpoint's always may.
SAY = "flock-eval: "
SUMMARY = "flock-eval-summary: "


def with_session[T](call: Callable[[], T]) -> T:
    """`call()`, asked again each minute for half an hour while Nest refuses the job a session because the service principal's sessions, each held 10 minutes, are all taken (`session_quota`)."""
    for attempt in range(1, 30):
        try:
            return call()
        except nest.errors.AuthenticationRequiredError as error:
            if "session_quota" not in str(error):
                raise
            print(f"{attempt}: Nest's sessions for this workflow are taken, waiting", flush=True)
            time.sleep(60)
    return call()


class NotAtParity(Exception):
    """A checkpoint cannot be scored as the bank's rows are: its model class is not in `AT_PARITY`, or its config names no tokenizer repo. Its message names only the class, so the public log prints it."""


class Regressed(Exception):
    """The scores do not reproduce the bank's. Its message names the reference run, tasks and suites, so the public log prints it."""


class NotLogged(Exception):
    """The tracker project named for the row can't take it. Its message names only the project, so the public log prints it."""


class TestsFailed(Exception):
    """The GPU tests did not pass. Its message is pytest's last line and the failed tests' names, so the public log prints it."""


class ShardFailed(Exception):
    """A shard's `flock eval run` exited with an error. Its message names only the shard, the task it was on with that task's `about`, and the reason by kind (out of GPU memory, a signal or an exit code), so the public log prints it."""


@nest.remote(gpu=1, cpu=1, time="0:05:00", source=False)
def hello() -> str:
    """The worker's GPU, as `name, memory`."""
    import subprocess

    query = ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"]
    return subprocess.run(query, capture_output=True, text=True, check=True).stdout.strip()


@nest.remote(gpu=1, cpu=8, time="1:00:00", project=FLOCK)
def gpu_tests(marker: str, repository: str, commit: str) -> dict[str, float]:
    """
    Runs the tests of `tests/training` marked `marker` at `commit` of the GitHub `repository` on the worker's H200, with 8 pytest workers as on the Modal H100 they also run on, all but the 32 that compile, and returns the seconds they took. Their full output goes to the worker's log, which names hosts and paths and is read from Nest.

    Raises:
        `TestsFailed`: if pytest exits with an error.
    """
    import signal
    import subprocess
    import sys
    import tarfile
    import tempfile
    import tomllib
    import urllib.request

    clock = time.monotonic()
    # A cancel or time limit sends SIGTERM, which skips the cleanup below unless it becomes
    # an exit.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # Compiled kernels and every temporary file land in a folder removed when the call ends.
    with tempfile.TemporaryDirectory(prefix="nest-gpu-tests-") as scratch:
        # A call's source holds the `flock` package without the tests (`[tool.nest.source]`), so
        # the tests run from the commit's own archive, code and tests together.
        archive = f"https://github.com/{repository}/archive/{commit}.tar.gz"
        with (
            urllib.request.urlopen(archive, timeout=120) as response,
            tarfile.open(fileobj=response, mode="r|gz") as packed,
        ):
            packed.extractall(scratch, filter="data")
        source = Path(scratch, f"{repository.partition('/')[2]}-{commit}")
        # Nest builds the worker's environment without the dev group, so pytest and xdist are
        # installed beside it, at the lockfile's versions.
        locked = tomllib.loads(Path(source, "uv.lock").read_text())["package"]
        tools = [
            f"{package['name']}=={package['version']}"
            for package in locked
            if package["name"] in ("pytest", "pytest-xdist")
        ]
        install = ["uv", "pip", "install", "--python", sys.executable]
        subprocess.run([*install, "--target", f"{scratch}/tools", *tools], check=True)
        env = os.environ | {
            "PYTHONPATH": os.pathsep.join(
                [f"{scratch}/tools", *filter(None, [os.environ.get("PYTHONPATH")])]
            ),
            "TMPDIR": scratch,
            # Never the shared account's cache.
            "HF_HOME": str(Path(scratch, "hf")),
            "TORCHINDUCTOR_CACHE_DIR": str(Path(scratch, "inductor")),
            "TRITON_CACHE_DIR": str(Path(scratch, "triton")),
            "FLASH_ATTENTION_CUTE_DSL_CACHE_ENABLED": "1",
            "FLASH_ATTENTION_CUTE_DSL_CACHE_DIR": str(Path(scratch, "cute")),
            # The call's 8 CPUs, one per pytest worker.
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }
        # The worker's image has no C compiler, which Triton needs, so the 32 tests that compile
        # (the Trainer under `torch.compile`, flash attention over packed documents) are left
        # to the Modal job of pull requests. Work stealing keeps the slow ones apart.
        command = [
            sys.executable, "-m", "pytest", "-q", "tests/training", "-m", marker,
            "-k", "not (compiled_trainer or (packed and flash_attention))", "-n", "8",
            "--dist=worksteal", "-p", "no:cacheprovider", "-rfE",
        ]  # fmt: skip
        # In its own process group, so a cancel ends pytest's workers with it before the
        # folder under them is removed.
        pytest = subprocess.Popen(
            command, cwd=source, env=env, text=True, start_new_session=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )  # fmt: skip
        try:
            output, _ = pytest.communicate()
        finally:
            try:
                os.killpg(pytest.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    print(output, flush=True)
    if pytest.returncode:
        # Only pytest's count and the tests' own names reach the public log: a summary line
        # is `FAILED tests/<file>::<test> - <reason>`, and a reason, a captured log line or
        # a traceback may name a host or a path.
        count, failed = "pytest ended with an error", []
        for line in output.splitlines():
            if re.fullmatch(r"(=+ )?\d+ [\w ,]+ in [\d.]+s( \([\d:]+\))?( =+)?", line):
                count = line.strip("= ")
            named = re.match(r"(FAILED|ERROR) tests/training/[\w/.:\[\]-]+", line)
            if named:
                failed.append(named.group())
        raise TestsFailed("; ".join([count, *failed[:20]]))
    return {"tests": time.monotonic() - clock}


def evaluate(
    model: str,
    suite: str,
    gpus: int,
    add_bos: bool,
    seconds: dict[str, dict[str, float]],
    commit: str,
    secrets: dict[str, str],
    tracker_run: str,
    destination: str,
    project: str,
    leaderboards: list[str],
    display_name: str,
    notes: str,
    bank: str,
) -> dict[str, float]:
    """
    Scores `model` on `suite` with the bank's settings as one shard per GPU, merges the shards and writes the run's `results.json`, with a README, to `destination` in the hub's datasets. Each shard's progress, then the scores, go to one run on the tracker. With `bank`, the file is then compared with that project's newest run of the model, and a score that moved fails the call. With `project`, the finished run is then logged there as `flock eval log` logs it. Returns the seconds each stage of the worker took.

    Args:
        model (`str`): A Hugging Face repo with its revision, `<repo>@<commit>`, or a checkpoint stored in Flock, `flock:<project>:<path>@<version>` or `flock:cerulean-labs/<path>@<version>`, whose version is a number or a tag such as `checkpoint-12000`.
        suite (`str`): A suite's name, or `auto` for a Flock checkpoint: `decide` under a billion parameters, `report_no_generation` from there up.
        gpus (`int`): The call's GPUs, one shard each.
        add_bos (`bool`): Start every context with BOS, as the bank does for Gemma.
        seconds (`dict[str, dict[str, float]]`): By suite, each task's scoring seconds, which balance the shards; a suite without a table is split by task count.
        commit (`str`): The flock commit the source was sent from, recorded in the results.
        secrets (`dict[str, str]`): `flock`, a Flock token that reads `cerulean-labs`'s eval copies and writes `destination`; `tracker`, a Flock tracker key that logs to `cerulean-labs`; `hf`, a Hugging Face token for a gated model, or empty.
        tracker_run (`str`): The progress run's id in `cerulean-labs/eval-ci`, chosen before the call so the workflow can say where to watch it.
        destination (`str`): Where in `flock-datasets` the results are written, as `<folder>/<name>`: `<name>.json` beside the folder's `README.md`. The folder must already be private.
        project (`str`): A tracker project of `cerulean-labs` the finished run is also logged to, with its predictions, or empty to log only the progress run.
        leaderboards (`list[str]`): The leaderboards that run joins.
        display_name (`str`): That run's display name, or empty for the tracker's.
        notes (`str`): That run's notes, or empty.
        bank (`str`): A tracker project of `cerulean-labs` whose newest finished run of `model` is the reference `flock eval compare` checks the scores against, or empty to compare with nothing.

    Raises:
        `Regressed`: if `bank` holds no such run, the two files cannot be compared, or a task or suite in both moved past its tolerance; the results are already at `destination`.
        `NotAtParity`: if a Flock checkpoint's model class is not in `AT_PARITY`, before anything is scored.
        `ShardFailed`: if a shard's run fails; the other shards are stopped.
        `subprocess.CalledProcessError`: if the merge fails.
        `NotLogged`: if `project` is not private, before anything is scored, or again before the row is logged, with the results already at `destination`.
        `ValueError`: if `project` already holds this run.
        `Exception`: whatever the fifth attempt to stage a pin raised.
    """
    import shutil
    import signal
    import subprocess
    import tempfile

    os.environ["FLOCK_TOKEN"] = secrets["flock"]
    # The sign-in below and the logging step read one host, never the shared account's.
    os.environ["FLOCK_HOST"] = "https://flock-api.cerulean.works"
    os.environ["FLOCK_COMMIT"] = commit
    os.environ["WANDB_API_KEY"] = secrets["tracker"]
    # Never the shared account's own token: a gated model loads only with the one sent.
    for name in ("HF_TOKEN", "HF_TOKEN_PATH", "HUGGING_FACE_HUB_TOKEN"):
        os.environ.pop(name, None)
    if secrets["hf"]:
        os.environ["HF_TOKEN"] = secrets["hf"]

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
        # A tracker run keeps copies of its files, private predictions among them.
        os.environ["WANDB_DIR"] = scratch
        # A Flock checkpoint's files, downloaded once below and read there by every shard.
        os.environ["FLOCK_CACHE"] = str(Path(scratch, "flock"))
        # These would win over `HF_HOME` for the hub's files, here and in the offline shards.
        for name in ("HF_HUB_CACHE", "HF_XET_CACHE", "HUGGINGFACE_HUB_CACHE"):
            os.environ.pop(name, None)

        import huggingface_hub
        import wandb

        from flock.cli.api import Api, error_of
        from flock.eval import hub
        from flock.eval.compare import compare
        from flock.eval.run import shard_tasks
        from flock.eval.tasks import SUITES
        from flock.eval.tasks.suite import by_name, pins
        from flock.eval.tracking import log_results_file, read_run_bytes, tracker_summary
        from flock.hub import models, s3
        from flock.hub.datasets._convert import Target

        # A run's page shows its host and job, so a row goes only to a private project (one
        # the run creates is private), and a refused one fails here, before any scoring.
        # Asked again before the row is logged, since scoring takes hours.
        def refuse_unless_private() -> None:
            api = Api(os.environ["FLOCK_HOST"], secrets["flock"])
            with api.client:
                found = api.get(f"projects/{ORG}/{project}")
            missing = f"project {ORG}/{project} not found"
            if found.status_code == 404 and error_of(found) == missing:
                return
            if found.status_code != 200:
                raise NotLogged(f"the query of {ORG}/{project} answered {found.status_code}")
            if found.json()["visibility"] != "private":
                raise NotLogged(f"{ORG}/{project} is not a private project")

        if project:
            refuse_unless_private()

        # The training step a checkpoint was saved at, which the row's notes name.
        step = None
        if model.startswith("flock:"):
            # By number from here on, so a tag moved while the shards load changes nothing.
            version = models.cache.resolve(model.removeprefix("flock:"))
            scope = f"{version.org}/" if version.project is None else f"{version.project}:"
            model = f"flock:{scope}{version.name}@{version.number}"
            # Its two small files first, so a class without parity fails before anything is
            # staged or downloaded.
            small = ["flock.json", "config.json"]
            folder = models.download(model.removeprefix("flock:"), allow=small)
            saved = json.loads(Path(folder, "flock.json").read_text())
            step = saved.get("step")
            if saved["architecture"] not in AT_PARITY:
                raise NotAtParity(f"{saved['architecture']} has no parity on record")
            config = json.loads(Path(folder, "config.json").read_text())
            # Its tokenizer is downloaded by repo id for the offline shards.
            tokenizer = config.get("hf_repo")
            if not isinstance(tokenizer, str) or not REPO.fullmatch(tokenizer):
                raise NotAtParity("its config names no Hugging Face repo for its tokenizer")
            if suite == "auto":
                # The parameters are the weight files' bytes over the saved dtype's width;
                # their headers add a few kilobytes.
                weights = [
                    file.size
                    for file in models.cache.select(
                        version.files or (), "*.safetensors", None, False
                    )
                ]
                width = 2 if saved.get("dtype") in ("bfloat16", "float16") else 4
                suite = BY_SIZE[sum(weights) / width >= LARGE]
        elif suite == "auto":
            raise ValueError("only a Flock checkpoint's suite is chosen by its size")

        # The reference is the bank's newest run of the model at these settings, read here so a
        # bank without one fails before any scoring.
        if bank:
            query = {
                "filter": {
                    "config.model": {"$eq": model},
                    "config.dtype": {"$eq": "bfloat16"},
                    "config.batch_tokens": {"$eq": 16384},
                    "config.add_bos": {"$eq": add_bos},
                    "config.sdpa_backend": {"$eq": "EFFICIENT_ATTENTION"},
                    "state": {"$eq": "finished"},
                },
                "columns": [],
                "sort": ["-created_at"],
                "limit": 100_000,
            }
            # The newest of them that holds this suite: the bank also keeps the model's rows
            # on other suites, which share only some of its tasks.
            reference = []
            api = Api(os.environ["FLOCK_HOST"], secrets["flock"])
            with api.client:
                answer = api.post(f"projects/{ORG}/{bank}/runs/query", query)
                if answer.status_code != 200:
                    raise Regressed(f"{ORG}/{bank} refused the query for its reference run")
                for run_id in answer.json()["ids"]:
                    held = api.get(f"projects/{ORG}/{bank}/runs/{run_id}")
                    if held.status_code == 200 and suite in (
                        held.json()["config"].get("suite_hashes") or {}
                    ):
                        reference = [run_id]
                        break
            if not reference:
                raise Regressed(f"{ORG}/{bank} holds no finished run of the model on {suite}")
            banked = Path(scratch, "banked.json")
            written = read_run_bytes(f"{ORG}/{bank}/{reference[0]}", "results.json")
            if written is None:
                raise Regressed(f"{ORG}/{bank}/{reference[0]} holds no results.json")
            banked.write_bytes(written)

        tasks = list(by_name(SUITES[suite].tasks).values())
        # A shard scores its tasks in this order, so its first task without predictions is the
        # one it is on.
        sharded = shard_tasks(tasks, gpus, seconds.get(suite, {}))
        planned = [len(shard) for shard in sharded]
        named = f"{len(tasks)} task{'' if len(tasks) == 1 else 's'}"
        on = f"{named} on {gpus} GPU{'' if gpus == 1 else 's'}"
        print(f"{SUMMARY}Scoring {suite}, {on}: {SUITES[suite].about}", flush=True)
        if bank:
            print(
                f"{SAY}Then its scores are compared with the bank's run of this model.", flush=True
            )
        if project:
            print(
                f"{SAY}Then it is logged as a row, with notes saying what was scored.", flush=True
            )
        # Opened before anything is staged, so a refused key fails first. It ends failed if
        # the call raises.
        with wandb.init(
            entity=ORG,
            project="eval-ci",
            id=tracker_run,
            name=tracker_run,
            job_type="eval-ci",
            config={
                "model": model,
                "suite": suite,
                "add_bos": add_bos,
                "flock_commit": commit,
                "shards": planned,
                "logged_to": project,
            },
            settings=wandb.Settings(base_url="https://flock-api.cerulean.works"),
            resume="never",
        ) as run:
            # Written first, so a token that cannot write the folder fails before the run.
            readme = Path(scratch, "README.md")
            readme.write_text(
                "# Evals from CI on Nest\n\nEach `<run id>.json` is the `results.json` of one"
                " `flock eval run` (BF16, batch tokens 16384) started by the `nest` workflow of"
                " cerulean-works/flock and run on Nest, its tasks scored as shards on the GPUs of"
                " one node and joined with `flock eval merge`; the id is the workflow run's, or"
                " the key of a call the workflow sent by itself. The file records its model,"
                " suite and flock commit. Tasks came from this org's eval copies, weights from"
                " Hugging Face or Flock's model registry. Compare a file with a banked one using"
                " `flock eval compare`.\n"
            )
            target = Target.s3(s3.credentials(ORG))
            target.put(readme, f"{destination.rpartition('/')[0]}/README.md")

            # Staged and downloaded once, for every shard.
            print(f"{SAY}Copying the tasks' datasets from the hub's eval copies.", flush=True)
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
            print(f"{SAY}Downloading the model's weights.", flush=True)
            if model.startswith("flock:"):
                folder = models.download(model.removeprefix("flock:"))
                # The tokenizer's repo, which the shards load offline.
                tokenizer = json.loads(Path(folder, "config.json").read_text())["hf_repo"]
                huggingface_hub.snapshot_download(
                    tokenizer, allow_patterns=["*.json", "*.model", "*.txt"]
                )
            else:
                repo, _, revision = model.partition("@")
                # Into `HF_HOME`, where the shards find them.
                huggingface_hub.snapshot_download(repo, revision=revision)
                # A repo with only a SentencePiece model is scored through it once the cache
                # records that the repo has no `tokenizer.json`, which only a refused
                # download writes; offline, the shards could not tell.
                try:
                    huggingface_hub.hf_hub_download(repo, "tokenizer.json", revision=revision)
                except huggingface_hub.errors.EntryNotFoundError:
                    pass
            stages["weights"], clock = time.monotonic() - clock, time.monotonic()

            # With the staged copies required and every Hugging Face read offline, a task that
            # would read anything but the hub's copy, or a shard that would fetch weights, fails.
            # The tracker key stays with this process, which alone logs, and the Hugging Face
            # token with it: the shards read the cache offline.
            kept = {"WANDB_API_KEY", "HF_TOKEN"}
            env = {
                **{name: value for name, value in os.environ.items() if name not in kept},
                "FLOCK_EVAL_HUB": str(staged),
                "HF_DATASETS_OFFLINE": "1",
                "HF_HUB_OFFLINE": "1",
                "TMPDIR": scratch,
                # Qwen3.5's reference kernel pads each row to a multiple of 64 tokens, so one
                # batch of 5,461 three-token requests peaks at 118 GiB. That fits a shard's H200
                # only if earlier tasks left the cache unfragmented; expandable segments change
                # no score.
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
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
            balance.write_text(json.dumps(seconds.get(suite, {})))
            folders = [Path(scratch, "out", f"shard-{index}") for index in range(1, gpus + 1)]
            # The GPUs the scheduler gave this call, which on a shared node need not start at 0.
            given = os.environ.get("CUDA_VISIBLE_DEVICES", "")
            devices = given.split(",") if given else [str(index) for index in range(gpus)]
            shards = []
            try:
                for index, folder in enumerate(folders, start=1):
                    command = [
                        *flock, "eval", "run", "--model", model, "--suite", suite,
                        "--dtype", "bfloat16", "--batch-tokens", "16384",
                        "--shard", f"{index}/{gpus}", "--balance", str(balance),
                        "--out", str(folder),
                    ]  # fmt: skip
                    if add_bos:
                        command.append("--add-bos")
                    device = {"CUDA_VISIBLE_DEVICES": devices[index - 1]}
                    # The shard writes to its own copy of the file, so this one closes at once.
                    with Path(scratch, f"shard-{index}.log").open("w") as log:
                        shard = subprocess.Popen(
                            command, env=env | device, stdout=log, stderr=subprocess.STDOUT
                        )
                    shards.append(shard)

                # A task writes its predictions once it is scored, so their count is its shard's
                # progress.
                told = [-1] * gpus
                while True:
                    time.sleep(30)
                    done = [len(list(folder.glob("predictions/*.jsonl"))) for folder in folders]
                    progress = {f"shard_{i}/tasks_done": n for i, n in enumerate(done, start=1)}
                    run.log({"tasks_done": sum(done), "tasks": sum(planned), **progress})
                    # Each time a shard has moved on, the task it is on now and what it measures.
                    for index, shard in enumerate(sharded, start=1):
                        count = done[index - 1]
                        if count < len(shard) and told[index - 1] != count:
                            told[index - 1] = count
                            print(
                                f"{SAY}{sum(done)} of {named} done; shard {index} "
                                f"scores {shard[count].name}: {shard[count].about}",
                                flush=True,
                            )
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
                        # Only these words leave the log: which task, and the reason by kind.
                        shard, count = sharded[index - 1], done[index - 1]
                        where = "after its last task"
                        if count < len(shard):
                            where = f"while scoring {shard[count].name} ({shard[count].about})"
                        if "OutOfMemoryError" in copy.read_text(errors="replace"):
                            reason = "the GPU ran out of memory"
                        elif code < 0:
                            reason = f"it was stopped by signal {-code}"
                        else:
                            reason = f"it exited with code {code}"
                        left = []
                        for shard, count in zip(sharded, done, strict=True):
                            left.extend(task.name for task in shard[count:])
                        scored = f"{sum(done)} of {named} scored"
                        print(f"{SUMMARY}{scored}; left: {', '.join(left)}.", flush=True)
                        failure = ShardFailed(f"shard {index} of {gpus} stopped {where}: {reason}")
                        print(f"{SUMMARY}Failed: {failure}.", flush=True)
                        raise failure
                    if all(code == 0 for code in codes):
                        break
                print(f"{SUMMARY}All {named} scored.", flush=True)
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

            # Decided as `flock eval compare` decides.
            if bank:
                try:
                    found = compare(banked, merged / "results.json")
                except ValueError as error:
                    # Its reason names both files' paths on this node: for this log only.
                    print(f"not comparable: {error}", flush=True)
                    raise Regressed(f"not comparable with {ORG}/{bank}/{reference[0]}") from None
                # A task or suite scored differently on purpose (another hash) cannot be
                # compared and is only listed; a score that moved under the same hash fails.
                run.summary["changed"] = [name for name, _ in found.changed]
                moved = [f"{breach.name} {breach.field}" for breach in found.breaches]
                if moved or not (found.tasks or found.changed):
                    listed = ", ".join(moved[:20]) or "no task in both files"
                    raise Regressed(f"against {ORG}/{bank}/{reference[0]}: {listed}")
                run.summary["compared_with"] = f"{ORG}/{bank}/{reference[0]}"
                listed = f"; {len(found.changed)} scored differently on purpose were only listed"
                same = f"No score moved against the bank's run{listed if found.changed else ''}."
                print(f"{SUMMARY}{same}", flush=True)

            # A second run, in the project people read: the scores, the results file and every
            # task's predictions, a private task's under `private/`. It refuses a public
            # project for those, and a file the project already holds.
            if project:
                clock = time.monotonic()
                refuse_unless_private()
                log_results_file(
                    merged / "results.json",
                    project,
                    entity=ORG,
                    leaderboards=leaderboards,
                    display_name=display_name or None,
                    notes=notes or None,
                    gpus=gpus,
                    step=step,
                )
                run.summary["stage_seconds/logging"] = time.monotonic() - clock
                print(f"{SUMMARY}Logged as a row, its notes saying what was scored.", flush=True)
    return stages


def public_lines(job: Execution, offset: int) -> tuple[list[tuple[str, str]], int]:
    """
    Reads `job`'s log from `offset` to its end and returns its whole lines marked `SAY` or `SUMMARY`, each as `(mark, text)`, and the offset after the last whole line, where the next read starts.
    """
    data = b""
    while True:
        at = offset + len(data)
        part = with_session(lambda at=at: job.logs(1 << 20, offset=at))
        data += part.data
        if not part.exists or part.next_offset >= part.size or not part.data:
            break
    # A line the worker is still writing is read whole on the next call.
    whole = data[: data.rfind(b"\n") + 1]
    lines = []
    for line in whole.decode(errors="replace").splitlines():
        for mark in (SAY, SUMMARY):
            if line.startswith(mark):
                lines.append((mark, line.removeprefix(mark)))
    return lines, offset + len(whole)


def admitted(call: Callable[[], Execution]) -> Execution:
    """
    Sends `call` to Nest until the Project admits it. The Project admits a fixed number of GPUs at a time and refuses a call past it at once, so the call is sent again each minute for half an hour, while another one ends.

    Raises:
        `SystemExit`: if Nest refuses it for another reason, or still after half an hour.
    """
    refused = 0
    while True:
        try:
            return with_session(call)
        except grpc.RpcError as error:
            refused += 1
            if error.code() != grpc.StatusCode.RESOURCE_EXHAUSTED or refused == 30:
                raise SystemExit(f"not submitted: {error.code().name}") from None
            print(f"{refused}: the Project's GPUs are taken, waiting", flush=True)
            time.sleep(60)


def send(
    key: str,
    model: str,
    suite: str,
    gpus: int,
    add_bos: bool,
    destination: str,
    project: str,
    leaderboards: list[str],
    name: str,
    notes: str,
    bank: str,
    limit: str,
) -> Execution:
    """
    Sends one [`evaluate`] call to Nest under `key`, once, with the workflow's secrets, the suite's seconds table and the workflow run in the notes, and returns it without waiting.

    Raises:
        `SystemExit`: if a secret is missing.
        `grpc.RpcError`: if Nest refuses the call, with `RESOURCE_EXHAUSTED` when the Project's GPUs are taken.
    """
    secrets = {
        "flock": os.environ.get("FLOCK_TOKEN", ""),
        "tracker": os.environ.get("TRACKER_KEY", ""),
        "hf": os.environ.get("HF_TOKEN", ""),
    }
    if not secrets["flock"] or not secrets["tracker"]:
        raise SystemExit("set the repository secrets FLOCK_EVAL_TOKEN and CI_WANDB_FLOCK")
    seconds = {}
    for table in BY_SIZE if suite == "auto" else [suite]:
        path = Path(__file__).parent / "seconds" / f"{table}.json"
        if path.exists():
            seconds[table] = json.loads(path.read_text())
    # Where a reader of the logged row finds its workflow run and its file.
    run_url = f"github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/"
    scored = f"Scored by {run_url}{os.environ['GITHUB_RUN_ID']}, results"
    notes = f"{notes}\n\n{scored} {ORG}:{destination}.json.".strip()
    call = nest.remote(gpu=gpus, cpu=12 * gpus, time=limit, project=FLOCK)(evaluate)
    return call.submit_with_key(
        key, model, suite, gpus, add_bos, seconds, os.environ["GITHUB_SHA"], secrets, key,
        destination, project, leaderboards, name, notes, bank,
    )  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("hello")
    submit = steps.add_parser("submit")
    submit.add_argument("--model", required=True)
    submit.add_argument("--suite", required=True)
    submit.add_argument("--destination", required=True)
    submit.add_argument("--gpus", type=int, choices=[1, 2, 4, 8], default=8)
    submit.add_argument("--add-bos", action="store_true")
    submit.add_argument("--project", default="")
    submit.add_argument("--leaderboard", dest="leaderboards", action="append", default=[])
    submit.add_argument("--name", default="")
    submit.add_argument("--notes", default="")
    submit.add_argument("--bank", default="")
    steps.add_parser("watch")
    tests = steps.add_parser("gpu-tests")
    tests.add_argument("--marker", default="gpu")
    steps.add_parser("wait")
    steps.add_parser("cancel")
    args = parser.parse_args()

    if args.step == "hello":
        print(f"gpu: {hello.submit().result(timeout=900)}")
        print(f"ran as service principal {os.environ['NEST_SERVICE_PRINCIPAL_ID']}")
        return

    # This log is public. A call is named here by its key and its execution id only, and a
    # failure by its kind: Nest's message and the worker's traceback name hosts and jobs, and a
    # member of the Project reads them from Nest.
    # The calls this job has sent so far, by key: each step adds its own before sending, so the
    # later steps find a call even when the one that sent it was cut short.
    sent = os.environ.get("NEST_KEYS", "").split()
    if args.step == "gpu-tests":
        key = f"flock-gpu-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
        with open(os.environ["GITHUB_ENV"], "a") as env:
            env.write(f"NEST_KEYS={' '.join([*sent, key])}\n")
        job = admitted(
            lambda: gpu_tests.submit_with_key(
                key, args.marker, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
            )
        )
        print(f"execution {job.id}", flush=True)
        return

    if args.step == "submit":
        if not args.project and (args.leaderboards or args.name or args.notes):
            raise SystemExit("a leaderboard, a name or notes need --project")
        # One key per workflow run and attempt, so a rerun of the workflow is a new call.
        key = f"flock-ci-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
        with open(os.environ["GITHUB_ENV"], "a") as env:
            env.write(f"NEST_KEYS={' '.join([*sent, key])}\n")
        job = admitted(
            lambda: send(
                key,
                args.model,
                args.suite,
                args.gpus,
                args.add_bos,
                args.destination,
                args.project,
                args.leaderboards,
                args.name,
                args.notes,
                args.bank,
                TIME,
            )
        )
        # Why it runs, in words. The model is named only by the masked input, never here.
        if os.environ["GITHUB_EVENT_NAME"] == "push":
            why = (
                f"A push to main changed the eval code or what it runs on, so the reference "
                f"model is scored on "
                f"{args.suite} again and must give the bank's scores."
            )
        else:
            chosen = "the suite its size picks" if args.suite == "auto" else args.suite
            why = f"Started by hand: the model given is scored on {chosen}"
            if args.bank:
                why += " and must give the bank's scores"
            why += ", logged as a row too." if args.project else "."
        # This step ends here, so GitHub serves its log, and the id with it, while the call runs.
        where = f"execution {job.id}, tracker run {ORG}/eval-ci/{key}, results {args.destination}"
        print(f"{why}\n{where}", flush=True)
        print(f"::notice title=Nest call::{where}")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(f"{why}\n\n{where}\n\n")
        return

    if args.step == "watch":
        # Only Nest is installed here. The watcher needs flock's API client and nothing else
        # of flock, so it is imported from this checkout.
        sys.path.insert(0, str(FLOCK))
        from flock.cli.api import Api
        from flock.eval.watch import missing

        api = Api("https://flock-api.cerulean.works", os.environ.get("FLOCK_TOKEN", ""))
        try:
            with api.client:
                found, skipped = missing(api, ORG, BANK)
        # Flock's reason names the project asked about, which may be private.
        except ValueError:
            raise SystemExit("Flock refused a query of the watcher") from None

        # A run is named by its id and a checkpoint by its step: a private project's name and
        # its models' paths stay out of this log.
        print(
            "Each finished training run tagged board:<name> has its last checkpoint scored on "
            "its board's suite, and one tagged eval:all or eval:step-<n> its checkpoints as it "
            "trains, unless a row of them is already there.",
            flush=True,
        )
        lines = [f"run {run.rpartition('/')[2]}: left out, {why}" for run, why in skipped]
        # The evals are left to run: nothing here waits for them or cancels them, so a cycle
        # takes seconds and one that fails halfway stops no eval an earlier one started. The
        # next cycle finds each by its key.
        started, taken, unreached = 0, False, False
        for checkpoint in found:
            label = f"run {checkpoint.run.rpartition('/')[2]} step {checkpoint.step}"
            try:
                # Each try has its own key: one that still runs is left alone, and one that
                # failed moves on to the next try.
                for attempt in range(1, TRIES + 1):
                    key = f"flock-watch-{checkpoint.key}-{attempt}"
                    job = with_session(lambda key=key: Execution.find(key))
                    if job is not None:
                        status = with_session(job.status)
                        # What its worker said last: how far it got, or why it failed. A log
                        # that can't be read changes nothing here.
                        try:
                            said, _ = public_lines(job, 0)
                        except Exception:  # noqa: BLE001
                            said = []
                        last = f": {said[-1][1]}" if said else ""
                        # Not a failure: the call may still run, and an operator reconciles it.
                        if status.state == "UNKNOWN":
                            lines.append(f"{label}: Nest does not know its eval's state ({key})")
                            break
                        if status.terminal and not status.succeeded:
                            lines.append(
                                f"{label}: try {attempt} ended {status.state} ({key}){last}"
                            )
                            continue
                        state = (
                            "is scored and its row is not linked yet"
                            if status.succeeded
                            else "runs"
                        )
                        lines.append(f"{label}: its eval {state} ({key}){last}")
                        break
                    if taken or started == CALLS:
                        lines.append(f"{label}: waits for a later cycle")
                        break
                    path = checkpoint.model.removeprefix("flock:").rpartition("@")[0]
                    try:
                        job = with_session(lambda key=key, checkpoint=checkpoint, path=path: send(
                            key, checkpoint.model, checkpoint.suite, WATCH_GPUS, False,
                            f"eval-ci/nest/{key}", checkpoint.project, list(checkpoint.leaderboards),
                            f"{path}, step {checkpoint.step}",
                            f"Scored for the training run {checkpoint.run}.", "", TIME,
                        ))  # fmt: skip
                    except grpc.RpcError as error:
                        if error.code() != grpc.StatusCode.RESOURCE_EXHAUSTED:
                            raise
                        taken = True
                        lines.append(
                            f"{label}: the Project's GPUs are taken, waits for a later cycle"
                        )
                        break
                    started += 1
                    lines.append(
                        f"{label}: started on {checkpoint.suite}, try {attempt} of {TRIES}, "
                        f"execution {job.id}"
                    )
                    break
                else:
                    lines.append(f"{label}: its eval failed {TRIES} times and is not tried again")
                    print(f"::error title=Eval failed::{lines[-1]}")
            # Nest's own message names hosts and jobs, so only the error's kind is printed.
            # A send that failed may still have started, so nothing more is sent this cycle.
            except Exception as error:  # noqa: BLE001
                lines.append(f"{label}: Nest could not be asked ({type(error).__name__})")
                unreached = taken = True
        print("\n".join(lines) or "nothing to score", flush=True)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write("\n".join(f"- {line}" for line in lines) or "nothing to score")
            summary.write("\n")
        if unreached:
            raise SystemExit("Nest could not be asked about every checkpoint")
        return

    # Every call to Nest below is retried, as a lost connection or a refused poll says nothing
    # about the call.
    if args.step == "cancel":
        # Run after every eval, so a cancelled, timed-out or failed workflow holds no GPU. Sent
        # whatever the state: a call that has finished keeps its own, and a cancel is safe to
        # repeat.
        unreached = []
        for key in sent:
            for attempt in range(5):
                try:
                    job = with_session(lambda key=key: Execution.find(key))
                    if job is not None:
                        with_session(job.cancel)
                    print(f"execution {job.id if job else 'none'}: cancel sent", flush=True)
                    break
                except Exception as error:  # noqa: BLE001
                    print(f"cancel attempt {attempt + 1}: {type(error).__name__}", flush=True)
                    if attempt == 4:
                        unreached.append(key)
                    else:
                        time.sleep(10 * 2**attempt)
        if unreached:
            raise SystemExit(f"no cancel reached Nest for {', '.join(unreached)}")
        return

    # The calls run at once on Nest, so waiting for them in turn takes as long as the longest.
    failed, said_already = [], []
    summary = open(os.environ["GITHUB_STEP_SUMMARY"], "a")  # noqa: SIM115 - kept for the step
    for key in sent:
        start_time, state, lost, job, offset = time.monotonic(), None, 0, None, 0
        # Whether the worker's own words for a failure reached the summary.
        worded = False
        while True:
            try:
                job = job or with_session(lambda key=key: Execution.find(key))
                if job is None:
                    failed.append(f"no execution under {key}")
                    break
                status = with_session(job.status)
                lost = 0
            except Exception as error:  # noqa: BLE001
                lost += 1
                # This call is given up, and the others are still waited for.
                if lost == 6:
                    failed.append(f"{key}: {type(error).__name__}")
                    job = None
                    break
                time.sleep(30)
                continue
            # The worker's plain lines since the last look; a log that can't be read now is read
            # at the next look, and it holds nothing the call's state depends on.
            try:
                said, offset = public_lines(job, offset)
            except Exception as error:  # noqa: BLE001
                said = []
                print(f"{key}: its log could not be read ({type(error).__name__})", flush=True)
            for mark, text in said:
                print(text, flush=True)
                if mark == SUMMARY:
                    summary.write(f"- {text}\n")
                    worded = worded or text.startswith("Failed:")
            summary.flush()
            if status.state != state:
                state = status.state
                print(f"{key} {time.monotonic() - start_time:6.0f} s  {state}", flush=True)
            # `UNKNOWN` is final for the caller too: an operator reconciles it. The worker's last
            # lines may reach its log after its state does, so the log is read once more.
            if status.terminal or state == "UNKNOWN":
                time.sleep(15)
                try:
                    said, offset = public_lines(job, offset)
                except Exception:  # noqa: BLE001
                    said = []
                for mark, text in said:
                    print(text, flush=True)
                    if mark == SUMMARY:
                        summary.write(f"- {text}\n")
                        worded = worded or text.startswith("Failed:")
                break
            time.sleep(30)
        if job is None:
            continue
        for attempt in range(3):
            try:
                stages = job.result()
                for name, value in stages.items():
                    print(f"{name}: {value:.0f} s")
                break
            except nest.errors.RemoteExecutionError as error:
                # Only the script's own errors carry a message written for this log.
                ours = error.remote_type.endswith(
                    (".ShardFailed", ".NotLogged", ".NotAtParity", ".Regressed", ".TestsFailed")
                )
                message = error.remote_message if ours else ""
                failed.append(f"execution {job.id}: {error.remote_type} {message}")
                # A shard's failure the worker already put in the summary is not written twice.
                if worded and error.remote_type.endswith(".ShardFailed"):
                    said_already.append(failed[-1])
                break
            except Exception as error:  # noqa: BLE001
                # A call that did not succeed raises the same each time; only a lost read is new.
                if state == "SUCCEEDED" and attempt < 2:
                    time.sleep(30)
                    continue
                failed.append(f"execution {job.id}: {type(error).__name__}")
                break
    for failure in failed:
        if failure not in said_already:
            summary.write(f"- **Failed:** {failure}\n")
    summary.close()
    if failed:
        raise SystemExit("\n".join(failed))


if __name__ == "__main__":
    main()
