"""Logging results and their files to the flock tracker through the `wandb` SDK, and reading the files back."""

import dataclasses
import hashlib
import json
import logging
import shutil
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

import wandb

from flock.cli import credentials
from flock.cli.api import Api, error_of
from flock.eval.items import SHARED, items, margin
from flock.eval.outcomes import OUTCOMES, PRIVATE_OUTCOMES, TaskOutcomes
from flock.eval.results import (
    WrittenResults,
    predictions_name,
    scale,
    stays_inside,
    tokens_name,
)

logger = logging.getLogger(__name__)


def log_to_tracker(
    results: dict[str, Any],
    project: str,
    *,
    results_file: Path | None = None,
    entity: str | None = None,
    host: str | None = None,
    leaderboards: Sequence[str] = (),
    display_name: str | None = None,
    notes: str | None = None,
    gpus: int | None = None,
    step: int | None = None,
) -> None:
    """
    Logs one `eval` run to `project`: the provenance, each task's hash (`task_hashes`) and each suite's members and hash (`suite_members`, `suite_hashes`) as its config, and each task's metrics and `docs_per_second` as its summary, named `<task>/<metric>`, with each scored suite's score as `suites/<suite>`. With `results_file`, the run also gets that file as `results.json` and, from schema 9 on, each task's `predictions/<task>.jsonl` found beside it, under `private/predictions/<task>.jsonl` for a task on a private dataset, and the [`outcome_files`] made from them.

    The SDK's own settings decide where it goes (`wandb login --host` for the flock tracker), unless `entity` or `host` name it. A run that uploads predictions of a task on a private dataset goes to the signed-in Flock API and, without `entity`, its user's default organization, where the project's visibility can be read.

    Args:
        results (`dict[str, Any]`):
            The results' JSON form: [`~eval.results.Results.to_dict`] for a live run, or a written `results.json` as read. Only the provenance fields it holds are logged.
        project (`str`):
            The tracker project.
        results_file (`Path`, *optional*):
            The written `results.json` of `results`, whose folder holds `predictions/`. Nothing is uploaded if not set.
        entity (`str`, *optional*):
            The organization to log to, or `None` for the SDK's default.
        host (`str`, *optional*):
            The tracker's URL, logged to online as a new run, or `None` for the SDK's settings.
        leaderboards (`Sequence[str]`, *optional*):
            The organization's leaderboards the run joins, logged as the config's `leaderboards`. A name no board has joins nothing. Not logged if empty.
        display_name (`str`, *optional*):
            The run's display name, or `None` for the tracker's.
        notes (`str`, *optional*):
            More of the run's notes, such as how its requests differ from the model's intended use. The notes open with [`run_notes`] either way.
        gpus (`int`, *optional*):
            The GPUs the run was scored on, which the notes name. Left out of them if not set.
        step (`int`, *optional*):
            The training step a Flock checkpoint was saved at, which the notes name. Left out of them if not set.

    Raises:
        `ValueError`: if predictions of a task on a private dataset would go to a project that is public, or whose visibility can't be read (not signed in to Flock, or Flock refuses the query), or a `results_file` of schema 9 or later isn't a file named `results.json` or names one predictions file for two tasks, or `results` is a quantized run's (its names end in `@<format>`), before the run is created.
        `click.ClickException`: if Flock can't be reached for that check.
    """
    # A 4-bit run's names end in `@<format>`: its scores never sit beside BF16 ones on a board.
    if any("@" in task["task"] for task in results["tasks"]):
        raise ValueError("a quantized run isn't logged to the tracker")
    summary = tracker_summary(results)
    config = {
        **results["provenance"],
        "task_hashes": {task["task"]: task["task_hash"] for task in results["tasks"]},
        # A suite's members grow as tasks are added, so a score is comparable only between runs
        # with the same members.
        "suite_members": {suite["suite"]: suite["members"] for suite in results["suites"]},
        # Two suite scores are comparable only when their hashes are equal.
        "suite_hashes": {suite["suite"]: suite["suite_hash"] for suite in results["suites"]},
    }
    if leaderboards:
        config["leaderboards"] = list(leaderboards)

    files = _run_files(results, results_file)
    private = [name for name in files if name.startswith("private/")]
    # Only a backfill, which names its host, goes online whatever `WANDB_MODE` says; a live run
    # keeps the SDK's mode even when the check below names its host.
    backfill = host is not None
    if private:
        # The run goes where the visibility was read.
        entity, host = _private_destination(private, project, entity, host)

    # Leaving the block finishes the run, with exit code 1 if the update raised, so a failed log
    # isn't left running on the tracker.
    # A backfill is online even where `WANDB_MODE` says offline, so it never reports a run it
    # didn't log. Never resumed, live or backfilled, so a `WANDB_RUN_ID` left in the environment
    # can't overwrite another run or its files.
    # Always a new run, even inside a training script's active run, which `wandb.init` would
    # otherwise return (`reinit`'s default outside notebooks), with its own project.
    # Notes open with what was scored, in words; the caller's follow.
    opening = run_notes(results, gpus=gpus, step=step)
    settings = None
    if host is not None:
        settings = (
            wandb.Settings(base_url=host, mode="online")
            if backfill
            else wandb.Settings(base_url=host)
        )
    with wandb.init(
        entity=entity,
        project=project,
        job_type="eval",
        name=display_name,
        notes=f"{opening}\n\n{notes}" if notes else opening,
        config=config,
        settings=settings,
        resume="never",
        reinit="create_new",
    ) as run:
        # `WANDB_MODE=disabled` gives a run that logs nothing, so nothing is staged for it either.
        if run.disabled:
            return
        # A sweep or launch agent can replace the entity and project `wandb.init` was given, so
        # private predictions go only to the project whose visibility was read.
        # An offline run is synced later, and `wandb sync` can send it to any project, past the
        # check; its private predictions wait for an online `flock eval log`.
        if private and run.offline:
            raise ValueError(
                "an offline run can be synced to any project: private predictions are uploaded "
                "only online; log the folder later with flock eval log"
            )
        if private and (run.entity, run.project) != (entity, project):
            raise ValueError(
                f"the run went to {run.entity}/{run.project}, not the checked {entity}/{project}: "
                "private predictions are not uploaded"
            )
        run.summary.update(summary)
        # Copied under their names on the run, so a banked copy named otherwise still arrives as
        # results.json. `now`: each starts uploading at once, and leaving the block waits for it.
        for name, path in files.items():
            copy = Path(run.dir) / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            # Owner-only from the start: the staging folder may be readable by others where the
            # predictions' own folder isn't. `copyfile` keeps an existing file's mode.
            copy.touch(mode=0o600)
            shutil.copyfile(path, copy)
            # Literally, not as a glob: a task name may hold `[`.
            run.save(str(copy), base_path=run.dir, policy="now", glob=False)
        if len(files) > 1:  # predictions beside `results.json`
            _log_outcomes(run, files)


