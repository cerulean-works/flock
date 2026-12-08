"""Finds the checkpoints of training runs tagged for a leaderboard that have no eval run yet."""

# Imports nothing heavy: it runs where only the Flock API can be reached, such as a CI runner.

import hashlib
import re
from dataclasses import dataclass
from typing import Any, NamedTuple
from urllib.parse import quote

from flock.cli.api import Api, error_of

# The tag that opts a training run in, `board:<leaderboard>`. The run query matches a tag only
# whole, so the tags asked for are built from the org's leaderboards.
BOARD = "board:"
# Tags that ask for more than the last checkpoint: every one, or the one saved at a step.
ALL = "eval:all"
STEP = "eval:step-"
# The tag that names the suite, `suite:<name>`. Without it the suite is `auto`: the eval picks
# it once it knows the checkpoint's size.
SUITE = "suite:"
AUTO = "auto"
# What a suite's name may hold.
NAME = re.compile(r"[A-Za-z0-9_.:-]+")
# The suites `auto` chooses between, so a row holding either answers it.
BY_SIZE = ("decide", "report_no_generation")
# The bank's settings: an eval run under any other is not the row a leaderboard ranks.
INSTRUMENT = {
    "dtype": "bfloat16",
    "batch_tokens": 16384,
    "sdpa_backend": "EFFICIENT_ATTENTION",
    "add_bos": False,
}


@dataclass(frozen=True, slots=True)
class Missing:
    """
    A checkpoint a training run saved to Flock that is tagged for a leaderboard and has no eval run at the bank's settings.

    Args:
        model (`str`):
            The checkpoint as `flock eval run` takes it, `flock:project:path@number`.
        digest (`str`):
            The version's digest, which names its exact files.
        step (`int`):
            The training step it was saved at.
        run (`str`):
            The training run that saved it, as `entity/project/id`.
        project (`str`):
            The training run's project, where the eval run is logged.
        suite (`str`):
            The suite to score, or `auto` for the one its size calls for.
        leaderboards (`tuple[str, ...]`):
            The leaderboards the training run is tagged for, which the eval run joins.
        key (`str`):
            Names this checkpoint's eval among all evals: equal for the same files, suite, training run, boards and bank hashes, so an eval already started under it is found instead of started again.
    """

    model: str
    digest: str
    step: int
    run: str
    project: str
    suite: str
    leaderboards: tuple[str, ...]
    key: str


class LeftOut(NamedTuple):
    """A tagged training run none of whose checkpoints is scored, as `entity/project/id`, and why."""

    run: str
    reason: str


