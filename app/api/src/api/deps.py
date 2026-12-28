import base64
from collections.abc import Iterable
from typing import Annotated, Any

import orjson
from fastapi import Depends, Request
from fastapi.responses import Response
from pydantic import AfterValidator, Field

from app.api.src import telemetry
from app.api.src.core.accounts import Session, User
from app.api.src.core.errors import Forbidden
from app.api.src.core.store import Org, Project, Run, Store


class JSONResponse(Response):
    """orjson-encoded response that serializes numpy arrays natively (NaN/inf become null).

    Endpoints return these directly so FastAPI skips its own (much slower) serialization.
    """

    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        return orjson.dumps(content, option=orjson.OPT_SERIALIZE_NUMPY)


class APIError(Exception):
    def __init__(self, status_code: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.extra = extra  # more fields for the error body, e.g. the ids of conflicting runs


def check_name(value: str) -> str:
    """wandb's rule for project names: 1-128 characters, none of ``/ \\ # ? % :``."""
    if not 1 <= len(value) <= 128 or value != value.strip():
        raise ValueError("must be 1-128 characters without surrounding whitespace")
    if any(ch in "/\\#?%:" or not ch.isprintable() for ch in value):
        raise ValueError("must not contain / \\ # ? % : or control characters")
    return value


# A project name or organization ID given through the API (names the SDK sends are taken as is).
Name = Annotated[str, AfterValidator(check_name)]


def check_display_name(value: str) -> str:
    """An organization's display name: any text of 1-128 characters once surrounding
    whitespace is dropped, without control characters."""
    value = value.strip()
    if not 1 <= len(value) <= 128:
        raise ValueError("must be 1-128 characters")
    if not all(ch.isprintable() for ch in value):
        raise ValueError("must not contain control characters")
    return value


OrgDisplayName = Annotated[str, AfterValidator(check_display_name)]


def get_store(request: Request) -> Store:
    return request.app.state.store


StoreDep = Annotated[Store, Depends(get_store)]


def check_email(value: str) -> str:
    """Addresses are only checked for shape (nothing is sent to them) and kept lowercased."""
    value = value.strip().lower()
    local, _, domain = value.partition("@")
    if not local or "." not in domain or any(ch.isspace() for ch in value) or len(value) > 254:
        raise ValueError("must be an email address")
    return value


Email = Annotated[str, AfterValidator(check_email)]
Password = Annotated[str, Field(min_length=8, max_length=256)]


WANDB_KEY_REFUSED = (
    "wandb keys only work with the wandb SDK. Use flock login or a browser session instead."
)


async def current_user(request: Request, store: StoreDep) -> User:
    """The user behind the request's access token (``Bearer <jwt>``), CLI token (``Bearer
    flock_cli_…``) or wandb key (``Bearer``, ``x-api-key``, or the wandb SDK's basic auth).
    Which kind it was (D70) is kept in ``request.state.credential``: ``"browser"``, ``"cli"``
    or ``"wandb"`` (any ``api_keys`` row). The session of an access token or CLI token is kept
    in ``request.state.session``, a wandb key in ``request.state.api_key``.
    """
    accounts = store.accounts
    key = request.headers.get("x-api-key")
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":  # what the wandb SDK sends: base64("api:<key>")
        try:
            key = base64.b64decode(credentials).decode().partition(":")[2]
        except ValueError:
            key = None
    elif scheme.lower() == "bearer":
        if credentials.count(".") == 2:  # a JWT; wandb keys have no dots
            session = await accounts.session_for_token(credentials)
            user = await accounts.user(session.user) if session is not None else None
            if session is None or user is None:
                raise APIError(401, "invalid or expired access token")
            request.state.session, request.state.credential = session, "browser"
            telemetry.bind(user=user.pk, credential="browser")
            return user
        if credentials.startswith(accounts.CLI_TOKEN_PREFIX):
            session = await accounts.session_for_cli_token(credentials)
            user = await accounts.user(session.user) if session is not None else None
            if session is None or user is None:
                raise APIError(401, "invalid or expired CLI token: run flock login again")
            request.state.session, request.state.credential = session, "cli"
            telemetry.bind(user=user.pk, credential="cli")
            return user
        key = credentials
    api_key = await accounts.api_key(key) if key else None
    user = await accounts.user(api_key.user) if api_key is not None else None
    if user is None:
        raise APIError(401, "invalid or missing access token, CLI token or wandb key")
    request.state.api_key, request.state.credential = api_key, "wandb"
    telemetry.bind(user=user.pk, credential="wandb")
    return user


UserDep = Annotated[User, Depends(current_user)]


async def rest_user(request: Request, user: UserDep) -> User:
    """The user of a REST API request: a browser session or CLI token. wandb keys are refused
    (D72), so a leaked one reaches tracking and nothing else. The REST routers depend on it."""
    if request.state.credential == "wandb":
        raise APIError(401, WANDB_KEY_REFUSED)
    return user


RestUser = Annotated[User, Depends(rest_user)]


async def viewer(request: Request, store: StoreDep) -> User | None:
    """Who reads a project or dataset that may be public (D111): None for a request with no
    credential at all, or the user of a browser session or CLI token, as ``rest_user`` gives.
    A credential that's present but invalid or expired is still 401, never read as anonymous,
    and a wandb key is still refused (D72)."""
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    if not request.headers.get("x-api-key") and not (scheme and credentials.strip()):
        request.state.credential = None
        return None
    return await rest_user(request, await current_user(request, store))


ViewerDep = Annotated[User | None, Depends(viewer)]


async def wandb_user(user: UserDep) -> User:
    """The user of a wandb protocol request: any credential, wandb keys included. The wandb
    protocol's router depends on it."""
    return user


WandbUser = Annotated[User, Depends(wandb_user)]


async def current_session(request: Request, user: UserDep) -> Session | None:
    """The sign-in session of a request made with an access token or CLI token (None for wandb
    keys)."""
    return getattr(request.state, "session", None)


SessionDep = Annotated[Session | None, Depends(current_session)]


async def session_user(user: UserDep, session: SessionDep) -> User:
    """The user behind a browser's access token. CLI tokens (and wandb keys) are refused, so a
    leaked one can't approve sign-ins for new machines."""
    if session is None or session.kind != "web":
        raise APIError(403, "only a signed-in browser can do this, not a CLI token")
    return user


SessionUserDep = Annotated[User, Depends(session_user)]


async def get_superadmin(user: UserDep) -> User:
    if not user.is_superadmin:
        raise APIError(403, "only a super admin can do this")
    return user


SuperadminDep = Annotated[User, Depends(get_superadmin)]


def app_link(request: Request, store: Store, path: str) -> str:
    """A URL in the dashboard (where invite, reset and sign-in links land)."""
    settings = store.settings
    base = settings.web_url or settings.api_public_url or str(request.base_url)
    return f"{base.rstrip('/')}/{path}"


async def visible_org(name: str, store: Store, user: User) -> Org:
    """The org ``name`` if ``user`` belongs to it; others get the same 404 as unknown orgs."""
    org = await store.find_org(name)
    if org is None or store.accounts.role(user, org) is None:
        raise APIError(404, f"organization {name} not found")
    return org


async def get_org(org: str, store: StoreDep, user: UserDep) -> Org:
    return await visible_org(org, store, user)


OrgDep = Annotated[Org, Depends(get_org)]


def get_admin_org(org: OrgDep, store: StoreDep, user: UserDep) -> Org:
    if store.accounts.role(user, org) != "admin":
        raise APIError(403, f"only admins of {org.name} can do this")
    return org


AdminOrgDep = Annotated[Org, Depends(get_admin_org)]


async def get_readable_project(
    entity: str, project: str, store: StoreDep, viewer: ViewerDep
) -> Project:
    """A project anyone may read if it's public (D112); private ones are 404 to outsiders, the
    same answer as for unknown ones."""
    found = await store.project(entity, project)
    if found is None or store.accounts.access(viewer, found) is None:
        raise APIError(404, f"project {entity}/{project} not found")
    return found


ReadableProjectDep = Annotated[Project, Depends(get_readable_project)]


async def get_member_project(entity: str, project: str, store: StoreDep, user: UserDep) -> Project:
    """A project of the user's orgs; outsiders get 404 even when it's public."""
    found = await store.project(entity, project)
    if found is None or store.accounts.role(user, found.org) is None:
        raise APIError(404, f"project {entity}/{project} not found")
    return found


MemberProjectDep = Annotated[Project, Depends(get_member_project)]


def get_admin_project(project: MemberProjectDep, store: StoreDep, user: UserDep) -> Project:
    if store.accounts.role(user, project.org) != "admin":
        raise APIError(403, f"only admins of {project.entity} can do this")
    return project


AdminProjectDep = Annotated[Project, Depends(get_admin_project)]


async def find_run(store: Store, project: Project, run: str) -> Run:
    found = await store.project_run(project, run)
    if found is None:
        raise APIError(404, f"run {run} not found")
    return found


async def get_readable_run(run: str, project: ReadableProjectDep, store: StoreDep) -> Run:
    return await find_run(store, project, run)


ReadableRunDep = Annotated[Run, Depends(get_readable_run)]


async def get_member_run(run: str, project: MemberProjectDep, store: StoreDep) -> Run:
    return await find_run(store, project, run)


MemberRunDep = Annotated[Run, Depends(get_member_run)]


def check_owner(store: Store, user: User, project: Project, runs: Iterable[Run]) -> None:
    """Members change only their own runs; admins change any run of their orgs."""
    if store.accounts.role(user, project.org) == "admin":
        return
    others = [run.name for run in runs if run.owner != user.pk]
    if others:
        raise Forbidden("you can only change runs you logged", others)