def _log_outcomes(run: wandb.Run, files: dict[str, Path]) -> None:
    """Uploads the [`outcome_files`] made from `files`, the run's files by their names on it, or warns: a comparison does without them, so they never fail a log."""

    def read_file(name: str) -> str | None:
        return files[name].read_bytes().decode() if name in files else None

    def sizes() -> dict[str, int]:
        return {name: path.stat().st_size for name, path in files.items()}

    try:
        # `run:` for the names of a tracker run's files.
        logged = WrittenResults.read(f"run:{files['results.json']}", read_file, sizes=sizes)
        for name, text in outcome_files(logged).items():
            written = Path(run.dir) / name
            written.parent.mkdir(parents=True, exist_ok=True)
            written.touch(mode=0o600)
            written.write_text(text, encoding="utf-8")
            run.save(str(written), base_path=run.dir, policy="now", glob=False)
    except Exception as error:  # noqa: BLE001 - whatever it is, the run itself is logged
        logger.warning("no outcomes files, so comparing this run will be slower: %s", error)


def outcome_files(run: WrittenResults) -> dict[str, str]:
    """
    Returns the outcomes files of a tracker run as JSON text by their names on it: `outcomes.json` for the tasks on public datasets and `private/outcomes.json` for those on private ones, each only if it holds a task.

    A file holds `schema_version`, 1, and `tasks`, a [`~eval.outcomes.TaskOutcomes`] for each accuracy task. A task whose predictions [`~eval.items.items`] refuses, such as any before schema 11, is left out, so a comparison reads the predictions and gives the reason.

    Args:
        run (`WrittenResults`):
            The run, read with `sizes`. Its predictions are read one task at a time.
    """
    sizes = run.sizes() if run.sizes is not None else {}
    tasks: dict[str, list[TaskOutcomes]] = {OUTCOMES: [], PRIVATE_OUTCOMES: []}
    for result in run.tasks:
        name = run.predictions_file(result.task)
        if scale(result.primary_metric) != "accuracy" or name not in sizes:
            continue
        # Read once, so the docs and the hash of their text come from the same rows.
        scoped = dataclasses.replace(run, read_file=cache(run.read_file))
        try:
            docs = items([scoped], result.task, "all")
        # The last two are for JSON nested too deep and a number too large for a float.
        except ValueError, RecursionError, OverflowError:
            continue
        rows = scoped.predictions(result.task) or []
        text = json.dumps([[row.get(key) for key in SHARED] for row in rows])
        entry = TaskOutcomes(
            task=result.task,
            task_hash=result.task_hash,
            metric=result.primary_metric,
            predictions_bytes=sizes[name],
            text_hash=hashlib.sha256(text.encode()).hexdigest(),
            ids=[doc.id for doc in docs],
            correct=[doc.runs[0].correct for doc in docs],
            margins=[margin(doc.runs[0], doc.gold) for doc in docs],
        )
        tasks[PRIVATE_OUTCOMES if result.dataset.private else OUTCOMES].append(entry)

    files = {}
    for name, entries in tasks.items():
        if entries:
            data = {"schema_version": 1, "tasks": [dataclasses.asdict(entry) for entry in entries]}
            files[name] = json.dumps(data, separators=(",", ":")) + "\n"
    return files


