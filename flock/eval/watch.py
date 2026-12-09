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
# A board's suite a Flock checkpoint is scored on in its place: one without the tasks a Flock
# model can't generate for, each part under its own name, so the board's columns still fill.
NO_GENERATION = {"report": "report_no_generation"}
# What a suite's name may hold, since it goes into an eval's key and its results path.
NAME = re.compile(r"[A-Za-z0-9_.:-]+")
# Where the row of a run in a project that is not private goes: an eval run holds a private
# task's predictions, which such a project would show.
ELSEWHERE = "model-evals"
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
            Where the eval run is logged: the training run's project, or `model-evals` when that project is not private.
        suite (`str`):
            The suite to score: its leaderboards' suite, `report_no_generation` for `report`.
        leaderboards (`tuple[str, ...]`):
            The leaderboards on that suite the training run is tagged for, which the eval run joins.
        key (`str`):
            Names this eval among all evals: equal for the same files, suite, training run, boards and bank hashes, so an eval already started under it is found instead of started again.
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
    Reads `org`'s projects for training runs tagged for a leaderboard and returns the evals to start, oldest run first, and each tagged run left out, with why.

    A run opts in with the tag `board:<name>` for a leaderboard `org` has. Once it has finished its last checkpoint, by step, is scored; every one with the tag `eval:all`, or those saved at the steps of its `eval:step-<n>` tags, also while it trains. The board picks the suite: its own, except `report_no_generation` for `report`, so a run on boards of two suites gets one eval of each. An eval is left out once an eval run linked to the checkpoint, where its row goes and on its leaderboards, holds the suite on every doc at the bank's settings (BF16, the pinned SDPA kernel, batch tokens 16384, no BOS) and agrees with the bank on the hash of every suite both hold. The bank's hash of a suite is the one in the newest finished run of the `bank` project that holds it.

    The row goes beside the run in its project when the project is private, and else to `org`'s private `model-evals`: an eval run holds a private task's predictions, which a public project would show. While `model-evals` is not private, a run of such a project is listed as left out.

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

    # Each board's suite, as a Flock checkpoint is scored on it.
    suite_of = {
        board["name"]: NO_GENERATION.get(board["suite"], board["suite"])
        for board in _answer(api, "GET", f"orgs/{org}/leaderboard")["boards"]
    }
    boards = list(suite_of)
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

    projects = _answer(api, "GET", f"projects?entity={quote(org)}")["projects"]
    # A project the first row creates is private.
    elsewhere = next(
        (project["visibility"] for project in projects if project["name"] == ELSEWHERE), "private"
    )
    for project in projects:
        name = project["name"]
        runs = _answer(api, "POST", f"projects/{org}/{quote(name, safe='')}/runs/query", tagged)
        for run_id, tags, state in zip(
            runs["ids"], runs["data"]["tags"], runs["data"]["state"], strict=True
        ):
            run = f"{org}/{name}/{run_id}"
            target = name if project["visibility"] == "private" else ELSEWHERE
            if elsewhere != "private" and target == ELSEWHERE:
                skipped.append(LeftOut(run, f"its project and {ELSEWHERE} are not private"))
                continue
            by_suite: dict[str, list[str]] = {}
            for board in boards:
                if f"{BOARD}{board}" in tags:
                    by_suite.setdefault(suite_of[board], []).append(board)
            unnamed = [suite for suite in by_suite if not NAME.fullmatch(suite)]
            if unnamed:
                skipped.append(LeftOut(run, "a board's suite is not a suite's name"))
                continue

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
                # The linked eval runs this token can read: one deleted since, or one it
                # cannot read, counts for nothing and stops nothing.
                configs = []
                for eval_run in version["evals"]:
                    entity, eval_project, eval_id = eval_run.split("/")
                    held = api.request(
                        "GET", f"projects/{entity}/{quote(eval_project, safe='')}/runs/{eval_id}"
                    )
                    if held.status_code == 200 and eval_project == target:
                        configs.append(held.json()["config"])
                for suite, joined in by_suite.items():
                    # A row where its row goes, on its boards, of every doc: `flock eval run`
                    # records a limit only in its command.
                    scored = any(
                        set(joined) <= set(config.get("leaderboards") or [])
                        and "--limit" not in str(config.get("command", ""))
                        and config.get("model_digest") == version["digest"]
                        and all(config.get(key) == value for key, value in INSTRUMENT.items())
                        and suite in (config.get("suite_hashes") or {})
                        and all(
                            current.get(held_suite, value) == value
                            for held_suite, value in config["suite_hashes"].items()
                        )
                        for config in configs
                    )
                    if scored:
                        continue
                    # A change of any bank hash, of the run's boards or of where its row goes
                    # starts a key anew, so a checkpoint whose evals failed under the old ones
                    # is tried again. The run is in it too: two runs may save the same files,
                    # and each gets its own row.
                    stamped = repr((sorted(current.items()), tuple(joined), run, target))
                    stamp = hashlib.sha256(stamped.encode()).hexdigest()[:8]
                    found.append(
                        Missing(
                            model=f"flock:{version['model']}@{version['number']}",
                            digest=version["digest"],
                            step=version["step"],
                            run=run,
                            project=target,
                            suite=suite,
                            leaderboards=tuple(joined),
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
