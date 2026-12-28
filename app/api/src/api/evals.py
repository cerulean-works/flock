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
from app.api.src.core.leaderboard import Board, Leaderboard, leaderboard
from app.api.src.core.search import search_runs
from app.api.src.core.store import Org

router = APIRouter(prefix="/api/v1", tags=["evals"], dependencies=[Depends(rest_user)])

# A headline column: a suite's name, or a task's metric as `<task>/<metric>`.
ColumnKey = Annotated[
    str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\s/]+(/[^\s/]+)?$")
]


# A board's name, as a run's config and a URL write it.
BoardName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")]
# A suite's name, a board's columns.
SuiteName = Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\s/]+$")]


class BoardBody(BaseModel):
    """A board's suite, whose columns it shows, and its key column, which orders it."""

    model_config = ConfigDict(extra="forbid")

    suite: SuiteName
    key: ColumnKey


class PinBody(BaseModel):
    """The step of a training run's in-loop evals to pin; null (or no body) pins its last."""

    model_config = ConfigDict(extra="forbid")

    step: int | None = Field(None, ge=0)


class HeadlineBody(BaseModel):
    """The leaderboard's columns in order; null or empty shows the top suites again."""

    model_config = ConfigDict(extra="forbid")

    suites: list[ColumnKey] | None = Field(None, max_length=64)


async def find_board(boards: Leaderboard, org: Org, name: str | None) -> Board | None:
    """The org's board ``name``, None for the org's own board (no name); 404 if it has none."""
    if name is None:
        return None
    for board in await boards.boards(org):
        if board.name == name:
            return board
    raise APIError(404, f"leaderboard {org.name}/{name} not found")


@router.get("/orgs/{org}/leaderboard")
async def get_leaderboard(
    org: OrgDep,
    store: StoreDep,
    board: str | None = None,
    values: Annotated[bool, Query(description="also send every score of every row")] = True,
) -> Response:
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
    are in ``other_settings``, unranked (D212); in-loop rows are always ranked (E11).

    The org's board holds every pinned run and every run whose config names a board in
    ``leaderboards`` (D279). With ``board``, a named board instead (D278, D280): the runs that
    name it and those added to it, on its suite's columns, best in its key column first.
    ``boards`` lists the org's boards, ``board`` the one answered (null for the org's own);
    each row says which boards it names (``declared``) and whether a member added it
    (``added``). ``metrics`` names every task's metric a row holds, so a page can offer them as
    columns without ``values``, which are most of the answer and left out with ``values=false``."""
    boards = Leaderboard(store)
    found = await find_board(boards, org, board)
    entries = await boards.scored(org, found)
    answer = leaderboard(entries, await boards.headline(org), found, values)
    answer["boards"] = [
        {"name": each.name, "suite": each.suite, "key": each.key}
        for each in await boards.boards(org)
    ]
    return JSONResponse(answer)


@router.put("/orgs/{org}/leaderboard/boards/{name}")
async def set_board(
    org: OrgDep, name: BoardName, body: BoardBody, store: StoreDep, user: UserDep
) -> Response:
    """Make a named board of the org, or change its suite and key column (D278). Any member
    may. Runs join it by naming it in their config's ``leaderboards``, or by being added."""
    await Leaderboard(store).set_board(org, name, body.suite, body.key, user.pk)
    return JSONResponse({"name": name, "suite": body.suite, "key": body.key})


@router.delete("/orgs/{org}/leaderboard/boards/{name}", status_code=204)
async def delete_board(org: OrgDep, name: str, store: StoreDep) -> Response:
    """Delete a named board with the list of runs added to it; any member may. Runs that name
    it keep doing so, and show on it again if it is made again."""
    boards = Leaderboard(store)
    found = await find_board(boards, org, name)
    if found is not None:
        await boards.delete_board(found)
    return Response(status_code=204)


@router.get("/orgs/{org}/leaderboard/runs")
async def get_pins(org: OrgDep, store: StoreDep, board: str | None = None) -> Response:
    """The org's pinned runs as ``{"runs": [{"project", "run", "step"}]}``, oldest pin first,
    without their scores: what a run's menu reads to offer Add or Remove. With ``board``, the
    runs added to that named board."""
    boards = Leaderboard(store)
    return JSONResponse({"runs": await boards.pins(org, await find_board(boards, org, board))})


@router.put("/orgs/{org}/leaderboard/runs/{project}/{run}")
async def pin_run(
    org: OrgDep,
    project: str,
    run: str,
    store: StoreDep,
    user: UserDep,
    body: PinBody | None = None,
    board: str | None = None,
) -> Response:
    """Pin a run of the org to its leaderboard, or with ``board`` add it to that named board,
    or move it to another step there. Any member may. An eval run is pinned as it is; a
    training run at ``step`` of its in-loop evals, or with none at its last. A run with no
    eval scores is refused (409)."""
    found = await store.project(org.name, project)
    if found is None:
        raise APIError(404, f"project {org.name}/{project} not found")
    pinned = await find_run(store, found, run)
    boards = Leaderboard(store)
    onto = await find_board(boards, org, board)
    source, steps = await boards.source(pinned)
    if source is None:
        raise APIError(409, f"run {run} has no eval scores: no finite eval/* or summary score")
    step = body.step if body is not None else None
    if step is not None and source == "eval":
        raise APIError(409, f"run {run} is an eval run: it has no steps to pin")
    if step is not None and step not in steps:
        raise APIError(409, f"run {run} logged no evals at step {step}")
    await boards.pin(org, pinned, step, user.pk, onto)
    return JSONResponse({"project": project, "run": run, "source": source, "step": step})


@router.delete("/orgs/{org}/leaderboard/runs/{project}/{run}", status_code=204)
async def unpin_run(
    org: OrgDep, project: str, run: str, store: StoreDep, board: str | None = None
) -> Response:
    """Take a run off the org's leaderboard, or with ``board`` off that named board; any member
    may. Unpinning it again does nothing. A run that names a board in its config stays on it."""
    found = await store.project(org.name, project)
    if found is None:
        raise APIError(404, f"project {org.name}/{project} not found")
    boards = Leaderboard(store)
    onto = await find_board(boards, org, board)
    await boards.unpin(org, await find_run(store, found, run), onto)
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