def run_notes(results: dict[str, Any], *, gpus: int | None = None, step: int | None = None) -> str:
    """
    The opening of a logged eval run's notes, for a teammate who meets the run cold: one sentence naming the model at its revision, version or `step`, the suites scored with their task count, the dtype and the `gpus`, then each suite's `about` as the registry has it now. Ids stay in the config.
    """
    # Imported here: the registry imports torch, and reading results stays torch-free.
    from flock.eval.tasks import SUITES, TASKS

    provenance = results["provenance"]
    name, _, version = provenance["model"].partition("@")
    if name.startswith("flock:"):
        model = f"the Flock checkpoint {name.removeprefix('flock:')}, version {version}"
        if step is not None:
            model += f" (step {step:,})"
    elif name.startswith("local:"):
        model = f"the local model {name.removeprefix('local:')}"
    else:
        model = f"{name} at revision {version[:8]}"

    # The suites asked for, those no other scored suite holds, and the tasks asked for alone.
    held = set()
    for suite in results["suites"]:
        held.update(suite["members"])
    asked = [suite["suite"] for suite in results["suites"] if suite["suite"] not in held]
    loose = [task["task"] for task in results["tasks"] if task["task"] not in held]
    parts = [*asked, f"{len(loose)} task{'' if len(loose) == 1 else 's'} of its own"]
    scored = f"on {' and '.join(parts if loose else asked)}"
    # Dtypes are named as people write them, BF16 rather than bfloat16.
    dtype = {"bfloat16": "BF16", "float32": "FP32", "float16": "FP16"}.get(provenance["dtype"])
    tasks = len(results["tasks"])
    opening = f"Scored {model} {scored}: {tasks} task{'' if tasks == 1 else 's'}"
    opening += f" in {dtype or provenance['dtype']}"
    if gpus is not None:
        opening += f" on {gpus} GPU{'' if gpus == 1 else 's'}"

    # A suite or task scored before it was renamed or removed has no sentence to give.
    lines = [f"{opening}."]
    lines += [f"{suite}: {SUITES[suite].about}" for suite in asked if suite in SUITES]
    # A few tasks asked for alone are said in words; more would bury the opening.
    if len(loose) <= 5:
        lines += [f"{task}: {TASKS[task].about}" for task in loose if task in TASKS]
    return "\n\n".join(lines)


