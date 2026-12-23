"""Comments on a project's plots and tables (051). Whoever reads the project reads them; anyone
signed in who reads it may write."""

import unicodedata
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.api.src.api.deps import (
    JSONResponse,
    ReadableProjectDep,
    RestUser,
    StoreDep,
    ViewerDep,
    rest_user,
)
from app.api.src.core.comments import Comments

# Its routes depend on ``rest_user`` first: without a credential they answer 401, whatever the
# project is.
router = APIRouter(prefix="/api/v1", tags=["comments"], dependencies=[Depends(rest_user)])
# The read that answers outsiders too, on public projects (D112).
public = APIRouter(prefix="/api/v1", tags=["comments"])

P = "/projects/{entity}/{project}/comments"


def holds(value: str, *categories: str) -> bool:
    return any(unicodedata.category(char) in categories for char in value)


def check_body(value: str) -> str:
    """Plain text: kept as typed, without the whitespace around it."""
    value = value.strip()
    if not 1 <= len(value) <= 10_000:
        raise ValueError("must be 1-10000 characters")
    if "\0" in value or holds(value, "Cs"):
        raise ValueError("must not contain null characters or half characters")
    return value


def check_key(value: str) -> str:
    if holds(value, "Cc", "Cs"):
        raise ValueError("must not contain control characters")
    return value


Body = Annotated[str, AfterValidator(check_body)]
# An id the dashboard gives something: a run's, a metric's, a table row's.
Key = Annotated[str, Field(min_length=1, max_length=512), AfterValidator(check_key)]
Page = Annotated[
    str,
    Field(max_length=512, pattern=r"^(runs|run/[^/]+|group/[0-9]{1,18})$"),
    AfterValidator(check_key),
]
Element = Annotated[
    str,
    Field(max_length=600, pattern=r"^[a-z]+(/.+)?$", examples=["panel/train/loss", "runs"]),
    AfterValidator(check_key),
]
Id = Annotated[int, Path(ge=1, lt=2**63)]
X = Annotated[float, Field(allow_inf_nan=False)]


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StepPoint(Point):
    """A run's line of a metric, at a history row (a system metric's: at a runtime)."""

    kind: Literal["step"]
    run: Key
    metric: Key
    step: X


class RangePoint(Point):
    """A range of a plot's x axis, over all its lines."""

    kind: Literal["range"]
    axis: Key
    start: X
    end: X


class RunPoint(Point):
    """A run's row in a table of runs."""

    kind: Literal["run"]
    run: Key


class RowPoint(Point):
    """Any other table's row, by its key."""

    kind: Literal["row"]
    row: Key


class Anchor(BaseModel):
    """What a thread is about. ``element`` is a panel (``panel/<id>``) or a table's own id;
    without a ``point``, the element as a whole."""

    model_config = ConfigDict(extra="forbid")

    page: Page
    element: Element
    point: (
        Annotated[StepPoint | RangePoint | RunPoint | RowPoint, Field(discriminator="kind")] | None
    ) = None


class ThreadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchor: Anchor
    body: Body


class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Body


class ThreadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolved: bool


@public.get(P)
async def list_comments(
    project: ReadableProjectDep,
    store: StoreDep,
    viewer: ViewerDep,
    page: Annotated[Page, Query(description="`runs`, `run/<id>` or `group/<id>`")],
) -> Response:
    """A page's threads, open ones first, then the newest. The project's own page (`runs`)
    also has those of runs and groups that were deleted.

    ``detached`` threads are about a run that is no longer in the project. ``issue_repo`` is the
    GitHub repository a thread can be opened as an issue in, if the project has one.
    """
    return JSONResponse(
        {
            "threads": await Comments(store).threads(project, page, viewer),
            "can_write": viewer is not None,
            "issue_repo": project.issue_repo,
        }
    )


@router.post(P, status_code=201)
async def create_thread(
    body: ThreadCreate, user: RestUser, project: ReadableProjectDep, store: StoreDep
) -> Response:
    """Start a thread. Too many comments in a short time are refused (429)."""
    anchor = body.anchor
    point = anchor.point.model_dump() if anchor.point is not None else None
    thread = await Comments(store).create(
        project, user, anchor.page, anchor.element, point, body.body
    )
    return JSONResponse({"id": thread}, status_code=201)


@router.post(P + "/{thread}", status_code=204)
async def reply(
    thread: Id, body: CommentCreate, user: RestUser, project: ReadableProjectDep, store: StoreDep
) -> Response:
    """Add a comment to a thread."""
    await Comments(store).reply(project, thread, user, body.body)
    return Response(status_code=204)


@router.patch(P + "/{thread}", status_code=204)
async def update_thread(
    thread: Id, body: ThreadUpdate, user: RestUser, project: ReadableProjectDep, store: StoreDep
) -> Response:
    """Resolve a thread, or open it again (its author and org admins)."""
    await Comments(store).resolve(project, thread, user, body.resolved)
    return Response(status_code=204)


@router.delete(P + "/{thread}/{comment}", status_code=204)
async def delete_comment(
    thread: Id, comment: Id, user: RestUser, project: ReadableProjectDep, store: StoreDep
) -> Response:
    """Delete a comment (its author and org admins). A thread goes with its last one."""
    await Comments(store).delete(project, thread, comment, user)
    return Response(status_code=204)