def missing(api: Api, org: str, bank: str) -> tuple[list[Missing], list[LeftOut]]:
    """
    Reads `org`'s private projects for training runs tagged for a leaderboard and returns the checkpoints to score, oldest run first, and each tagged run left out, with why.

    A run opts in with the tag `board:<name>` for a leaderboard `org` has. Once it has finished its last checkpoint, by step, is scored; every one with the tag `eval:all`, or those saved at the steps of its `eval:step-<n>` tags, also while it trains. The suite is `auto` unless a `suite:<name>` tag names one. A checkpoint is left out once an eval run linked to it, in the run's project and on its leaderboards, holds the suite on every doc at the bank's settings (BF16, the pinned SDPA kernel, batch tokens 16384, no BOS) and agrees with the bank on the hash of every suite both hold. The bank's hash of a suite is the one in the newest finished run of the `bank` project that holds it.

    Only private projects are read: an eval run holds a private task's predictions, which a public project would show. A tagged run of any other project is listed as left out.

    Args:
        api (`Api`):
            The Flock API, signed in as a member of `org`.
        org (`str`):
            The organization.
        bank (`str`):
            The project of `org` whose eval runs say which suite hashes are current.

    Raises:
        `ValueError`: if Flock refuses a query.
        `click.ClickException`: if Flock can't be reached.
    """
    found: list[Missing] = []
    skipped: list[LeftOut] = []

    boards = [board["name"] for board in _answer(api, "GET", f"orgs/{org}/leaderboard")["boards"]]
    tagged = {
        "filter": {
            "$and": [
                {"tags": {"$in": [f"{BOARD}{board}" for board in boards]}},
                {"job_type": {"$ne": "eval"}},
            ]
        },
        "columns": ["tags", "state"],
        "sort": ["created_at"],
        "limit": 100_000,
    }

    # Newest first, so the first hash seen for a suite is the bank's current one.
    current: dict[str, str] = {}
    newest = {
        "filter": {"state": "finished"},
        "columns": [],
        "sort": ["-created_at"],
        "limit": 100_000,
    }
    banked = _answer(api, "POST", f"projects/{org}/{quote(bank, safe='')}/runs/query", newest)
    for run_id in banked["ids"]:
        config = _answer(api, "GET", f"projects/{org}/{quote(bank, safe='')}/runs/{run_id}")
        for held_suite, suite_hash in (config["config"].get("suite_hashes") or {}).items():
            current.setdefault(held_suite, suite_hash)

    for project in _answer(api, "GET", f"projects?entity={quote(org)}")["projects"]:
        name = project["name"]
        runs = _answer(api, "POST", f"projects/{org}/{quote(name, safe='')}/runs/query", tagged)
        for run_id, tags, state in zip(
            runs["ids"], runs["data"]["tags"], runs["data"]["state"], strict=True
        ):
            run = f"{org}/{name}/{run_id}"
            joined = tuple(board for board in boards if f"{BOARD}{board}" in tags)
            if project["visibility"] != "private":
                skipped.append(LeftOut(run, f"its project is {project['visibility']}, not private"))
                continue
            named = [tag.removeprefix(SUITE) for tag in tags if tag.startswith(SUITE)]
            if len(named) > 1:
                skipped.append(LeftOut(run, "more than one suite tag"))
                continue
            suite = named[0] if named else AUTO
            # The name goes into the eval's key and its results path as written.
            if not NAME.fullmatch(suite):
                skipped.append(LeftOut(run, "its suite tag is not a suite's name"))
                continue
            if suite == "report":
                skipped.append(
                    LeftOut(run, "report needs generation: tag suite:report_no_generation")
                )
                continue
            wanted = BY_SIZE if suite == AUTO else (suite,)

            path = f"projects/{org}/{quote(name, safe='')}/runs/{run_id}/models"
            made = [v for v in _answer(api, "GET", path)["made"] if v["step"] is not None]
            made.sort(key=lambda version: version["step"])
            steps = [tag.removeprefix(STEP) for tag in tags if tag.startswith(STEP)]
            if ALL in tags:
                versions = made
            elif steps:
                versions = [v for v in made if str(v["step"]) in steps]
            elif state != "finished":
                # Its last checkpoint changes while it trains, and each would get an eval. A
                # preempted or crashed run may resume, so only a finished one has a last.
                reason = f"{state}: its last checkpoint is scored once it finishes"
                skipped.append(LeftOut(run, reason))
                continue
            else:
                versions = made[-1:]
            if not versions:
                skipped.append(LeftOut(run, "no checkpoint it asks for is saved to Flock"))

            for version in versions:
                scored = False
                for eval_run in version["evals"]:
                    entity, eval_project, eval_id = eval_run.split("/")
                    # A linked run this token cannot read, or one deleted since, counts for
                    # nothing and stops nothing.
                    held = api.request(
                        "GET", f"projects/{entity}/{quote(eval_project, safe='')}/runs/{eval_id}"
                    )
                    if held.status_code != 200:
                        continue
                    config = held.json()["config"]
                    hashes = config.get("suite_hashes") or {}
                    # A row beside the run, on its boards, of every doc: `flock eval run`
                    # records a limit only in its command.
                    scored = scored or (
                        eval_project == name
                        and set(joined) <= set(config.get("leaderboards") or [])
                        and "--limit" not in str(config.get("command", ""))
                        and config.get("model_digest") == version["digest"]
                        and all(config.get(key) == value for key, value in INSTRUMENT.items())
                        and any(name_wanted in hashes for name_wanted in wanted)
                        and all(
                            current.get(held_suite, value) == value
                            for held_suite, value in hashes.items()
                        )
                    )
                if not scored:
                    # A change of any bank hash, or of the run's boards, starts a key anew,
                    # so a checkpoint whose evals failed under the old ones is tried again.
                    # The run is in it too: two runs may save the same files, and each gets
                    # its own row.
                    stamped = repr((sorted(current.items()), joined, run))
                    stamp = hashlib.sha256(stamped.encode()).hexdigest()[:8]
                    found.append(
                        Missing(
                            model=f"flock:{version['model']}@{version['number']}",
                            digest=version["digest"],
                            step=version["step"],
                            run=run,
                            project=name,
                            suite=suite,
                            leaderboards=joined,
                            key=f"{version['digest'][:16]}-{suite.replace(':', '.')}-{stamp}",
                        )
                    )
    return found, skipped


def _answer(api: Api, method: str, path: str, body: Any = None) -> Any:
    """The JSON Flock answers `path` with, or `ValueError` with Flock's reason if it refuses."""
    answer = api.request(method, path, body)
    if answer.status_code != 200:
        raise ValueError(f"{api.host} refused {path} ({error_of(answer)})")
    return answer.json()