def tracker_summary(results: dict[str, Any]) -> dict[str, Any]:
    """The summary [`log_to_tracker`] gives a run of `results` (a results file's JSON form): each task's metrics and `docs_per_second` as `<task>/<metric>`, and each scored suite's score as `suites/<suite>`. A job that logs its own run, such as a progress view, gives it the same names."""
    summary: dict[str, Any] = {}
    for task in results["tasks"]:
        for name, value in task["metrics"].items():
            # A written file holds an infinite or NaN score as null: absent, as a null suite is.
            if value is not None:
                summary[f"{task['task']}/{name}"] = value
        if task["docs_per_second"] is not None:
            summary[f"{task['task']}/docs_per_second"] = task["docs_per_second"]
    for suite in results["suites"]:
        if suite["score"] is not None:
            summary[f"suites/{suite['suite']}"] = suite["score"]
    return summary


def _run_files(results: dict[str, Any], results_file: Path | None) -> dict[str, Path]:
    """The files the tracker shows a run's docs from, by their names on the run: `results_file` as `results.json` and, from schema 9 on, each task's predictions file and per-token values found beside it, under `private/` when its dataset is private. An older file's predictions have no outcome (`correct`) and its tasks no privacy mark, so only its results go."""
    files = {}
    if results_file is None:
        return files
    files["results.json"] = results_file
    if results["schema_version"] < 9:
        return files

    # The predictions are the ones beside `results.json`, so two renamed copies of results in
    # one folder can't both claim them, and a link can't pair one folder's tasks with another's.
    if results_file.name != "results.json" or results_file.is_symlink():
        raise ValueError(
            f"{results_file} isn't a file named results.json, so the predictions beside it may "
            "belong to another run: log it from its own folder as results.json"
        )
    # Two tasks reading one file (a repeated name, or names a case-insensitive disk takes as
    # one) with different privacy marks would send it under both names.
    seen = set()
    for task in results["tasks"]:
        name = predictions_name(task["task"])
        path = results_file.parent / name
        # A link could send any local file under a task's name.
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"{path} is a link; upload the predictions themselves")
        if not path.is_file():
            continue
        stat = path.stat()
        identity = (stat.st_dev, stat.st_ino)
        if identity in seen:
            raise ValueError(f"{path} is the predictions file of two tasks")
        seen.add(identity)
        # A damaged mark must not pass as public.
        marked = task["dataset"].get("private")
        if not isinstance(marked, bool):
            raise ValueError(  # noqa: TRY004 - a damaged file, refused as a value
                f"{task['task']}: dataset.private is {marked!r}, not true or false"
            )
        # The tracker lists and serves a run's `private/` files to the organization's members
        # only, whatever the project's visibility.
        files[f"private/{name}" if marked else name] = path
        # The per-token values beside them, from schema 12 on, go where they go: token ids of a
        # private dataset are its text.
        # Only schema 12 on writes them, so an older run's neighbour of that name isn't its own.
        name = tokens_name(task["task"])
        tokens = results_file.parent / name
        if results["schema_version"] < 12 or not (tokens.is_file() or tokens.is_symlink()):
            continue
        if tokens.is_symlink():
            raise ValueError(f"{tokens} is a link; upload the per-token values themselves")
        # Hard links too: one file under a private and a public name would go out under both.
        stat = tokens.stat()
        if (stat.st_dev, stat.st_ino) in seen:
            raise ValueError(f"{tokens} is the file of two tasks")
        seen.add((stat.st_dev, stat.st_ino))
        files[f"private/{name}" if marked else name] = tokens
    return files


