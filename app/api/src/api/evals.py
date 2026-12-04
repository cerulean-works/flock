from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.src.api.deps import (
    APIError,
    JSONResponse,
    MemberRunDep,
    OrgDep,
    StoreDep,
    UserDep,
    find_run,
    rest_user,
)
from app.api.src.core.leaderboard import Leaderboard, leaderboard
from app.api.src.core.search import search_runs

router = APIRouter(prefix="/api/v1", tags=["evals"], dependencies=[Depends(rest_user)])

# A headline column: a suite's name, or a task's metric as `<task>/<metric>`.
ColumnKey = Annotated[
    str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\s/]+(/[^\s/]+)?$")
]


class PinBody(BaseModel):
    """The step of a training run's in-loop evals to pin; null (or no body) pins its last."""

    model_config = ConfigDict(extra="forbid")

    step: int | None = Field(None, ge=0)


class HeadlineBody(BaseModel):
    """The leaderboard's columns in order; null or empty shows the top suites again."""

    model_config = ConfigDict(extra="forbid")

    suites: list[ColumnKey] | None = Field(None, max_length=64)


@router.get("/orgs/{org}/leaderboard")
async def get_leaderboard(org: OrgDep, store: StoreDep) -> Response:
    """The org's leaderboard of pinned runs, built here so one request draws the page (E12).

    ``columns`` are the headline columns in order, or with none set the top suites (D211),
    each with its scale and the hash its ranks are under; ``suites`` holds every scored
    suite's column, ``children`` the member suites it opens to, ``heldout`` whether it is a
    held-out suite or a held-out task's metric, never a default column nor in a mean rank
    (040). ``rows`` hold one model each, best mean rank first: ``source`` ``eval`` or
    ``training`` (in-loop evals at ``step``, with their ``limit``, ``dtype`` and
    ``batch_tokens`` in ``settings``), ``verified``, every value (``values``) and each column's
    cell (value, rank, tint and any other hash), and the model's older runs (``older``),
    unranked. Eval runs scored on other ``settings`` than the instrument
    are in ``other_settings``, unranked (D212); in-loop rows are always ranked (E11)."""
    board = Leaderboard(store)
    return JSONResponse(leaderboard(await board.scored(org), await board.headline(org)))


@router.get("/orgs/{org}/leaderboard/runs")
async def get_pins(org: OrgDep, store: StoreDep) -> Response:
    """The org's pinned runs as ``{"runs": [{"project", "run", "step"}]}``, oldest pin first,
    without their scores: what a run's menu reads to offer Add or Remove."""
    return JSONResponse({"runs": await Leaderboard(store).pins(org)})


@router.put("/orgs/{org}/leaderboard/runs/{project}/{run}")
async def pin_run(
    org: OrgDep,
    project: str,
    run: str,
    store: StoreDep,
    user: UserDep,
    body: PinBody | None = None,
) -> Response:
    """Pin a run of the org to its leaderboard, or move its pin to another step. Any member
    may. An eval run is pinned as it is; a training run at ``step`` of its in-loop evals, or
    with none at its last. A run with no eval scores is refused (409)."""
    found = await store.project(org.name, project)
    if found is None:
        raise APIError(404, f"project {org.name}/{project} not found")
    pinned = await find_run(store, found, run)
    board = Leaderboard(store)
    source, steps = await board.source(pinned)
    if source is None:
        raise APIError(409, f"run {run} has no eval scores: no finite eval/* or summary score")
    step = body.step if body is not None else None
    if step is not None and source == "eval":
        raise APIError(409, f"run {run} is an eval run: it has no steps to pin")
    if step is not None and step not in steps:
        raise APIError(409, f"run {run} logged no evals at step {step}")
    await board.pin(org, pinned, step, user.pk)
    return JSONResponse({"project": project, "run": run, "source": source, "step": step})


@router.delete("/orgs/{org}/leaderboard/runs/{project}/{run}", status_code=204)
async def unpin_run(org: OrgDep, project: str, run: str, store: StoreDep) -> Response:
    """Take a run off the org's leaderboard; any member may. Unpinning it again does nothing."""
    found = await store.project(org.name, project)
    if found is None:
        raise APIError(404, f"project {org.name}/{project} not found")
    await Leaderboard(store).unpin(org, await find_run(store, found, run))
    return Response(status_code=204)


@router.get("/orgs/{org}/leaderboard/suites")
async def get_headline(org: OrgDep, store: StoreDep) -> Response:
    """The leaderboard's headline columns in order (E9), or null when none are set."""
    return JSONResponse({"suites": await Leaderboard(store).headline(org)})


@router.put("/orgs/{org}/leaderboard/suites")
async def set_headline(org: OrgDep, body: HeadlineBody, store: StoreDep) -> Response:
    """Set the headline columns, shared by the org: suite names, or ``<task>/<metric>`` for a
    task's metric (D255). The mean rank counts only these. Any member may."""
    if body.suites is not None and len(set(body.suites)) != len(body.suites):
        raise APIError(422, "suites repeat a name")
    board = Leaderboard(store)
    await board.set_headline(org, body.suites)
    return JSONResponse({"suites": await board.headline(org)})


@router.get("/orgs/{org}/runs/search")
async def search(
    org: OrgDep,
    store: StoreDep,
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
) -> Response:
    """Runs across every project of the org, ranked as the compare pickers rank them (D257):
    any word order, separators ignored, a quoted phrase whole, the id, project and model
    matched too; the newest first when nothing is typed. Each with its project and job type."""
    projects = await store.projects([org])
    return JSONResponse({"runs": await search_runs(store, org, projects, q, limit)})


@router.get("/projects/{entity}/{project}/runs/{run}/eval-steps")
async def eval_steps(
    run: MemberRunDep,
    store: StoreDep,
    step: Annotated[int | None, Query(ge=0)] = None,
) -> Response:
    """The steps at which a training run logged in-loop evals (``eval/*``, E4), and with
    ``step`` its values there, read as the leaderboard reads them (``<task>/<metric>`` and
    ``suites/<suite>``). A step it didn't evaluate at is 404."""
    steps = await Leaderboard(store).steps(run)
    if step is None:
        return JSONResponse({"steps": list(steps)})
    if step not in steps:
        raise APIError(404, f"run {run.name} logged no evals at step {step}")
    return JSONResponse({"steps": list(steps), "step": step, "values": steps[step].values})