def _private_destination(
    private: list[str], project: str, entity: str | None, host: str | None
) -> tuple[str, str]:
    """
    The organization and host a run with the `private` predictions files goes to: `entity` (or the signed-in user's default organization) on the signed-in Flock API, once `project` there is known to be private.

    A run in a project has the project's visibility, so a private dataset's per-doc rows go only to a project known to be private, checked before the run exists. A project the run creates is private (the tracker's default). Their `private/` names keep them members-only if the project is made public later, on a tracker that enforces it.
    """
    api, default_org = _signed_in(host)
    entity = entity or default_org
    with api.client:
        answer = api.get(f"projects/{entity}/{project}")
    if answer.status_code == 200:
        visibility = answer.json()["visibility"]
    elif answer.status_code == 404 and error_of(answer) == f"project {entity}/{project} not found":
        visibility = "new"
    else:
        raise ValueError(f"{api.host} refused the project query ({error_of(answer)})")
    if visibility not in ("private", "new"):
        raise ValueError(
            f"{entity}/{project} is {visibility}, and {', '.join(private)} hold predictions "
            "on a private dataset: log to a private project"
        )
    return entity, api.host


def log_results_file(
    path: Path,
    project: str,
    *,
    entity: str | None = None,
    leaderboards: Sequence[str] = (),
    display_name: str | None = None,
    notes: str | None = None,
    gpus: int | None = None,
    step: int | None = None,
) -> str:
    """
    Logs a written `results.json` to `project` as written, in the organization `entity` (the default organization of the signed-in Flock user when it is None), on the Flock API that user signed in to, and returns `entity/project`. The file goes on the run, with the predictions beside it from schema 9 on, as [`log_to_tracker`] uploads them, and `leaderboards`, `display_name`, `notes`, `gpus` and `step` are the run's as there.

    A field the file lacks stays absent from the run: an older file's missing `sdpa_backend` means an unknown kernel, not none. The tracker stamps the run with this machine's host, time and commit; the scoring job's are the config's `created_at` and `flock_commit`.

    Raises:
        `ValueError`: if the file's schema isn't 6 to 13, Flock refuses the sign-in or the query, the project already has a run with the file's `model` and `created_at` that didn't fail or crash, the project is public and the predictions of a task on a private dataset would go to it, or the file is schema 9 or later and isn't a file named `results.json` or names one predictions file for two tasks.
        `click.ClickException`: if Flock can't be reached.
        `wandb.errors.Error`: if the tracker refuses the run, for example for a wandb key set for another server.
    """
    results = json.loads(path.read_text())
    # Schemas 6 to 13 hold every field the run is built from. Older files lack suite hashes, and
    # some lack suites.
    if results.get("schema_version") not in (6, 7, 8, 9, 10, 11, 12, 13):
        raise ValueError(f"{path} has schema {results.get('schema_version')}; only 6 to 13 log")
    provenance = results["provenance"]

    api, default_org = _signed_in()
    entity = entity or default_org
    with api.client:
        # A run already logged, live or by an earlier backfill, has the same model and start
        # time. `task_hashes` isn't matched: the tracker keeps it as one column per task. A run
        # that failed or crashed may hold no scores, so it doesn't count.
        query = {
            "filter": {
                "$and": [
                    {"config.model": {"$eq": provenance["model"]}},
                    {"config.created_at": {"$eq": provenance["created_at"]}},
                    {"state": {"$nin": ["failed", "crashed"]}},
                ]
            },
            "columns": [],
            "limit": 1,
        }
        answer = api.post(f"projects/{entity}/{project}/runs/query", query)

    # A project that doesn't exist yet holds no run; the first run creates it. Any other 404
    # (a server without the route) would skip the check, so it refuses.
    if answer.status_code == 200:
        runs = answer.json()["ids"]
    elif answer.status_code == 404 and error_of(answer) == f"project {entity}/{project} not found":
        runs = []
    else:
        raise ValueError(f"{api.host} refused the run query ({error_of(answer)})")
    if runs:
        raise ValueError(f"{path} is already logged as {entity}/{project}/{runs[0]}")

    # The run goes to the API and organization the query searched, whatever the SDK's settings.
    log_to_tracker(
        results,
        project,
        results_file=path,
        entity=entity,
        host=api.host,
        leaderboards=leaderboards,
        display_name=display_name,
        notes=notes,
        gpus=gpus,
        step=step,
    )
    return f"{entity}/{project}"


def read_run_file(
    run: str, name: str, credential: credentials.Credentials | None = None
) -> str | None:
    """
    Returns a file the tracker run `run`, as `entity/project/id`, uploaded, such as `results.json`, as UTF-8 text whatever the server says, or `None` if it has no file of that name. Reads as [`read_run_bytes`] does.

    Raises:
        `ValueError`, `click.ClickException`: as [`read_run_bytes`].
    """
    data = read_run_bytes(run, name, credential)
    # Rows hold text from schema 11 on.
    return data.decode() if data is not None else None


def read_run_bytes(
    run: str, name: str, credential: credentials.Credentials | None = None
) -> bytes | None:
    """
    Returns a file the tracker run `run`, as `entity/project/id`, uploaded, such as a task's per-token values, or `None` if it has no file of that name. Reads with `credential`, on its server, or as the signed-in Flock user if not given.

    Raises:
        `ValueError`: if `run` isn't `entity/project/id`, you aren't signed in, or Flock refuses the read for another reason than a missing file (an unknown run, a project you can't read).
        `click.ClickException`: if Flock can't be reached.
    """
    # A client normalizes `..` in a URL, which would leave the run.
    if len(run.split("/")) != 3 or not stays_inside(run):
        raise ValueError(f"expected a run as entity/project/id, got {run!r}")
    if not stays_inside(name):
        raise ValueError(f"{name!r} isn't a file name inside {run}")

    entity, project, run_id = run.split("/")
    # No organization lookup: the run names its own, and a read is one request per file.
    found = credential or _credential()
    api = Api(found.host, found.token)
    with api.client:
        answer = api.get(f"projects/{entity}/{project}/runs/{run_id}/files/{quote(name)}")
    if answer.status_code == 200:
        return answer.content
    if answer.status_code == 404 and error_of(answer) == "file not found":
        return None
    raise ValueError(f"{api.host} refused {run}'s {name} ({error_of(answer)})")


def _signed_in(host: str | None = None) -> tuple[Api, str]:
    """The Flock API the user signed in to (at `host`, if given) and the user's default organization, or `ValueError` if there's no sign-in, Flock refuses it, or the user has no organization."""
    found = _credential(host)
    api = Api(found.host, found.token)
    with api.client:
        me = api.get("me")
    if me.status_code != 200:
        raise ValueError(f"{found.host} refused your credential ({error_of(me)})")
    entity = me.json().get("default_org")
    if entity is None:
        raise ValueError("You don't belong to any organization.")
    # A new client for the caller's requests: a closed one can't be reopened.
    return Api(found.host, found.token), entity


def _credential(host: str | None = None) -> credentials.Credentials:
    """The Flock credential `flock login` saved or `FLOCK_TOKEN` sets (for `host`, if given), or `ValueError` if there's none."""
    found = credentials.resolve(host)
    if found is None:
        raise ValueError("Not logged in: run flock login, or set FLOCK_TOKEN.")
    return found
