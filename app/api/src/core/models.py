"""Models (014, D97-D109): numbered, immutable versions in each org's ``flock-models`` bucket.

Postgres is the registry: it numbers versions, tags them and links them to runs. The bytes are
in S3, one folder per upload attempt (``{prefix}/u/{ulid}/``, D99), written by the client through
the proxy while the upload is open and checked here when it's committed (D100). Deleting moves a
version's folder to the trash bucket that deleted datasets wait in (D93, D109), and a sweep
expires idle uploads, removes stray folders, empties the trash and applies retention.

A model's folder is its ``prefix``: its name when it was made. Renaming a model changes only the
name (D134), so every S3 key is built from the prefix, never the name.
"""

import asyncio
import contextlib
import dataclasses
import hashlib
import re
import secrets
import time
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
import orjson

from app.api.src import metrics, telemetry
from app.api.src.core.datasets import GLOBAL, TAG, Scope
from app.api.src.core.errors import BadGateway, Conflict, Forbidden, Invalid, NotFound
from app.api.src.core.key_provider import ProviderError
from app.api.src.db.timeouts import lift_idle_timeout
from app.api.src.s3_proxy.upstream import DELETE_BATCH, ListedObject, Upstream, UpstreamError

if TYPE_CHECKING:
    import asyncpg

    from app.api.src.core.accounts import User
    from app.api.src.core.s3 import Bucket
    from app.api.src.core.store import Org, Run, Store

log = telemetry.logger(__name__)

MIB = 1024 * 1024
GIB = 1024 * MIB
# A segment of a model's name (D98): lowercase letters, digits, `.`, `-` and `_`. A name is a
# path of segments (D158).
NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
NAME_LIMIT = 255
CHECKPOINT = re.compile(r"checkpoint-\d+")
# The version an eval run's config names (D106, 025's D182), as eval's provenance writes it:
# `flock:{model}@{number}`, the model as D162 writes it, and a number, never a tag, which a later
# move would make name another version. A project's name may hold `@`, a path can't.
EVAL_MODEL = re.compile(r"flock:(.+)@([1-9][0-9]{0,8})")
SHA256 = re.compile(r"[0-9a-f]{64}")
# A ULID's alphabet (Crockford's base32), and the folder of an upload under flock-models.
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# A model's folder may be nested (D158, D161). Segments are lowercase and a ULID is upper case, so
# the first `/u/{ulid}/` is the upload's.
UPLOAD_FOLDER = re.compile(r"(.+?)/u/([0-9A-HJKMNP-TV-Z]{26})/")
INDEX = "model.safetensors.index.json"
SINGLE = "model.safetensors"
REQUIRED = ("config.json", "flock.json")
MANIFEST = "manifest.json"
STATES = ("open", "committed", "aborted", "expired")


def new_ulid() -> str:
    """A ULID: 48 bits of milliseconds, then 80 random bits, in 26 characters that sort by
    time."""
    value = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    return "".join(CROCKFORD[(value >> shift) & 31] for shift in range(125, -1, -5))


def check_name(name: str) -> None:
    """Raises ``Invalid`` unless ``name`` is a model's path: folders and a name joined by ``/``
    (D158)."""
    if not 0 < len(name) <= NAME_LIMIT or not all(NAME.fullmatch(s) for s in name.split("/")):
        raise Invalid(
            "Model names are folders and a name joined by /, each up to 100 lowercase letters, "
            "digits, dots, hyphens and underscores, starting with a letter or digit, and at most "
            f"{NAME_LIMIT} characters in all."
        )


def display(org: str, project: str | None, name: str) -> str:
    """How a model is written (D162): ``org/name`` when global, ``project:name`` in a
    project."""
    return f"{project}:{name}" if project is not None else f"{org}/{name}"


def is_checkpoint(tag: str) -> bool:
    return CHECKPOINT.fullmatch(tag) is not None


def check_tag(tag: str) -> None:
    """D96's rules for tag names, and ``primary`` taken by the primary version (D107)."""
    if not TAG.fullmatch(tag):
        raise Invalid(
            "Tag names are up to 100 letters, digits, dots, hyphens and underscores, starting "
            "with a letter or digit."
        )
    if tag.isdigit():
        raise Invalid("Tag names can't be only digits, since those are version numbers.")
    if tag.lower() == "primary":
        raise Invalid("primary names the primary version, so it can't be a tag.")


def check_file_path(path: str) -> None:
    """Raises ``Invalid`` unless ``path`` may name a file of a version (D99)."""
    if not path or len(path.encode()) > 800:
        raise Invalid("File paths are 1 to 800 bytes.")
    if any(ord(c) < 32 or ord(c) == 127 for c in path) or "\\" in path:
        raise Invalid(f"{path} holds a control character or a backslash.")
    if any(segment in ("", ".", "..") for segment in path.split("/")):
        raise Invalid(f"{path} isn't a relative path of folders and a file name.")
    if path == MANIFEST:
        raise Invalid(f"{MANIFEST} is written by Flock once the upload is committed.")


def digest(files: Iterable[dict[str, Any]]) -> str:
    """The version's digest (D98): the sha256 of ``{path}\\t{size}\\t{sha256}\\n`` per file,
    sorted by path."""
    lines = "".join(
        f"{f['path']}\t{f['size']}\t{f['sha256']}\n" for f in sorted(files, key=lambda f: f["path"])
    )
    return hashlib.sha256(lines.encode()).hexdigest()


class Incomplete(Conflict):
    """The upload's objects aren't what was declared (HTTP 409): the paths, by what's wrong."""

    def __init__(self, message: str, **paths: list[str]) -> None:
        super().__init__(message)
        self.paths = {k: v for k, v in paths.items() if v}


class TagTaken(Conflict):
    """The tag is on another version (HTTP 409); ``version`` is its number."""

    def __init__(self, tag: str, version: int, checkpoint: bool = False) -> None:
        why = " Checkpoint tags don't move." if checkpoint else ""
        super().__init__(f"{tag} is on version {version}.{why}")
        self.version = version


class Taken(Conflict):
    """A model already has the name a deleted one would be restored to, or one would be renamed
    to (HTTP 409)."""


@dataclass(frozen=True)
class Model:
    pk: int
    org: int
    name: str
    created_by: int | None
    created_at: float
    last_number: int
    primary_version: int | None
    primary_set_by: int | None
    primary_set_at: float | None
    deleted_at: float | None
    deleted_by: int | None
    prefix: str  # its folder in flock-models (D134)
    project_pk: int | None = None  # its scope (D159): None for global
    project: str | None = None

    @property
    def scope(self) -> Scope:
        return Scope(self.project_pk, self.project)


@dataclass(frozen=True)
class Version:
    pk: int
    number: int
    digest: str
    total_bytes: int
    metadata: str
    step: int | None
    created_by: int | None
    created_at: float
    ulid: str
    run: str | None  # entity/project/id of the run that made it
    tags: list[str]
    eval_runs: int


@dataclass(frozen=True)
class Upload:
    pk: int
    ulid: str
    model: int
    user: int | None
    state: str
    files: str
    metadata: str
    tags: list[str]
    make_primary: bool
    run: str | None
    step: int | None
    dedupe_key: str | None
    created_at: float
    last_activity_at: float
    prefix: str  # its model's folder (D134)
    project: str | None = None  # its model's project (D159)


MODEL_COLUMNS = (
    "m.pk, m.org_pk, m.name, m.created_by, extract(epoch FROM m.created_at)::float8, "
    "m.last_number, m.primary_version_pk, m.primary_set_by, "
    "extract(epoch FROM m.primary_set_at)::float8, extract(epoch FROM m.deleted_at)::float8, "
    "m.deleted_by, m.prefix, m.project_pk, (SELECT name FROM projects WHERE pk = m.project_pk)"
)
RUN_PATH = (
    "(SELECT o.name || '/' || p.name || '/' || r.name FROM runs r "
    "JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk "
    "WHERE r.pk = {column} AND r.deleted_at IS NULL)"
)
# The eval runs of the version in ``{column}`` that aren't deleted: what ``evals`` lists, what
# ``eval_runs`` counts and what keeps a version from retention (D106, D109).
LIVE_EVALS = (
    "model_version_runs e JOIN runs r ON r.pk = e.run_pk AND r.deleted_at IS NULL "
    "WHERE e.version_pk = {column} AND e.kind = 'eval'"
)
VERSION_COLUMNS = (
    "v.pk, v.number, v.digest, v.total_bytes, v.metadata::text, v.step, v.created_by, "
    "extract(epoch FROM v.created_at)::float8, u.ulid, "
    f"{RUN_PATH.format(column='v.run_pk')}, "
    "coalesce((SELECT array_agg(t.name ORDER BY t.name) FROM model_tags t "
    "WHERE t.version_pk = v.pk), '{}'), "
    f"(SELECT count(*) FROM {LIVE_EVALS.format(column='v.pk')})::int"
)
VERSION_FROM = "model_versions v JOIN model_uploads u ON u.pk = v.upload_pk"
UPLOAD_COLUMNS = (
    "u.pk, u.ulid, u.model_pk, u.user_pk, u.state, u.files::text, u.metadata::text, u.tags, "
    f"u.make_primary, {RUN_PATH.format(column='u.run_pk')}, u.step, u.dedupe_key, "
    "extract(epoch FROM u.created_at)::float8, extract(epoch FROM u.last_activity_at)::float8, "
    "(SELECT prefix FROM models WHERE pk = u.model_pk), "
    "(SELECT p.name FROM models m JOIN projects p ON p.pk = m.project_pk WHERE m.pk = u.model_pk)"
)


class Models:
    """The model registry's reads and writes."""

    PART_SIZE: ClassVar[int] = 64 * MIB  # what clients upload in (D101)
    MAX_PARTS: ClassVar[int] = 10_000  # S3's limit
    MAX_FILES: ClassVar[int] = 10_000
    METADATA_BYTES: ClassVar[int] = 256 * 1024
    HEADER_LIMIT: ClassVar[int] = 100_000_000  # safetensors' own limit on a header
    INDEX_LIMIT: ClassVar[int] = 64 * MIB
    CHECK_AT_ONCE: ClassVar[int] = 16
    COPY_AT_ONCE: ClassVar[int] = 16
    COPY_LIMIT: ClassVar[int] = 5 * GIB  # larger objects are copied in parts
    COPY_PART: ClassVar[int] = 512 * MIB
    VERSION_PAGE: ClassVar[int] = 100
    EXPIRE_DAYS: ClassVar[int] = 7  # an upload idle this long expires (D102)
    STRAY_AFTER: ClassVar[float] = 86400.0  # folders with no upload row, removed after this
    TRASH_DAYS: ClassVar[int] = 14
    SWEEP_INTERVAL: ClassVar[float] = 600.0

    def __init__(self, store: Store) -> None:
        self.store = store
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ lifecycle

    async def load(self) -> None:
        self._spawn(self._startup())
        self._spawn(self._sweep_loop())

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()

    def _spawn(self, coro: Awaitable[Any]) -> None:
        async def run() -> None:
            await coro

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _startup(self) -> None:
        """Write the ``manifest.json`` of every version whose commit couldn't (D100). The
        buckets themselves are ensured by the Datasets' startup pass, for both kinds."""
        try:
            if written := await self.write_manifests():
                log.info("missing model manifests written", count=written)
        except Exception:
            log.exception("could not write missing model manifests")

    def _upstream(self) -> Upstream:
        return self.store.s3.upstream

    @staticmethod
    async def _call[T](call: Awaitable[T]) -> T:
        """An upstream call, its failures as ``BadGateway``."""
        try:
            return await call
        except UpstreamError as e:
            raise BadGateway(f"the S3 server refused: {e}") from None
        except httpx.HTTPError as e:
            raise BadGateway(f"the S3 server couldn't be reached: {e}") from None

    async def bucket(self, org: Org, ensure: bool = False) -> Bucket:
        """The org's flock-models; with ``ensure``, created if it has none (D97)."""
        s3 = self.store.s3
        found = await s3.managed_bucket(org, "models")
        if found is None and ensure:
            try:
                found = await s3.ensure_managed(org, "models")
            except (Conflict, BadGateway, Invalid) as e:
                log.warning(
                    "could not create a managed bucket", org=org.name, bucket=s3.MODELS, error=e
                )
                raise BadGateway(f"The {s3.MODELS} bucket couldn't be created. {e}") from None
        if found is None:
            raise NotFound(f"{s3.MODELS} doesn't exist yet")
        return found

    async def _bucket_of(self, org_pk: int) -> str | None:
        """The upstream name of the org's flock-models, if the org and its bucket are live."""
        return await self.store.db.fetchval(
            "SELECT upstream_name FROM s3_buckets b JOIN orgs o ON o.pk = b.org_pk "
            "WHERE b.org_pk = $1 AND b.managed = 'models' AND b.deleted_at IS NULL "
            "AND o.deleted_at IS NULL",
            org_pk,
        )

    async def _ensure_trash(self) -> str:
        return await self.store.datasets._ensure_trash()

    @staticmethod
    def _folder(prefix: str, ulid: str) -> str:
        """An upload's folder (D99), under its model's ``prefix`` (D134)."""
        return f"{prefix}/u/{ulid}/"

    @staticmethod
    def _trash_prefix(org_pk: int, version_pk: int) -> str:
        return f"{org_pk:05d}/models/{version_pk}/"

    # ------------------------------------------------------------------ lookups

    @staticmethod
    async def _find(
        conn: asyncpg.Connection, org: Org, name: str, scope: Scope, lock: bool = False
    ) -> Model | None:
        record = await conn.fetchrow(
            f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.org_pk = $1 AND m.name = $2 "
            "AND m.project_pk IS NOT DISTINCT FROM $3 AND m.deleted_at IS NULL"
            + (" FOR UPDATE" if lock else ""),
            org.pk,
            name,
            scope.pk,
        )
        return Model(*record) if record is not None else None

    @staticmethod
    async def _model(
        conn: asyncpg.Connection, org: Org, name: str, lock: bool = False, scope: Scope = GLOBAL
    ) -> Model:
        check_name(name)
        found = await Models._find(conn, org, name, scope, lock)
        if found is None:
            raise NotFound(f"model {display(org.name, scope.name, name)} not found")
        return found

    @staticmethod
    async def _lock_scopes(conn: asyncpg.Connection, org: Org, *scopes: Scope) -> None:
        """Hold the lock of each scope's names (D158): creating, moving and restoring models
        in a scope wait for each other, so a path never becomes a model and a folder at once."""
        for pk in sorted({-1 if s.pk is None else s.pk for s in scopes}):
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended($1::text, 0))",
                f"models:{org.pk}:{pk}",
            )

    @staticmethod
    async def _check_free(
        conn: asyncpg.Connection,
        org: Org,
        scope: Scope,
        name: str,
        skip: int | None = None,
        deleted: bool = True,
    ) -> None:
        """Raises ``Taken`` unless ``name`` is free in ``scope`` (D158): no model has it (a
        deleted one too, with ``deleted``), it isn't a folder of models, and it isn't under a
        model. ``skip`` is a model to leave out (the one moving). Take ``_lock_scopes``
        first."""
        records = await conn.fetch(
            "SELECT name, deleted_at IS NOT NULL FROM models WHERE org_pk = $1 "
            "AND project_pk IS NOT DISTINCT FROM $2 AND pk IS DISTINCT FROM $4 "
            "AND ($5 OR deleted_at IS NULL) AND (name = $3 "
            "OR left(name, length($3) + 1) = $3 || '/' OR left($3, length(name) + 1) = name || '/') "
            "ORDER BY deleted_at IS NOT NULL, length(name)",
            org.pk,
            scope.pk,
            name,
            skip,
            deleted,
        )
        for other, gone in records:
            if other == name:
                raise Taken(
                    f"A deleted model is named {name}. Delete it for good first, or pick another "
                    "name."
                    if gone
                    else f"A model named {name} exists already."
                )
        for other, gone in records:
            if other.startswith(f"{name}/"):
                raise Taken(f"{name} is a folder of models.")
            raise Taken(f"{other} is a {'deleted ' if gone else ''}model.")
        # A folder made with New folder, at the path or under it.
        if await conn.fetchval(
            "SELECT 1 FROM model_folders WHERE org_pk = $1 AND project_pk IS NOT DISTINCT FROM $2 "
            "AND (path = $3 OR left(path, length($3) + 1) = $3 || '/')",
            org.pk,
            scope.pk,
            name,
        ):
            raise Taken(f"{name} is a folder.")

    @staticmethod
    async def _version(conn: asyncpg.Connection, pk: int) -> Version:
        record = await conn.fetchrow(
            f"SELECT {VERSION_COLUMNS} FROM {VERSION_FROM} WHERE v.pk = $1", pk
        )
        assert record is not None
        return Version(*record)

    @staticmethod
    async def _version_pk(conn: asyncpg.Connection, org: Org, model: Model, ref: str | None) -> int:
        """The live version ``ref`` names: a number, a tag, or ``primary`` (also None or ``""``,
        D103)."""
        what = display(org.name, model.project, model.name)
        if ref is None or ref == "" or ref == "primary":
            if model.primary_version is None:
                raise NotFound(f"{what} has no versions")
            return model.primary_version
        if ref.isdigit():
            pk = await conn.fetchval(
                "SELECT pk FROM model_versions "
                "WHERE model_pk = $1 AND number = $2 AND deleted_at IS NULL",
                model.pk,
                int(ref) if len(ref) < 10 else -1,
            )
            if pk is None:
                raise NotFound(f"version {ref} of {what} not found")
            return pk
        pk = await conn.fetchval(
            "SELECT version_pk FROM model_tags WHERE model_pk = $1 AND name = $2", model.pk, ref
        )
        if pk is None:
            raise NotFound(f"tag {ref} of {what} not found")
        return pk

    @staticmethod
    def _info(org: Org, model: Model, version: Version) -> dict[str, Any]:
        return {
            "model": display(org.name, model.project, model.name),
            "org": org.name,
            "project": model.project,
            "name": model.name,
            "number": version.number,
            "digest": version.digest,
            "total_bytes": version.total_bytes,
            "metadata": orjson.loads(version.metadata),
            "tags": version.tags,
            "primary": version.pk == model.primary_version,
            "step": version.step,
            "run": version.run,
            "created_by": version.created_by,
            "created_at": version.created_at,
            "eval_runs": version.eval_runs,
            "bucket": "flock-models",
            "prefix": Models._folder(model.prefix, version.ulid),
        }

    async def _detail(
        self, conn: asyncpg.Connection, org: Org, model: Model, pk: int
    ) -> dict[str, Any]:
        """A version with its files and the runs that scored it (D103, D106)."""
        info = self._info(org, model, await self._version(conn, pk))
        files = await conn.fetch(
            'SELECT path, size, sha256 FROM model_files WHERE version_pk = $1 ORDER BY path COLLATE "C"',
            pk,
        )
        runs = await conn.fetch(
            f"SELECT {RUN_PATH.format(column='e.run_pk')} FROM model_version_runs e "
            "WHERE e.version_pk = $1 AND e.kind = 'eval' ORDER BY e.run_pk",
            pk,
        )
        info["files"] = [{"path": p, "size": s, "sha256": h} for p, s, h in files]
        info["evals"] = [run for (run,) in runs if run is not None]
        return info

    async def _run_pk(self, org: Org, run: str | None) -> int | None:
        """The run ``entity/project/id`` names, in this org (D106); None for any other."""
        if not run:
            return None
        entity, _, rest = run.partition("/")
        project, _, name = rest.partition("/")
        if entity != org.name or not project or not name or "/" in name:
            return None
        found = await self.store.get_run(entity, project, name)
        return found.pk if found is not None else None

    # ------------------------------------------------------------------ reading (D103)

    PAGE: ClassVar[int] = 100  # folder entries per page (D158)

    async def list_folder(
        self, org: Org, folder: str = "", scope: Scope = GLOBAL, cursor: str | None = None
    ) -> dict[str, Any]:
        """One level of a folder of models (D158): its models, then its folders with how many
        models are under each, 100 a page. ``{kind: "model"}`` when ``folder`` is a model. A
        folder other than the root with no live model under it, and not made with New folder,
        is ``NotFound``. Folders made empty count as folders with no models."""
        folder = folder.strip("/")
        if folder:
            check_name(folder)
        prefix = f"{folder}/" if folder else ""
        async with self.store.db.pool.acquire() as conn:
            if folder and await self._find(conn, org, folder, scope) is not None:
                return {"kind": "model", "name": folder, "project": scope.name}
            records = await conn.fetch(
                "SELECT m.name, m.prefix, extract(epoch FROM m.created_at)::float8, m.created_by, "
                "(SELECT count(*) FROM model_versions c WHERE c.model_pk = m.pk "
                "AND c.deleted_at IS NULL)::int, l.number, "
                "extract(epoch FROM l.created_at)::float8, p.number, p.total_bytes FROM models m "
                "LEFT JOIN LATERAL (SELECT number, created_at FROM model_versions "
                "WHERE model_pk = m.pk AND deleted_at IS NULL ORDER BY number DESC LIMIT 1) l "
                "ON true LEFT JOIN model_versions p ON p.pk = m.primary_version_pk "
                "WHERE m.org_pk = $1 AND m.project_pk IS NOT DISTINCT FROM $2 "
                "AND m.deleted_at IS NULL AND left(m.name, length($3)) = $3 "
                'ORDER BY m.name COLLATE "C"',
                org.pk,
                scope.pk,
                prefix,
            )
            made = await conn.fetch(
                "SELECT path FROM model_folders WHERE org_pk = $1 "
                "AND project_pk IS NOT DISTINCT FROM $2 AND (left(path, length($3)) = $3 "
                "OR path = $4)",
                org.pk,
                scope.pk,
                prefix,
                folder,
            )
        if folder and not records and not made:
            raise NotFound(f"folder {folder} not found")
        models: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for (
            name,
            model_prefix,
            created_at,
            created_by,
            versions,
            latest,
            updated_at,
            primary,
            size,
        ) in records:
            rest = name.removeprefix(prefix)
            if "/" in rest:
                sub = rest.partition("/")[0]
                counts[sub] = counts.get(sub, 0) + 1
                continue
            models.append(
                {
                    "name": name,
                    "model": display(org.name, scope.name, name),
                    "org": org.name,
                    "project": scope.name,
                    "prefix": f"{model_prefix}/",
                    "created_at": created_at,
                    "created_by": created_by,
                    "versions": versions,
                    "latest": latest,
                    "primary": primary,
                    "size": size,
                    "updated_at": updated_at if updated_at is not None else created_at,
                }
            )
        for (path,) in made:
            if path != folder:
                counts.setdefault(path.removeprefix(prefix).partition("/")[0], 0)
        folders = [
            {"name": sub, "path": f"{prefix}{sub}", "models": n}
            for sub, n in sorted(counts.items())
        ]
        # One sequence, folders first (as Storage and a file browser list them), paged by the last
        # entry's key: later pages only ever add models below what's shown.
        entries = [("f", f["path"], f) for f in folders] + [("m", m["name"], m) for m in models]
        start = 0
        if cursor:
            keys = [f"{kind}:{key}" for kind, key, _ in entries]
            start = keys.index(cursor) + 1 if cursor in keys else len(entries)
        page = entries[start : start + self.PAGE]
        more = start + self.PAGE < len(entries)
        return {
            "kind": "folder",
            "folder": folder,
            "project": scope.name,
            "models": [e for kind, _, e in page if kind == "m"],
            "folders": [e for kind, _, e in page if kind == "f"],
            "cursor": f"{page[-1][0]}:{page[-1][1]}" if more and page else None,
        }

    async def create_folder(
        self, org: Org, user: User, path: str, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Make an empty folder at ``path``, which stays until it's deleted, models or not.
        ``Taken`` when the path is a folder already, a model (live or deleted), or under one."""
        path = path.strip("/")
        check_name(path)
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._lock_scopes(conn, org, scope)
            await self._check_free(conn, org, scope, path)
            await conn.execute(
                "INSERT INTO model_folders (org_pk, project_pk, path, created_by) "
                "VALUES ($1, $2, $3, $4)",
                org.pk,
                scope.pk,
                path,
                user.pk,
            )
        log.info("model folder created", org=org.name, project=scope.name, path=path, user=user.pk)
        return {"path": path, "project": scope.name}

    async def delete_folder(self, org: Org, path: str, scope: Scope = GLOBAL) -> None:
        """Delete an empty folder and the empty folders in it. ``Conflict`` while a model is
        under it; ``NotFound`` when no folder was made there."""
        path = path.strip("/")
        check_name(path)
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._lock_scopes(conn, org, scope)
            if await conn.fetchval(
                "SELECT 1 FROM models WHERE org_pk = $1 AND project_pk IS NOT DISTINCT FROM $2 "
                "AND deleted_at IS NULL AND left(name, length($3) + 1) = $3 || '/'",
                org.pk,
                scope.pk,
                path,
            ):
                raise Conflict(f"{path} has models in it. Move or delete them first.")
            deleted = await conn.execute(
                "DELETE FROM model_folders WHERE org_pk = $1 "
                "AND project_pk IS NOT DISTINCT FROM $2 "
                "AND (path = $3 OR left(path, length($3) + 1) = $3 || '/')",
                org.pk,
                scope.pk,
                path,
            )
            if deleted == "DELETE 0":
                raise NotFound(f"folder {path} not found")
        log.info("model folder deleted", org=org.name, project=scope.name, path=path)

    async def move_folder(
        self,
        org: Org,
        path: str,
        to: str,
        scope: Scope = GLOBAL,
        to_scope: Scope | None = None,
    ) -> dict[str, Any]:
        """Rename or move the folder at ``path`` to ``to``, into ``to_scope`` if given (D158,
        D166): every live model under it is renamed as ``rename`` renames one, with the empty
        folders made in it, in one transaction. ``Taken`` as for a model's new path; ``Conflict``
        while an upload to one of its models is open or an import into one is running.
        ``NotFound`` when nothing is at ``path``."""
        path, to = path.strip("/"), to.strip("/")
        check_name(path)
        check_name(to)
        target = scope if to_scope is None else to_scope
        if target == scope and (to == path or to.startswith(f"{path}/")):
            raise Invalid("The new path can't be the folder or inside it.")
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._lock_scopes(conn, org, scope, target)
            inside = await conn.fetch(
                "SELECT pk, name FROM models WHERE org_pk = $1 "
                "AND project_pk IS NOT DISTINCT FROM $2 AND deleted_at IS NULL "
                "AND left(name, length($3) + 1) = $3 || '/' FOR UPDATE",
                org.pk,
                scope.pk,
                path,
            )
            made = await conn.fetch(
                "SELECT pk FROM model_folders WHERE org_pk = $1 "
                "AND project_pk IS NOT DISTINCT FROM $2 "
                "AND (path = $3 OR left(path, length($3) + 1) = $3 || '/') FOR UPDATE",
                org.pk,
                scope.pk,
                path,
            )
            if not inside and not made:
                raise NotFound(f"folder {path} not found")
            # Free of everything but the folder itself, when it moves up into its own scope.
            pks = [r["pk"] for r in inside]
            records = await conn.fetch(
                "SELECT name FROM models WHERE org_pk = $1 AND project_pk IS NOT DISTINCT FROM $2 "
                "AND NOT (pk = ANY($4)) AND (name = $3 OR left(name, length($3) + 1) = $3 || '/' "
                "OR left($3, length(name) + 1) = name || '/') ORDER BY length(name) LIMIT 1",
                org.pk,
                target.pk,
                to,
                pks,
            )
            if records:
                other = records[0]["name"]
                raise Taken(
                    f"{to} is a folder of models."
                    if other.startswith(f"{to}/")
                    else f"{other} is a model."
                )
            if await conn.fetchval(
                "SELECT 1 FROM model_folders WHERE org_pk = $1 "
                "AND project_pk IS NOT DISTINCT FROM $2 AND NOT (pk = ANY($4)) "
                "AND (path = $3 OR left(path, length($3) + 1) = $3 || '/')",
                org.pk,
                target.pk,
                to,
                [r["pk"] for r in made],
            ):
                raise Taken(f"{to} is a folder.")
            what = display(org.name, scope.name, path)
            if pks and await conn.fetchval(
                "SELECT 1 FROM model_uploads WHERE model_pk = ANY($1) AND state = 'open'", pks
            ):
                raise Conflict(f"A model in {what} has an upload open. Move it once it's done.")
            if pks and await conn.fetchval(
                "SELECT 1 FROM hf_imports WHERE org_pk = $1 AND kind = 'model' "
                "AND project_pk IS NOT DISTINCT FROM $2 AND state = 'running' "
                "AND left(dest, length($3) + 1) = $3 || '/'",
                org.pk,
                scope.pk,
                path,
            ):
                raise Conflict(f"An import into {what} is running. Move it after.")
            try:
                await conn.execute(
                    "UPDATE models SET name = $2 || substr(name, length($3) + 1), project_pk = $4 "
                    "WHERE pk = ANY($1)",
                    pks,
                    to,
                    path,
                    target.pk,
                )
                await conn.execute(
                    "UPDATE model_folders SET path = $2 || substr(path, length($3) + 1), "
                    "project_pk = $4 WHERE pk = ANY($1)",
                    [r["pk"] for r in made],
                    to,
                    path,
                    target.pk,
                )
            except Exception as e:  # asyncpg's UniqueViolationError: a deleted model's name
                if type(e).__name__ == "UniqueViolationError":
                    raise Taken(f"A model under {to} exists already.") from None
                raise
        log.info(
            "model folder moved",
            org=org.name,
            project=scope.name,
            path=path,
            to=to,
            to_project=target.name,
            count=len(pks),
        )
        return {"path": to, "project": target.name, "models": len(pks)}

    async def model_info(self, org: Org, name: str, scope: Scope = GLOBAL) -> dict[str, Any]:
        """A model: its primary version and who set it (D107), its latest and its tags."""
        async with self.store.db.pool.acquire() as conn:
            model = await self._model(conn, org, name, scope=scope)
            return await self._model_info(conn, org, model)

    async def _model_info(self, conn: asyncpg.Connection, org: Org, model: Model) -> dict[str, Any]:
        """A model's answer (``model_info``)."""
        primary = None
        if model.primary_version is not None:
            primary = await conn.fetchval(
                "SELECT number FROM model_versions WHERE pk = $1", model.primary_version
            )
        latest, count = await conn.fetchrow(
            "SELECT max(number), count(*)::int FROM model_versions "
            "WHERE model_pk = $1 AND deleted_at IS NULL",
            model.pk,
        )
        tags = await conn.fetch(
            "SELECT t.name, v.number, t.moved_by, extract(epoch FROM t.moved_at)::float8 "
            "FROM model_tags t JOIN model_versions v ON v.pk = t.version_pk "
            "WHERE t.model_pk = $1 ORDER BY t.name",
            model.pk,
        )
        return {
            "name": model.name,
            "model": display(org.name, model.project, model.name),
            "org": org.name,
            "project": model.project,
            "prefix": f"{model.prefix}/",
            "created_at": model.created_at,
            "created_by": model.created_by,
            "versions": count,
            "latest": latest,
            "primary": primary,
            "primary_set_by": model.primary_set_by,
            "primary_set_at": model.primary_set_at,
            "tags": [
                {"name": t, "version": n, "moved_by": by, "moved_at": at} for t, n, by, at in tags
            ],
        }

    async def versions(
        self,
        org: Org,
        name: str,
        before: int | None,
        checkpoints: bool = False,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """Live versions, newest first, 100 a page below ``before``; with ``checkpoints``, only
        those with a ``checkpoint-{step}`` tag (D107)."""
        async with self.store.db.pool.acquire() as conn:
            model = await self._model(conn, org, name, scope=scope)
            checkpoint = (
                "AND EXISTS (SELECT 1 FROM model_tags t WHERE t.version_pk = v.pk "
                "AND t.name ~ '^checkpoint-[0-9]+$') "
                if checkpoints
                else ""
            )
            records = await conn.fetch(
                f"SELECT {VERSION_COLUMNS} FROM {VERSION_FROM} "
                "WHERE v.model_pk = $1 AND v.deleted_at IS NULL "
                f"AND ($2::int IS NULL OR v.number < $2) {checkpoint}"
                "ORDER BY v.number DESC LIMIT $3",
                model.pk,
                before,
                self.VERSION_PAGE + 1,
            )
        found = [Version(*r) for r in records]
        page = found[: self.VERSION_PAGE]
        return {
            "versions": [self._info(org, model, v) for v in page],
            "cursor": page[-1].number if len(found) > len(page) else None,
        }

    async def version(
        self, org: Org, name: str, ref: str | None, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """The version ``ref`` names (a number, a tag, or the primary when None), with its
        files: what a download needs (D103)."""
        async with self.store.db.pool.acquire() as conn:
            model = await self._model(conn, org, name, scope=scope)
            pk = await self._version_pk(conn, org, model, ref)
            return await self._detail(conn, org, model, pk)

    # ------------------------------------------------------------------ runs (D106)

    @staticmethod
    async def link_eval(
        conn: asyncpg.Connection, org: Org, run_pk: int, config: dict[str, Any]
    ) -> None:
        """Links the run as an eval run to the version its config names, a live version of a live
        model in the run's org, when its digest is the config's ``model_digest`` (025, D182). From
        results schema 10 on the config names the model by ``model_org``, ``model_project`` and
        ``model_path``, which must agree with ``model``; before it ``model`` is
        ``flock:{org}/{name}@{number}``, a global model. Anything else, a tag or other bytes
        included, links nothing, and the run is stored as usual. A link stays when the config
        changes again."""
        fields: dict[str, Any] = {}
        for key in ("model", "model_digest", "model_org", "model_project", "model_path"):
            value = config.get(key)
            # How the wandb SDK sends config: {"value": ..., "desc": ...}.
            fields[key] = value.get("value") if isinstance(value, dict) else value
        written = fields["model"]
        ref = EVAL_MODEL.fullmatch(written) if isinstance(written, str) else None
        digest = fields["model_digest"]
        if ref is None or not isinstance(digest, str) or not SHA256.fullmatch(digest):
            return
        if all(fields[key] is None for key in ("model_org", "model_project", "model_path")):
            # Before schema 10: a global model, as `org/path`.
            owner, _, path = ref[1].partition("/")
            project = None
        else:
            owner, project, path = (
                fields["model_org"],
                fields["model_project"],
                fields["model_path"],
            )
        if owner != org.name or not isinstance(path, str):
            return
        if not isinstance(project, str | None) or ref[1] != display(owner, project, path):
            return
        # Locked, so retention can't delete the version between this check and the insert (D109).
        # A project that doesn't exist matches no model, not a global one.
        await conn.execute(
            "INSERT INTO model_version_runs (version_pk, run_pk, kind) "
            "SELECT v.pk, $5, 'eval' FROM model_versions v JOIN models m ON m.pk = v.model_pk "
            "WHERE m.org_pk = $1 AND m.name = $2 AND m.deleted_at IS NULL AND v.number = $3 "
            "AND v.digest = $4 AND v.deleted_at IS NULL AND CASE WHEN $6::text IS NULL "
            "THEN m.project_pk IS NULL ELSE m.project_pk = (SELECT pk FROM projects "
            "WHERE org_pk = $1 AND name = $6 AND deleted_at IS NULL) END "
            "FOR SHARE OF v ON CONFLICT DO NOTHING",
            org.pk,
            path,
            int(ref[2]),
            digest,
            run_pk,
            project,
        )

    async def run_versions(self, run: Run) -> dict[str, Any]:
        """The live versions ``run`` made (``made``, D108's Checkpoints section) and those it
        scored as an eval run (``scored``), each with the runs that scored it, by model name and
        number."""
        org = run.project.org
        width = len(dataclasses.fields(Model))
        found: dict[str, list[tuple[Model, Version]]] = {}
        async with self.store.db.pool.acquire() as conn:
            scored = (
                "v.pk IN (SELECT e.version_pk FROM model_version_runs e "
                "WHERE e.run_pk = $2 AND e.kind = 'eval')"
            )
            for key, which in (("made", "v.run_pk = $2"), ("scored", scored)):
                records = await conn.fetch(
                    f"SELECT {MODEL_COLUMNS}, {VERSION_COLUMNS} FROM {VERSION_FROM} "
                    "JOIN models m ON m.pk = v.model_pk "
                    "WHERE m.org_pk = $1 AND m.deleted_at IS NULL AND v.deleted_at IS NULL "
                    f"AND {which} ORDER BY m.name, v.number",
                    org.pk,
                    run.pk,
                )
                found[key] = [(Model(*r[:width]), Version(*r[width:])) for r in records]
            evals: dict[int, list[str]] = {v.pk: [] for pairs in found.values() for _, v in pairs}
            for pk, path in await conn.fetch(
                f"SELECT e.version_pk, {RUN_PATH.format(column='e.run_pk')} "
                "FROM model_version_runs e WHERE e.version_pk = ANY($1) AND e.kind = 'eval' "
                "ORDER BY e.run_pk",
                list(evals),
            ):
                if path is not None:  # a deleted run
                    evals[pk].append(path)
        return {
            key: [{**self._info(org, m, v), "evals": evals[v.pk]} for m, v in pairs]
            for key, pairs in found.items()
        }

    # ------------------------------------------------------------------ uploads (D99, D100)

    def _check_files(self, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not files:
            raise Invalid("An upload needs at least one file.")
        if len(files) > self.MAX_FILES:
            raise Invalid(f"An upload holds at most {self.MAX_FILES:,} files.")
        largest = self.PART_SIZE * self.MAX_PARTS
        seen: set[str] = set()
        for f in files:
            check_file_path(f["path"])
            if f["path"] in seen:
                raise Invalid(f"{f['path']} is declared twice.")
            seen.add(f["path"])
            if f["size"] > largest:
                raise Invalid(f"{f['path']} is larger than {largest // GIB} GiB.")
        missing = [path for path in REQUIRED if path not in seen]
        if SINGLE not in seen and INDEX not in seen:
            missing.append(f"{SINGLE} or {INDEX}")
        if missing:
            raise Invalid(f"A model needs {', '.join(missing)}.")
        return sorted(
            ({"path": f["path"], "size": f["size"]} for f in files), key=lambda f: f["path"]
        )

    async def open_upload(
        self,
        org: Org,
        name: str,
        user: User,
        files: list[dict[str, Any]],
        metadata: dict[str, Any],
        tags: list[str],
        primary: bool,
        run: str | None,
        step: int | None,
        dedupe_key: str | None,
        scope: Scope = GLOBAL,
        *,
        direct: bool = False,
    ) -> tuple[bool, dict[str, Any]]:
        """Open an upload of a new version, creating the model if it's new (D100). Returns
        ``(True, upload)``, or ``(False, version)`` when a live version has ``dedupe_key``.

        Its user's keys can write to it once this returns (D308). ``direct``: Flock writes it
        itself, straight to the S3 server, so nothing waits for the S3 service."""
        check_name(name)
        declared = self._check_files(files)
        for tag in tags:
            check_tag(tag)
        if len(set(tags)) != len(tags):
            raise Invalid("A tag is given twice.")
        encoded = orjson.dumps(metadata)
        if len(encoded) > self.METADATA_BYTES:
            raise Invalid(f"metadata is at most {self.METADATA_BYTES // 1024} KiB of JSON.")
        if not direct:
            await self.store.s3.sync.check()
        await self.bucket(org, ensure=True)
        run_pk = await self._run_pk(org, run)
        fields: dict[str, Any] = {
            "org": org.name,
            "project": scope.name,
            "model": name,
            "user": user.pk,
        }
        created = False
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            if await self._find(conn, org, name, scope) is None:
                # A new model: its path must be free in its scope (D158), and its folder is
                # under -projects/{pk}/ in a project (D161).
                await self._lock_scopes(conn, org, scope)
                if await self._find(conn, org, name, scope) is None:
                    await self._check_free(conn, org, scope, name, deleted=False)
                    try:
                        await conn.execute(
                            "INSERT INTO models (org_pk, project_pk, name, prefix, created_by, "
                            "created_at) VALUES ($1, $2, $3, $4, $5, now())",
                            org.pk,
                            scope.pk,
                            name,
                            scope.key(name),
                            user.pk,
                        )
                        created = True
                    except Exception as e:  # asyncpg's UniqueViolationError
                        # Until 0023's contract, names are also unique across the org (D170).
                        if type(e).__name__ == "UniqueViolationError":
                            raise Taken(
                                f"{name} is taken by a model elsewhere in {org.name}."
                            ) from None
                        raise
            model = await self._model(conn, org, name, lock=True, scope=scope)
            if dedupe_key is not None:
                pk = await conn.fetchval(
                    "SELECT pk FROM model_versions "
                    "WHERE model_pk = $1 AND dedupe_key = $2 AND deleted_at IS NULL",
                    model.pk,
                    dedupe_key,
                )
                if pk is not None:
                    return False, await self._detail(conn, org, model, pk)
            # A checkpoint tag that's taken would only fail at the commit, after the bytes.
            for tag in filter(is_checkpoint, tags):
                taken = await conn.fetchval(
                    "SELECT v.number FROM model_tags t JOIN model_versions v ON v.pk = t.version_pk "
                    "WHERE t.model_pk = $1 AND t.name = $2",
                    model.pk,
                    tag,
                )
                if taken is not None:
                    raise TagTaken(tag, taken, checkpoint=True)
            record = await conn.fetchrow(
                "INSERT INTO model_uploads AS u (ulid, model_pk, user_pk, state, files, metadata, "
                "tags, make_primary, run_pk, step, dedupe_key, created_at, last_activity_at) "
                "VALUES ($1, $2, $3, 'open', $4::jsonb, $5::jsonb, $6, $7, $8, $9, $10, now(), "
                f"now()) RETURNING {UPLOAD_COLUMNS}",
                new_ulid(),
                model.pk,
                user.pk,
                orjson.dumps(declared).decode(),
                encoded.decode(),
                tags,
                primary,
                run_pk,
                step,
                dedupe_key,
            )
        upload = Upload(*record)
        if created:
            log.info("model created", **fields)
        log.info(
            "model upload opened",
            **fields,
            upload=upload.ulid,
            run_pk=run_pk,
            count=len(declared),
            bytes=sum(f["size"] for f in declared),
        )
        if not direct:
            try:
                await self.store.s3.sync.confirm(org.pk, "The upload was opened")
            except BadGateway:
                # The client doesn't learn its id: it opens another when it tries again.
                await self.store.db.execute(
                    "UPDATE model_uploads SET state = 'aborted' WHERE pk = $1", upload.pk
                )
                log.warning(
                    "model upload aborted, as the S3 service can't be reached",
                    **fields,
                    upload=upload.ulid,
                )
                raise BadGateway("the S3 service can't be reached: try again in a moment") from None
        return True, self._upload_info(org, model.name, upload)

    def _upload_info(self, org: Org, name: str, upload: Upload) -> dict[str, Any]:
        return {
            "ulid": upload.ulid,
            "model": display(org.name, upload.project, name),
            "name": name,
            "org": org.name,
            "project": upload.project,
            "state": upload.state,
            "user": upload.user,
            "bucket": "flock-models",
            "prefix": self._folder(upload.prefix, upload.ulid),
            "part_size": self.PART_SIZE,
            "files": orjson.loads(upload.files),
            "metadata": orjson.loads(upload.metadata),
            "tags": upload.tags,
            "primary": upload.make_primary,
            "run": upload.run,
            "step": upload.step,
            "dedupe_key": upload.dedupe_key,
            "created_at": upload.created_at,
            "last_activity_at": upload.last_activity_at,
            "expires_at": (
                upload.last_activity_at + self.EXPIRE_DAYS * 86400
                if upload.state == "open"
                else None
            ),
        }

    async def _upload(
        self,
        conn: asyncpg.Connection,
        org: Org,
        name: str,
        ulid: str,
        lock: bool = False,
        scope: Scope = GLOBAL,
    ) -> Upload:
        check_name(name)
        record = await conn.fetchrow(
            f"SELECT {UPLOAD_COLUMNS} FROM model_uploads u JOIN models m ON m.pk = u.model_pk "
            "WHERE u.ulid = $1 AND m.org_pk = $2 AND m.name = $3 "
            "AND m.project_pk IS NOT DISTINCT FROM $4" + (" FOR UPDATE OF u" if lock else ""),
            ulid,
            org.pk,
            name,
            scope.pk,
        )
        if record is None:
            raise NotFound(f"upload {ulid} of {display(org.name, scope.name, name)} not found")
        return Upload(*record)

    async def get_upload(
        self, org: Org, name: str, ulid: str, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        async with self.store.db.pool.acquire() as conn:
            upload = await self._upload(conn, org, name, ulid, scope=scope)
            return self._upload_info(org, name, upload)

    async def uploads(
        self, org: Org, name: str, user: User, state: str, scope: Scope = GLOBAL
    ) -> list[dict[str, Any]]:
        """``user``'s uploads of the model in ``state``, oldest first."""
        check_name(name)
        if state not in STATES:
            raise Invalid(f"state is one of {', '.join(STATES)}")
        records = await self.store.db.fetch(
            f"SELECT {UPLOAD_COLUMNS} FROM model_uploads u JOIN models m ON m.pk = u.model_pk "
            "WHERE m.org_pk = $1 AND m.name = $2 AND m.deleted_at IS NULL AND u.user_pk = $3 "
            "AND u.state = $4 AND m.project_pk IS NOT DISTINCT FROM $5 ORDER BY u.pk",
            org.pk,
            name,
            user.pk,
            state,
            scope.pk,
        )
        return [self._upload_info(org, name, Upload(*r)) for r in records]

    async def commit(
        self,
        org: Org,
        name: str,
        ulid: str,
        user: User,
        hashes: dict[str, str],
        scope: Scope = GLOBAL,
        *,
        direct: bool = False,
    ) -> dict[str, Any]:
        """Make an open upload a version (D100): check its objects, their safetensors headers
        and their ``x-amz-meta-sha256``, then number it. Committing again answers the same.

        Its folder is closed to every key once this returns (D305). When the S3 service goes away
        half way, this raises ``BadGateway`` though the version is there: committing again
        answers it once the folder is closed. ``direct``: see ``open_upload``."""
        sync = self.store.s3.sync
        if not direct:
            await sync.check()
        info = await self._commit(org, name, ulid, user, hashes, scope)
        if direct:
            await sync.prompt(org.pk)
        else:
            await sync.confirm(org.pk, "The upload was committed")
        return info

    async def _commit(
        self,
        org: Org,
        name: str,
        ulid: str,
        user: User,
        hashes: dict[str, str],
        scope: Scope,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        bucket = (await self.bucket(org)).upstream_name
        for path, sha in hashes.items():
            if not SHA256.fullmatch(sha):
                raise Invalid(f"the sha256 of {path} isn't 64 lowercase hex digits")
        aborted: str | None = None
        gone = False  # the model was deleted while the upload was open
        answer: tuple[int, dict[str, Any]] | None = None
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            # Held until the version is in: commits of one upload wait for each other, and the
            # sweep doesn't expire it meanwhile.
            upload = await self._upload(conn, org, name, ulid, lock=True, scope=scope)
            if upload.state != "open":
                return await self._answered(conn, org, upload)
            if upload.user != user.pk:
                raise Forbidden("Only who opened an upload can commit it.")
            declared = orjson.loads(upload.files)
            sizes = {f["path"]: f["size"] for f in declared}
            if hashes.keys() != sizes.keys():
                unknown = sorted(hashes.keys() - sizes.keys())
                left = sorted(sizes.keys() - hashes.keys())
                said = [
                    f"{', '.join(unknown)} weren't declared." if unknown else "",
                    f"{', '.join(left)} have no sha256." if left else "",
                ]
                raise Invalid(
                    f"The commit's files aren't the declared ones. {' '.join(said)}".strip()
                )
            prefix = self._folder(upload.prefix, ulid)
            await self._check_objects(bucket, prefix, sizes)
            await self._check_weights(bucket, prefix, sizes)
            await self._check_hashes(bucket, prefix, hashes)

            model_record = await conn.fetchrow(
                f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.pk = $1 FOR UPDATE", upload.model
            )
            assert model_record is not None
            model = Model(*model_record)
            if model.deleted_at is not None:
                await conn.execute(
                    "UPDATE model_uploads SET state = 'aborted' WHERE pk = $1", upload.pk
                )
                aborted, gone = prefix, True
            else:
                answer = await self._number(conn, org, model, upload, declared, hashes)
                if answer is None:  # a live version had its dedupe key meanwhile
                    aborted = prefix
        fields = {
            "org": org.name,
            "project": scope.name,
            "model": name,
            "upload": ulid,
            "user": user.pk,
        }
        if aborted is not None:
            reason = "model deleted" if gone else "version exists"
            log.info("model upload aborted", **fields, reason=reason)
            await self._clean(bucket, aborted)
        if answer is None:
            if gone:
                what = display(org.name, scope.name, name)
                raise Conflict(f"{what} was deleted while this upload was open.")
            async with self.store.db.pool.acquire() as conn:
                upload = await self._upload(conn, org, name, ulid, scope=scope)
                return await self._answered(conn, org, upload)
        pk, info = answer
        log.info(
            "model version committed",
            **fields,
            version=info["number"],
            primary=info["primary"],
            tags=info["tags"],
            count=len(declared),
            bytes=info["total_bytes"],
            duration_ms=telemetry.since(started),
        )
        await self._write_manifest(bucket, pk)
        return info

    async def _answered(self, conn: asyncpg.Connection, org: Org, upload: Upload) -> dict[str, Any]:
        """What committing an upload that isn't open answers: its version if it was committed,
        the version with its dedupe key if one is live, else 409."""
        record = await conn.fetchrow(
            f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.pk = $1", upload.model
        )
        assert record is not None
        model = Model(*record)
        pk = None
        if upload.state == "committed":
            pk = await conn.fetchval(
                "SELECT pk FROM model_versions WHERE upload_pk = $1 AND deleted_at IS NULL",
                upload.pk,
            )
        elif upload.dedupe_key is not None:
            pk = await conn.fetchval(
                "SELECT pk FROM model_versions "
                "WHERE model_pk = $1 AND dedupe_key = $2 AND deleted_at IS NULL",
                upload.model,
                upload.dedupe_key,
            )
        if pk is None or model.deleted_at is not None:
            if upload.state == "committed":
                raise NotFound("This upload's version has been deleted.")
            raise Conflict(f"This upload is {upload.state}. Open a new one.")
        return await self._detail(conn, org, model, pk)

    async def _check_objects(self, bucket: str, prefix: str, sizes: dict[str, int]) -> None:
        """Step 1: the objects under ``prefix`` are exactly the declared files, at their sizes,
        with no multipart upload still open."""
        upstream = self._upstream()
        listed, unfinished = await self._call(
            asyncio.gather(upstream.list_all(bucket, prefix), upstream.list_uploads(bucket, prefix))
        )
        found = {o.key.removeprefix(prefix): o.size for o in listed}
        missing = sorted(sizes.keys() - found.keys())
        extra = sorted(found.keys() - sizes.keys())
        resized = sorted(p for p in sizes.keys() & found.keys() if sizes[p] != found[p])
        uploading = sorted({u.key.removeprefix(prefix) for u in unfinished})
        if missing or extra or resized or uploading:
            what = [
                f"{', '.join(paths)} {label}."
                for label, paths in (
                    ("are missing", missing),
                    ("weren't declared", extra),
                    ("don't have the declared size", resized),
                    ("are still uploading", uploading),
                )
                if paths
            ]
            raise Incomplete(
                f"The upload isn't complete. {' '.join(what)}",
                missing=missing,
                extra=extra,
                resized=resized,
                uploading=uploading,
            )

    async def _check_weights(self, bucket: str, prefix: str, sizes: dict[str, int]) -> None:
        """Step 2: each shard is safetensors, and the index names only tensors its shards
        hold (422 otherwise)."""
        upstream = self._upstream()
        shards: set[str] = {SINGLE} if SINGLE in sizes else set()
        weight_map: dict[str, str] = {}
        if INDEX in sizes:
            if sizes[INDEX] > self.INDEX_LIMIT:
                raise Invalid(f"{INDEX} is larger than {self.INDEX_LIMIT // MIB} MiB.")
            data = await self._call(upstream.get_range(bucket, prefix + INDEX, sizes[INDEX] or 1))
            try:
                index = orjson.loads(data or b"")
                weight_map = index["weight_map"]
                if not isinstance(weight_map, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in weight_map.items()
                ):
                    raise TypeError
            except orjson.JSONDecodeError, KeyError, TypeError:
                raise Invalid(f"{INDEX} has no weight_map of tensor names to files.") from None
            for shard in sorted(set(weight_map.values())):
                if shard not in sizes:
                    raise Invalid(f"{INDEX} names {shard}, which isn't in the upload.")
                shards.add(shard)
        limit = asyncio.Semaphore(self.CHECK_AT_ONCE)

        async def header(shard: str) -> set[str]:
            async with limit:
                return await self._header(bucket, prefix, shard, sizes[shard])

        ordered = sorted(shards)
        tensors = dict(zip(ordered, await asyncio.gather(*map(header, ordered)), strict=True))
        for tensor, shard in sorted(weight_map.items()):
            if tensor not in tensors[shard]:
                raise Invalid(f"{INDEX} puts {tensor} in {shard}, which doesn't hold it.")

    async def _header(self, bucket: str, prefix: str, path: str, size: int) -> set[str]:
        """The tensor names in a safetensors file's header, read with two ranged GETs."""
        upstream = self._upstream()
        refused = f"{path} isn't a safetensors file, since"
        start = await self._call(upstream.get_range(bucket, prefix + path, 8))
        if start is None or len(start) < 8:
            raise Invalid(f"{refused} it's shorter than 8 bytes.")
        length = int.from_bytes(start, "little")
        if not 2 <= length <= self.HEADER_LIMIT or 8 + length > size:
            raise Invalid(f"{refused} its header length is {length:,} bytes.")
        raw = await self._call(upstream.get_range(bucket, prefix + path, length, 8))
        try:
            header = orjson.loads(raw or b"")
            if not isinstance(header, dict):
                raise TypeError
        except orjson.JSONDecodeError, TypeError:
            raise Invalid(f"{refused} its header isn't a JSON object.") from None
        data = size - 8 - length
        names = set()
        for tensor, entry in header.items():
            if tensor == "__metadata__":
                continue
            try:
                begin, end = entry["data_offsets"]
                if not (
                    isinstance(entry["dtype"], str)
                    and isinstance(entry["shape"], list)
                    and 0 <= begin <= end <= data
                ):
                    raise ValueError
            except KeyError, TypeError, ValueError:
                raise Invalid(f"{refused} tensor {tensor} is malformed.") from None
            names.add(tensor)
        return names

    async def _check_hashes(self, bucket: str, prefix: str, hashes: dict[str, str]) -> None:
        """Step 3: each object's ``x-amz-meta-sha256`` is the sha256 committed (409)."""
        upstream = self._upstream()
        limit = asyncio.Semaphore(self.CHECK_AT_ONCE)

        async def stored(path: str) -> str | None:
            async with limit:
                response = await self._call(upstream.head(bucket, prefix + path))
            return response.headers.get("x-amz-meta-sha256") if response is not None else None

        paths = sorted(hashes)
        found = await asyncio.gather(*map(stored, paths))
        mismatched = [p for p, sha in zip(paths, found, strict=True) if sha != hashes[p]]
        if mismatched:
            raise Incomplete(
                "The sha256 committed doesn't match the object's x-amz-meta-sha256 for "
                f"{', '.join(mismatched)}.",
                mismatched=mismatched,
            )

    async def _number(
        self,
        conn: asyncpg.Connection,
        org: Org,
        model: Model,
        upload: Upload,
        declared: list[dict[str, Any]],
        hashes: dict[str, str],
    ) -> tuple[int, dict[str, Any]] | None:
        """Step 4, with the model locked: the version, its files and tags, the primary, and the
        upload committed. None (the upload aborted) if a live version has its dedupe key."""
        if upload.dedupe_key is not None:
            taken = await conn.fetchval(
                "SELECT pk FROM model_versions "
                "WHERE model_pk = $1 AND dedupe_key = $2 AND deleted_at IS NULL",
                model.pk,
                upload.dedupe_key,
            )
            if taken is not None:
                await conn.execute(
                    "UPDATE model_uploads SET state = 'aborted' WHERE pk = $1", upload.pk
                )
                return None
        moving = []
        for tag in upload.tags:
            current = await conn.fetchval(
                "SELECT v.number FROM model_tags t JOIN model_versions v ON v.pk = t.version_pk "
                "WHERE t.model_pk = $1 AND t.name = $2",
                model.pk,
                tag,
            )
            if current is not None and is_checkpoint(tag):
                raise TagTaken(tag, current, checkpoint=True)
            moving.append(tag)
        files = [{**f, "sha256": hashes[f["path"]]} for f in declared]
        number = model.last_number + 1
        await conn.execute("UPDATE models SET last_number = $2 WHERE pk = $1", model.pk, number)
        pk = await conn.fetchval(
            "INSERT INTO model_versions (model_pk, number, upload_pk, digest, total_bytes, "
            "metadata, run_pk, step, dedupe_key, created_by, created_at) "
            "SELECT $1, $2, pk, $3, $4, metadata, run_pk, step, dedupe_key, user_pk, now() "
            "FROM model_uploads WHERE pk = $5 RETURNING pk",
            model.pk,
            number,
            digest(files),
            sum(int(f["size"]) for f in files),
            upload.pk,
        )
        await conn.executemany(
            "INSERT INTO model_files (version_pk, path, size, sha256) VALUES ($1, $2, $3, $4)",
            [(pk, f["path"], f["size"], f["sha256"]) for f in files],
        )
        for tag in moving:
            await conn.execute(
                "INSERT INTO model_tags (model_pk, name, version_pk, moved_by, moved_at) "
                "VALUES ($1, $2, $3, $4, now()) ON CONFLICT (model_pk, name) DO UPDATE "
                "SET version_pk = $3, moved_by = $4, moved_at = now()",
                model.pk,
                tag,
                pk,
                upload.user,
            )
        if upload.make_primary or model.primary_version is None:
            await conn.execute(
                "UPDATE models SET primary_version_pk = $2, primary_set_by = $3, "
                "primary_set_at = now() WHERE pk = $1",
                model.pk,
                pk,
                upload.user,
            )
        await conn.execute(
            "UPDATE model_uploads SET state = 'committed', last_activity_at = now() WHERE pk = $1",
            upload.pk,
        )
        record = await conn.fetchrow(
            f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.pk = $1", model.pk
        )
        assert record is not None
        return pk, await self._detail(conn, org, Model(*record), pk)

    async def _write_manifest(self, bucket: str, pk: int) -> bool:
        """Step 5: ``manifest.json`` in the version's folder. A failure is logged, and the
        startup pass (or the sweep) writes it later: Postgres stays the record."""
        try:
            async with self.store.db.pool.acquire() as conn:
                record = await conn.fetchrow(
                    "SELECT o.name, m.name, m.prefix, v.number, v.digest, v.metadata::text, u.ulid, "
                    "(SELECT name FROM projects WHERE pk = m.project_pk) "
                    "FROM model_versions v JOIN models m ON m.pk = v.model_pk "
                    "JOIN orgs o ON o.pk = m.org_pk JOIN model_uploads u ON u.pk = v.upload_pk "
                    "WHERE v.pk = $1",
                    pk,
                )
                files = await conn.fetch(
                    "SELECT path, size, sha256 FROM model_files WHERE version_pk = $1 "
                    'ORDER BY path COLLATE "C"',
                    pk,
                )
            assert record is not None
            org, name, prefix, number, version_digest, metadata, ulid, project = record
            manifest = {
                "format": 1,
                "model": display(org, project, name),
                "number": number,
                "digest": version_digest,
                "files": [{"path": p, "size": s, "sha256": h} for p, s, h in files],
                "metadata": orjson.loads(metadata),
            }
            await self._upstream().put_object(
                bucket,
                self._folder(prefix, ulid) + MANIFEST,
                orjson.dumps(manifest, option=orjson.OPT_INDENT_2),
                "application/json",
            )
            await self.store.db.execute(
                "UPDATE model_versions SET manifest_at = now() WHERE pk = $1", pk
            )
            return True
        except Exception:
            log.warning("could not write a model version's manifest", version_pk=pk, exc_info=True)
            return False

    async def write_manifests(self) -> int:
        """Write every live version's missing ``manifest.json``; returns how many were."""
        records = await self.store.db.fetch(
            "SELECT v.pk, m.org_pk FROM model_versions v JOIN models m ON m.pk = v.model_pk "
            "WHERE v.manifest_at IS NULL AND v.deleted_at IS NULL ORDER BY v.pk"
        )
        written = 0
        for pk, org_pk in records:
            bucket = await self._bucket_of(org_pk)
            if bucket is not None and await self._write_manifest(bucket, pk):
                written += 1
        return written

    async def abort(
        self, org: Org, name: str, ulid: str, user: User, scope: Scope = GLOBAL
    ) -> None:
        """Abort an open upload (its opener, or an admin), removing what landed (D102)."""
        bucket = (await self.bucket(org)).upstream_name
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            upload = await self._upload(conn, org, name, ulid, lock=True, scope=scope)
            if upload.state == "committed":
                raise Conflict("This upload is committed: delete the version instead.")
            if upload.state != "open":
                return
            if upload.user != user.pk and self.store.accounts.role(user, org) != "admin":
                raise Forbidden("Only who opened an upload, or an admin, can abort it.")
            await conn.execute(
                "UPDATE model_uploads SET state = 'aborted' WHERE pk = $1", upload.pk
            )
        log.info(
            "model upload aborted",
            org=org.name,
            project=scope.name,
            model=name,
            upload=ulid,
            user=user.pk,
        )
        await self.store.s3.sync.prompt(org.pk)  # so nothing more lands in the folder
        try:
            await self._clean(bucket, self._folder(upload.prefix, ulid))
        except Exception:
            log.warning("could not clean up an aborted upload", upload=ulid, exc_info=True)

    async def _clean(self, bucket: str, prefix: str) -> int:
        """Abort the multipart uploads and delete the objects under ``prefix``; returns how
        many objects."""
        upstream = self._upstream()
        for upload in await self._call(upstream.list_uploads(bucket, prefix)):
            await self._call(upstream.abort_upload(bucket, upload.key, upload.upload_id))
        return await self._remove(bucket, prefix)

    async def _remove(self, bucket: str, prefix: str) -> int:
        upstream = self._upstream()
        keys = [o.key for o in await self._call(upstream.list_all(bucket, prefix))]
        for start in range(0, len(keys), DELETE_BATCH):
            await self._call(upstream.delete_keys(bucket, keys[start : start + DELETE_BATCH]))
        return len(keys)

    # ------------------------------------------------------------------ the primary and tags

    async def set_primary(
        self, org: Org, name: str, number: int, user: User, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Make version ``number`` the primary (D107), recording who and when."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            model = await self._model(conn, org, name, lock=True, scope=scope)
            pk = await self._version_pk(conn, org, model, str(number))
            previous = None
            if model.primary_version is not None and model.primary_version != pk:
                previous = await conn.fetchval(
                    "SELECT number FROM model_versions WHERE pk = $1", model.primary_version
                )
            if model.primary_version != pk:
                await conn.execute(
                    "UPDATE models SET primary_version_pk = $2, primary_set_by = $3, "
                    "primary_set_at = now() WHERE pk = $1",
                    model.pk,
                    pk,
                    user.pk,
                )
            changed = model.primary_version != pk
            model = await self._model(conn, org, name, scope=scope)
            info = {**await self._detail(conn, org, model, pk), "previous": previous}
        if changed:
            log.info(
                "primary model version set",
                org=org.name,
                project=scope.name,
                model=name,
                version=number,
                previous=previous,
                user=user.pk,
            )
        return info

    async def set_tag(
        self,
        org: Org,
        name: str,
        tag: str,
        number: int,
        move: bool,
        user: User,
        scope: Scope = GLOBAL,
    ) -> dict[str, Any]:
        """Put ``tag`` on version ``number``. A tag on another version moves only with ``move``,
        and a ``checkpoint-{step}`` tag never does (D107); otherwise ``TagTaken``."""
        check_tag(tag)
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            model = await self._model(conn, org, name, lock=True, scope=scope)
            pk = await self._version_pk(conn, org, model, str(number))
            current = await conn.fetchrow(
                "SELECT t.version_pk, v.number FROM model_tags t "
                "JOIN model_versions v ON v.pk = t.version_pk WHERE t.model_pk = $1 AND t.name = $2",
                model.pk,
                tag,
            )
            if current is not None and current[0] != pk and (not move or is_checkpoint(tag)):
                raise TagTaken(tag, current[1], checkpoint=is_checkpoint(tag))
            if current is None or current[0] != pk:
                await conn.execute(
                    "INSERT INTO model_tags (model_pk, name, version_pk, moved_by, moved_at) "
                    "VALUES ($1, $2, $3, $4, now()) ON CONFLICT (model_pk, name) DO UPDATE "
                    "SET version_pk = $3, moved_by = $4, moved_at = now()",
                    model.pk,
                    tag,
                    pk,
                    user.pk,
                )
        if current is None or current[0] != pk:
            log.info(
                "model version tagged",
                org=org.name,
                project=scope.name,
                model=name,
                version=number,
                tag=tag,
                previous=current[1] if current is not None else None,
                user=user.pk,
            )
        return {"tag": tag, "version": number}

    async def delete_tag(self, org: Org, name: str, tag: str, scope: Scope = GLOBAL) -> None:
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            model = await self._model(conn, org, name, lock=True, scope=scope)
            deleted = await conn.fetchval(
                "DELETE FROM model_tags WHERE model_pk = $1 AND name = $2 RETURNING name",
                model.pk,
                tag,
            )
        if deleted is None:
            raise NotFound(f"tag {tag} of {display(org.name, scope.name, name)} not found")
        log.info("model tag removed", org=org.name, project=scope.name, model=name, tag=tag)

    # ------------------------------------------------------------------ renaming (D134)

    async def rename(
        self,
        org: Org,
        name: str,
        to: str,
        scope: Scope = GLOBAL,
        to_scope: Scope | None = None,
    ) -> dict[str, Any]:
        """Rename a model, move it to another folder, or to another scope (D134, D166). Only the
        registry changes, so it's instant: the files stay in the model's folder (``prefix``).
        ``Taken`` if the new path is a model, live or deleted, a folder of models, or under a
        model (D158); ``Conflict`` while an upload to the model is open or an import into it is
        running, since its client holds the old name. The old name doesn't resolve after."""
        check_name(to)
        target = scope if to_scope is None else to_scope
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await self._lock_scopes(conn, org, scope, target)
            model = await self._model(conn, org, name, lock=True, scope=scope)
            if to == model.name and target == scope:
                return await self._model_info(conn, org, model)
            await self._check_free(conn, org, target, to, skip=model.pk)
            what = display(org.name, scope.name, name)
            if await conn.fetchval(
                "SELECT 1 FROM model_uploads WHERE model_pk = $1 AND state = 'open'", model.pk
            ):
                raise Conflict(
                    f"{what} has an upload open. Rename it once the upload is committed or aborted."
                )
            if await conn.fetchval(
                "SELECT 1 FROM hf_imports WHERE org_pk = $1 AND kind = 'model' AND dest = $2 "
                "AND project_pk IS NOT DISTINCT FROM $3 AND state = 'running'",
                org.pk,
                name,
                scope.pk,
            ):
                raise Conflict(f"An import into {what} is running. Rename it after.")
            # The unique indexes on live names catch a model made with ``to`` meanwhile.
            try:
                await conn.execute(
                    "UPDATE models SET name = $2, project_pk = $3 WHERE pk = $1",
                    model.pk,
                    to,
                    target.pk,
                )
            except Exception as e:  # asyncpg's UniqueViolationError
                if type(e).__name__ == "UniqueViolationError":
                    raise Taken(f"A model named {to} exists already.") from None
                raise
            moved = dataclasses.replace(model, name=to, project_pk=target.pk, project=target.name)
            info = await self._model_info(conn, org, moved)
        log.info(
            "model renamed",
            org=org.name,
            project=scope.name,
            model=name,
            to=to,
            to_project=target.name,
        )
        return info

    # ------------------------------------------------------------------ deleting (D109)

    @staticmethod
    async def _refusal(conn: asyncpg.Connection, model: Model, pk: int, what: str) -> str | None:
        """Why the version ``pk`` can't be deleted, if it can't: it's the primary, or it has a
        tag other than ``checkpoint-{step}``."""
        if pk == model.primary_version:
            return f"{what} is the primary version. Make another version primary first."
        tags = [
            t
            for (t,) in await conn.fetch(
                "SELECT name FROM model_tags WHERE version_pk = $1 ORDER BY name", pk
            )
            if not is_checkpoint(t)
        ]
        if tags:
            return f"{what} is tagged {', '.join(tags)}. Move or remove the tags first."
        return None

    @staticmethod
    async def _mark_deleted(conn: asyncpg.Connection, pk: int, user: int | None) -> None:
        """Mark a version deleted: its checkpoint tags go with it, kept for a restore."""
        tags = await conn.fetch("DELETE FROM model_tags WHERE version_pk = $1 RETURNING name", pk)
        await conn.execute(
            "UPDATE model_versions SET deleted_at = now(), deleted_by = $2, "
            "deleted_tags = $3 WHERE pk = $1",
            pk,
            user,
            sorted(t for (t,) in tags),
        )

    async def delete_version(
        self, org: Org, name: str, number: int, user: User, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Delete version ``number``: it's gone at once, and its files move to the trash in the
        background, where admins can restore it for 14 days (D109)."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            model = await self._model(conn, org, name, lock=True, scope=scope)
            pk = await self._version_pk(conn, org, model, str(number))
            if (why := await self._refusal(conn, model, pk, f"Version {number}")) is not None:
                raise Conflict(why)
            await self._mark_deleted(conn, pk, user.pk)
        fields = {"org": org.name, "project": scope.name, "model": name, "version": number}
        log.info("model version deleted", **fields, version_pk=pk, user=user.pk)

        async def move() -> None:
            with telemetry.job("move deleted models to the trash", **fields):
                await self._move_quietly(pk)

        self._spawn(move())
        entries = await self._version_entries(org, [pk])
        return entries[0]

    async def delete_model(
        self, org: Org, name: str, user: User, scope: Scope = GLOBAL
    ) -> dict[str, Any]:
        """Delete a model with every version in it (D109). Its tags and primary stay, for a
        restore; its open uploads are aborted."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            model = await self._model(conn, org, name, lock=True, scope=scope)
            await conn.execute(
                "UPDATE models SET deleted_at = now(), deleted_by = $2 WHERE pk = $1",
                model.pk,
                user.pk,
            )
            pks = await conn.fetch(
                "UPDATE model_versions SET deleted_at = now(), deleted_by = $2 "
                "WHERE model_pk = $1 AND deleted_at IS NULL RETURNING pk",
                model.pk,
                user.pk,
            )
        fields = {"org": org.name, "project": scope.name, "model": name}
        log.info("model deleted", **fields, model_pk=model.pk, count=len(pks), user=user.pk)
        # After the model's deletion commits: a commit holding an upload's lock then sees the
        # model deleted, and aborts its upload itself.
        ulids = await self.store.db.fetch(
            "UPDATE model_uploads SET state = 'aborted' WHERE model_pk = $1 AND state = 'open' "
            "RETURNING ulid",
            model.pk,
        )
        for (ulid,) in ulids:
            log.info("model upload aborted", **fields, upload=ulid, reason="model deleted")
        bucket = await self._bucket_of(org.pk)

        async def clean() -> None:
            with telemetry.job("move deleted models to the trash", **fields):
                await self.store.s3.sync.prompt(org.pk)
                for (ulid,) in ulids:
                    if bucket is not None:
                        try:
                            await self._clean(bucket, self._folder(model.prefix, ulid))
                        except Exception:
                            log.warning(
                                "could not clean up an aborted upload", upload=ulid, exc_info=True
                            )
                for (pk,) in pks:
                    await self._move_quietly(pk)

        self._spawn(clean())
        entries = await self._model_entries(org, [model.pk])
        return entries[0]

    async def _move_quietly(self, pk: int) -> None:
        try:
            await self._move_to_trash(pk)
        except Exception:
            log.warning(
                "could not move a model version to the trash, the sweep will",
                version_pk=pk,
                exc_info=True,
            )

    async def _copy_all(
        self,
        objects: list[ListedObject],
        source: str,
        source_prefix: str,
        target: str,
        target_prefix: str,
    ) -> None:
        """Copy ``objects`` server side, 16 at a time, keeping their ``x-amz-meta-*``."""
        upstream = self._upstream()
        limit = asyncio.Semaphore(self.COPY_AT_ONCE)

        async def copy(o: ListedObject) -> None:
            key = target_prefix + o.key.removeprefix(source_prefix)
            async with limit:
                if o.size <= self.COPY_LIMIT:
                    await upstream.copy_object(source, o.key, target, key)
                    return
                response = await upstream.head(source, o.key)
                metadata = {
                    header.removeprefix("x-amz-meta-"): value
                    for header, value in (response.headers.items() if response else ())
                    if header.startswith("x-amz-meta-")
                }
                await upstream.copy_large(
                    source, o.key, o.size, target, key, self.COPY_PART, metadata
                )

        await self._call(asyncio.gather(*(copy(o) for o in objects)))

    async def _move_to_trash(self, pk: int) -> bool:
        """Move a deleted version's folder to ``{org pk:05}/models/{pk}/`` of the trash bucket,
        copying everything before deleting anything, so it can be run again after a crash.
        Returns whether this call did it (False if done, or another is doing it)."""
        started = time.perf_counter()
        objects: list[ListedObject] = []
        trash = await self._ensure_trash()
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            record = await conn.fetchrow(
                "SELECT m.org_pk, m.prefix, u.ulid FROM model_versions v "
                "JOIN models m ON m.pk = v.model_pk JOIN model_uploads u ON u.pk = v.upload_pk "
                "WHERE v.pk = $1 AND v.deleted_at IS NOT NULL AND v.trashed_at IS NULL "
                "FOR UPDATE OF v SKIP LOCKED",
                pk,
            )
            if record is None:
                return False
            org_pk, prefix, ulid = record
            bucket = await self._bucket_of(org_pk)
            if bucket is not None:  # else the org's deletion purges the bucket
                source = self._folder(prefix, ulid)
                objects = await self._call(self._upstream().list_all(bucket, source))
                await self._copy_all(objects, bucket, source, trash, self._trash_prefix(org_pk, pk))
                await self._remove(bucket, source)
            await conn.execute("UPDATE model_versions SET trashed_at = now() WHERE pk = $1", pk)
        log.info(
            "model version moved to the trash",
            version_pk=pk,
            count=len(objects),
            bytes=sum(o.size for o in objects),
            duration_ms=telemetry.since(started),
        )
        return True

    # ------------------------------------------------------------------ the trash (D109)

    async def _version_entries(
        self, org: Org, pks: list[int] | None = None
    ) -> list[dict[str, Any]]:
        """Deleted versions of live models (or those of ``pks``), newest first."""
        records = await self.store.db.fetch(
            "SELECT v.pk, m.name, v.number, v.deleted_by, extract(epoch FROM v.deleted_at)::float8, "
            "v.trashed_at IS NOT NULL, v.total_bytes, v.deleted_tags, "
            "(SELECT name FROM projects WHERE pk = m.project_pk), "
            f"(SELECT count(*) FROM {LIVE_EVALS.format(column='v.pk')})::int "
            "FROM model_versions v JOIN models m ON m.pk = v.model_pk "
            "WHERE m.org_pk = $1 AND v.deleted_at IS NOT NULL "
            "AND ($2::bigint[] IS NULL OR v.pk = ANY($2)) "
            "AND ($2::bigint[] IS NOT NULL OR m.deleted_at IS NULL) "
            "ORDER BY v.deleted_at DESC, v.pk DESC",
            org.pk,
            pks,
        )
        return [
            {
                "kind": "version",
                "id": pk,
                "name": name,
                "model": display(org.name, project, name),
                "project": project,
                "number": number,
                "deleted_by": deleted_by,
                "deleted_at": deleted_at,
                "expires_at": deleted_at + self.TRASH_DAYS * 86400,
                "moved": moved,
                "bytes": size,
                "tags": tags,
                "eval_runs": evals,
            }
            for pk, name, number, deleted_by, deleted_at, moved, size, tags, project, evals in records
        ]

    async def _model_entries(self, org: Org, pks: list[int] | None = None) -> list[dict[str, Any]]:
        """Deleted models (or those of ``pks``), newest first, with the versions deleted with
        them."""
        records = await self.store.db.fetch(
            "SELECT m.pk, m.name, m.deleted_by, extract(epoch FROM m.deleted_at)::float8, "
            "count(v.pk)::int, coalesce(sum(v.total_bytes), 0)::bigint, "
            "coalesce(bool_and(v.trashed_at IS NOT NULL), true), "
            "(SELECT name FROM projects WHERE pk = m.project_pk) "
            "FROM models m LEFT JOIN model_versions v "
            "ON v.model_pk = m.pk AND v.deleted_at = m.deleted_at "
            "WHERE m.org_pk = $1 AND m.deleted_at IS NOT NULL "
            "AND ($2::bigint[] IS NULL OR m.pk = ANY($2)) "
            "GROUP BY m.pk ORDER BY m.deleted_at DESC, m.pk DESC",
            org.pk,
            pks,
        )
        return [
            {
                "kind": "model",
                "id": pk,
                "name": name,
                "model": display(org.name, project, name),
                "project": project,
                "deleted_by": deleted_by,
                "deleted_at": deleted_at,
                "expires_at": deleted_at + self.TRASH_DAYS * 86400,
                "moved": moved,
                "versions": versions,
                "bytes": size,
            }
            for pk, name, deleted_by, deleted_at, versions, size, moved, project in records
        ]

    async def trash_entries(self, org: Org, scope: Scope | None = None) -> list[dict[str, Any]]:
        """The org's deleted models and deleted versions of live models, newest first: every
        scope's (each entry says its ``project``, D168), or only ``scope``'s."""
        entries = await self._model_entries(org) + await self._version_entries(org)
        if scope is not None:
            entries = [e for e in entries if e["project"] == scope.name]
        return sorted(entries, key=lambda e: (-e["deleted_at"], e["kind"], -e["id"]))

    @staticmethod
    async def _lock_nowait(conn: asyncpg.Connection, query: str, *args: Any) -> list[Any]:
        """``query``'s rows, locked ``NOWAIT``: 409 while a move to the trash holds them."""
        try:
            return await conn.fetch(query, *args)
        except Exception as e:  # asyncpg's LockNotAvailableError
            if type(e).__name__ == "LockNotAvailableError":
                raise Conflict("This is still being moved to the trash. Try again later.") from None
            raise

    async def _restore_files(
        self, org_pk: int, bucket: str, trash: str, prefix: str, versions: list[tuple[int, str]]
    ) -> None:
        """Copy deleted versions' files from the trash back to their folders, under their
        model's ``prefix``."""
        upstream = self._upstream()
        for pk, ulid in versions:
            source = self._trash_prefix(org_pk, pk)
            objects = await self._call(upstream.list_all(trash, source))
            await self._copy_all(objects, trash, source, bucket, self._folder(prefix, ulid))

    async def _forget_trash(self, trash: str, org_pk: int, pks: Iterable[int]) -> None:
        """Remove restored versions' trash copies (the orphan pass is the fallback)."""
        for pk in pks:
            try:
                await self._remove(trash, self._trash_prefix(org_pk, pk))
            except Exception:
                log.warning(
                    "could not remove a restored version's trash", version_pk=pk, exc_info=True
                )

    async def restore_version(self, org: Org, pk: int) -> dict[str, Any]:
        """Restore a deleted version of a live model, with its number and its checkpoint tags
        that are still free (D109)."""
        started = time.perf_counter()
        bucket = (await self.bucket(org)).upstream_name
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            model_pk = await conn.fetchval(
                "SELECT m.pk FROM model_versions v JOIN models m ON m.pk = v.model_pk "
                "WHERE v.pk = $1 AND m.org_pk = $2 AND v.deleted_at IS NOT NULL",
                pk,
                org.pk,
            )
            if model_pk is None:
                raise NotFound(f"deleted model version {pk} not found")
            record = await conn.fetchrow(
                f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.pk = $1 FOR UPDATE", model_pk
            )
            assert record is not None
            model = Model(*record)
            if model.deleted_at is not None:
                what = display(org.name, model.project, model.name)
                raise Conflict(f"{what} is deleted. Restore the model instead.")
            (record,) = await self._lock_nowait(
                conn,
                "SELECT v.trashed_at IS NOT NULL, v.deleted_tags, v.dedupe_key, u.ulid "
                "FROM model_versions v JOIN model_uploads u ON u.pk = v.upload_pk WHERE v.pk = $1 "
                "FOR UPDATE OF v NOWAIT",
                pk,
            )
            moved, tags, dedupe_key, ulid = record
            if not moved:
                raise Conflict("This is still being moved to the trash. Try again later.")
            await self._restore_files(org.pk, bucket, trash, model.prefix, [(pk, ulid)])
            if dedupe_key is not None and await conn.fetchval(
                "SELECT 1 FROM model_versions WHERE model_pk = $1 AND dedupe_key = $2 "
                "AND deleted_at IS NULL",
                model.pk,
                dedupe_key,
            ):
                dedupe_key = None  # saved again since: the live one answers for it
            await conn.execute(
                "UPDATE model_versions SET deleted_at = NULL, deleted_by = NULL, "
                "trashed_at = NULL, deleted_tags = '{}', dedupe_key = $2 WHERE pk = $1",
                pk,
                dedupe_key,
            )
            await conn.executemany(
                "INSERT INTO model_tags (model_pk, name, version_pk, moved_at) "
                "VALUES ($1, $2, $3, now()) ON CONFLICT DO NOTHING",
                [(model.pk, tag, pk) for tag in tags],
            )
            info = await self._detail(conn, org, model, pk)
        log.info(
            "model version restored",
            org=org.name,
            project=model.project,
            model=model.name,
            version=info["number"],
            version_pk=pk,
            bytes=info["total_bytes"],
            duration_ms=telemetry.since(started),
        )
        await self._forget_trash(trash, org.pk, [pk])
        return info

    async def restore_model(self, org: Org, pk: int) -> dict[str, Any]:
        """Restore a deleted model with the versions deleted with it. ``Taken`` if a live
        model has its name now."""
        started = time.perf_counter()
        bucket = (await self.bucket(org)).upstream_name
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            records = await self._lock_nowait(
                conn,
                f"SELECT {MODEL_COLUMNS} FROM models m "
                "WHERE m.pk = $1 AND m.org_pk = $2 AND m.deleted_at IS NOT NULL FOR UPDATE NOWAIT",
                pk,
                org.pk,
            )
            if not records:
                raise NotFound(f"deleted model {pk} not found")
            model = Model(*records[0])
            # Back into its own scope (D168), if its path is still free there (D158).
            await self._lock_scopes(conn, org, model.scope)
            try:
                await self._check_free(
                    conn, org, model.scope, model.name, skip=model.pk, deleted=False
                )
            except Taken as e:
                if "exists already" in e.message:
                    raise Taken(f"A model named {model.name} exists now.") from None
                raise
            versions = await self._lock_nowait(
                conn,
                "SELECT v.pk, v.trashed_at IS NOT NULL, u.ulid FROM model_versions v "
                "JOIN model_uploads u ON u.pk = v.upload_pk "
                "WHERE v.model_pk = $1 AND v.deleted_at = (SELECT deleted_at FROM models "
                "WHERE pk = $1) FOR UPDATE OF v NOWAIT",
                pk,
            )
            if not all(moved for _, moved, _ in versions):
                raise Conflict("This is still being moved to the trash. Try again later.")
            restored = [(v, ulid) for v, _, ulid in versions]
            await self._restore_files(org.pk, bucket, trash, model.prefix, restored)
            await conn.execute(
                "UPDATE model_versions SET deleted_at = NULL, deleted_by = NULL, "
                "trashed_at = NULL WHERE pk = ANY($1)",
                [v for v, _ in restored],
            )
            await conn.execute(
                "UPDATE models SET deleted_at = NULL, deleted_by = NULL WHERE pk = $1", pk
            )
        log.info(
            "model restored",
            org=org.name,
            project=model.project,
            model=model.name,
            model_pk=pk,
            count=len(restored),
            duration_ms=telemetry.since(started),
        )
        await self._forget_trash(trash, org.pk, (v for v, _ in restored))
        return await self.model_info(org, model.name, model.scope)

    async def delete_version_now(self, org: Org, pk: int) -> None:
        """Remove a deleted version from the trash for good."""
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            records = await self._lock_nowait(
                conn,
                "SELECT v.trashed_at IS NOT NULL FROM model_versions v "
                "JOIN models m ON m.pk = v.model_pk "
                "WHERE v.pk = $1 AND m.org_pk = $2 AND v.deleted_at IS NOT NULL "
                "FOR UPDATE OF v NOWAIT",
                pk,
                org.pk,
            )
            if not records:
                raise NotFound(f"deleted model version {pk} not found")
            if not records[0][0]:
                raise Conflict("This is still being moved to the trash. Try again later.")
            await self._remove(trash, self._trash_prefix(org.pk, pk))
            await conn.execute("DELETE FROM model_versions WHERE pk = $1", pk)
        log.info("deleted model version removed for good", org=org.name, version_pk=pk)

    async def delete_model_now(self, org: Org, pk: int) -> None:
        """Remove a deleted model, and every deleted version of it, for good."""
        trash = await self._call(self._ensure_trash())
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            await lift_idle_timeout(conn)
            records = await self._lock_nowait(
                conn,
                "SELECT m.pk FROM models m "
                "WHERE m.pk = $1 AND m.org_pk = $2 AND m.deleted_at IS NOT NULL FOR UPDATE NOWAIT",
                pk,
                org.pk,
            )
            if not records:
                raise NotFound(f"deleted model {pk} not found")
            await self._purge_model(conn, trash, org.pk, pk)
        log.info("deleted model removed for good", org=org.name, model_pk=pk)

    async def _purge_model(
        self, conn: asyncpg.Connection, trash: str, org_pk: int, pk: int
    ) -> None:
        """With the deleted model ``pk`` locked: remove its versions' trash and its row."""
        versions = await self._lock_nowait(
            conn,
            "SELECT pk, trashed_at IS NOT NULL FROM model_versions WHERE model_pk = $1 "
            "FOR UPDATE NOWAIT",
            pk,
        )
        if not all(moved for _, moved in versions):
            raise Conflict("This is still being moved to the trash. Try again later.")
        for version, _ in versions:
            await self._remove(trash, self._trash_prefix(org_pk, version))
        await conn.execute("DELETE FROM models WHERE pk = $1", pk)

    async def purge_project(self, org_pk: int, project_pk: int) -> None:
        """A deleted project's models, for good (D167): every upload's folder (aborting what's
        open), the trash copies of their deleted versions, then the rows. Files are found
        through each model's ``prefix``, never ``-projects/{pk}/`` as a whole, since a model
        promoted out of the project keeps its folder there (D161)."""
        await self.store.db.execute(
            "UPDATE model_uploads SET state = 'aborted' WHERE state = 'open' "
            "AND model_pk IN (SELECT pk FROM models WHERE project_pk = $1)",
            project_pk,
        )
        # Nothing may land in the project's folders any more once they're emptied.
        await self.store.s3.sync.confirm(org_pk, "The project was deleted")
        bucket = await self._bucket_of(org_pk)
        trash = await self._ensure_trash()
        uploads = await self.store.db.fetch(
            "SELECT m.prefix, u.ulid FROM model_uploads u JOIN models m ON m.pk = u.model_pk "
            "WHERE m.project_pk = $1 ORDER BY u.pk",
            project_pk,
        )
        for prefix, ulid in uploads:
            if bucket is not None:
                await self._clean(bucket, self._folder(prefix, ulid))
        for (pk,) in await self.store.db.fetch(
            "SELECT v.pk FROM model_versions v JOIN models m ON m.pk = v.model_pk "
            "WHERE m.project_pk = $1 AND v.deleted_at IS NOT NULL",
            project_pk,
        ):
            await self._remove(trash, self._trash_prefix(org_pk, pk))
        deleted = await self.store.db.execute(
            "DELETE FROM models WHERE project_pk = $1", project_pk
        )
        if deleted != "DELETE 0":
            log.info(
                "deleted project's models removed for good",
                org_pk=org_pk,
                project_pk=project_pk,
                count=int(deleted.split()[-1]),
            )

    async def project_storage(self, project_pk: int) -> list[tuple[str, int]]:
        """A project's live models by name, with the bytes of their live versions."""
        rows = await self.store.db.pool.fetch(
            "SELECT m.name, coalesce(sum(v.total_bytes), 0)::bigint AS bytes "
            "FROM models m LEFT JOIN model_versions v ON v.model_pk = m.pk "
            "AND v.deleted_at IS NULL WHERE m.project_pk = $1 AND m.deleted_at IS NULL "
            "GROUP BY m.pk, m.name ORDER BY m.name",
            project_pk,
        )
        return [(r["name"], r["bytes"]) for r in rows]

    async def delete_org(self, conn: asyncpg.Connection, org: Org) -> None:
        """In the org's deletion's transaction: forget its models. Their objects go with its
        buckets, and their trash with the dataset trash's ``purge_org``."""
        await conn.execute("DELETE FROM models WHERE org_pk = $1", org.pk)

    # ------------------------------------------------------------------ the sweep (D102, D109)

    async def sweep(self) -> dict[str, int]:
        """Expire idle uploads, remove stray folders, apply retention, finish moves to the
        trash, empty it after 14 days and remove trash prefixes with no row. Rows are claimed
        with ``SKIP LOCKED``, so any number of replicas can sweep at once."""
        done = {"expired": await self._expire()}
        done["strays"] = await self._sweep_strays()
        done["retained"] = await self._retain()
        done["moved"] = await self._move_pending()
        done["purged"] = await self._purge_trash()
        done["orphans"] = await self._sweep_orphans()
        done["manifests"] = await self.write_manifests()
        return done

    async def _expire(self) -> int:
        """Uploads with no activity for 7 days become ``expired``, and what landed goes. None
        do while it can't be read when they were last written to (D305)."""
        try:
            await self._note_activity()
        except ProviderError as e:
            log.warning("idle uploads don't expire, as their activity can't be read", error=e)
            return 0
        expired = 0
        while True:
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                record = await conn.fetchrow(
                    "SELECT u.pk, u.ulid, m.prefix, m.org_pk FROM model_uploads u "
                    "JOIN models m ON m.pk = u.model_pk WHERE u.state = 'open' "
                    "AND u.last_activity_at < now() - make_interval(days => $1) "
                    "ORDER BY u.pk LIMIT 1 FOR UPDATE OF u SKIP LOCKED",
                    self.EXPIRE_DAYS,
                )
                if record is None:
                    return expired
                pk, ulid, prefix, org_pk = record
                await conn.execute("UPDATE model_uploads SET state = 'expired' WHERE pk = $1", pk)
            with telemetry.job("expire a model upload", org_pk=org_pk, upload=ulid):
                log.info("model upload expired", path=prefix)
                # So that the proxy stops taking writes first. A failure here leaves the folder
                # to the stray pass.
                await self.store.s3.sync.prompt(org_pk)
                bucket = await self._bucket_of(org_pk)
                if bucket is not None:
                    try:
                        await self._clean(bucket, self._folder(prefix, ulid))
                    except Exception:
                        log.warning("could not clean up an expired upload", exc_info=True)
            expired += 1

    async def _note_activity(self) -> None:
        """Bring ``last_activity_at`` of the open uploads up to what the S3 service saw."""
        records = await self.store.db.fetch(
            "SELECT m.org_pk, array_agg(u.ulid) FROM model_uploads u "
            "JOIN models m ON m.pk = u.model_pk WHERE u.state = 'open' GROUP BY m.org_pk"
        )
        for org_pk, ulids in records:
            used = await self.store.s3.sync.upload_usage(org_pk, ulids)
            if used:
                await self.store.db.execute(
                    "UPDATE model_uploads u SET last_activity_at = to_timestamp(used.at) "
                    "FROM unnest($1::text[], $2::float8[]) AS used (ulid, at) "
                    "WHERE u.ulid = used.ulid AND u.state = 'open' "
                    "AND u.last_activity_at < to_timestamp(used.at)",
                    list(used),
                    list(used.values()),
                )

    async def _sweep_strays(self) -> int:
        """Remove upload folders (and multipart uploads) of aborted and expired uploads, and
        those older than a day with no upload row at all; returns how many folders."""
        upstream = self._upstream()
        buckets = await self.store.db.fetch(
            "SELECT b.upstream_name, b.org_pk FROM s3_buckets b JOIN orgs o ON o.pk = b.org_pk "
            "WHERE b.managed = 'models' AND b.deleted_at IS NULL AND o.deleted_at IS NULL "
            "ORDER BY b.pk"
        )
        cutoff = time.time() - self.STRAY_AFTER
        removed = 0
        for bucket, org_pk in buckets:
            # Top-level folders, and every model's folder the registry knows: nested ones and
            # projects' (D158, D161) aren't found by listing one level.
            models = set(await self._prefixes(bucket, ""))
            models |= {
                f"{prefix}/"
                for (prefix,) in await self.store.db.fetch(
                    "SELECT DISTINCT prefix FROM models WHERE org_pk = $1", org_pk
                )
            }
            folders: list[str] = []
            for model in sorted(models):
                folders.extend(await self._prefixes(bucket, f"{model}u/"))
            unfinished = await self._call(upstream.list_uploads(bucket))
            ulids = {m[2] for f in folders if (m := UPLOAD_FOLDER.fullmatch(f))}
            ulids |= {m[2] for u in unfinished if (m := UPLOAD_FOLDER.match(u.key))}
            records = await self.store.db.fetch(
                "SELECT ulid, state FROM model_uploads WHERE ulid = ANY($1)", sorted(ulids)
            )
            states: dict[str, str] = {ulid: state for ulid, state in records}
            for upload in unfinished:
                found = UPLOAD_FOLDER.match(upload.key)
                if found is None:
                    continue
                state = states.get(found[2])
                if state == "open" or (state is None and upload.initiated > cutoff):
                    continue
                await self._call(upstream.abort_upload(bucket, upload.key, upload.upload_id))
            for folder in folders:
                found = UPLOAD_FOLDER.fullmatch(folder)
                state = states.get(found[2]) if found else None
                if found is None or state in ("open", "committed"):
                    continue
                if state is None:
                    objects = await self._call(upstream.list_all(bucket, folder))
                    if not objects or any(o.last_modified > cutoff for o in objects):
                        continue
                with telemetry.job("remove a stray upload", org_pk=org_pk, path=folder):
                    count = await self._remove(bucket, folder)
                    log.info("stray model upload removed", bucket=bucket, count=count)
                removed += 1
        return removed

    async def _retain(self) -> int:
        """Retention (D109): in orgs that set it, delete the versions older than the newest N
        untagged ones of each model (untagged: no tag but checkpoint ones, not the primary),
        unless they have eval runs that aren't deleted. They go to the trash like any deleted
        version."""
        candidates = await self.store.db.fetch(
            "SELECT c.pk, c.model_pk FROM ("
            "SELECT v.pk, v.model_pk, o.model_retention AS keep, row_number() OVER "
            "(PARTITION BY v.model_pk ORDER BY v.number DESC) AS rank FROM model_versions v "
            "JOIN models m ON m.pk = v.model_pk JOIN orgs o ON o.pk = m.org_pk "
            "WHERE o.model_retention IS NOT NULL AND o.deleted_at IS NULL "
            "AND m.deleted_at IS NULL AND v.deleted_at IS NULL "
            "AND v.pk IS DISTINCT FROM m.primary_version_pk AND NOT EXISTS (SELECT 1 FROM "
            "model_tags t WHERE t.version_pk = v.pk AND t.name !~ '^checkpoint-[0-9]+$')"
            ") c WHERE c.rank > c.keep AND NOT EXISTS "
            f"(SELECT 1 FROM {LIVE_EVALS.format(column='c.pk')}) ORDER BY c.pk"
        )
        deleted = 0
        for pk, model_pk in candidates:
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                record = await conn.fetchrow(
                    f"SELECT {MODEL_COLUMNS} FROM models m WHERE m.pk = $1 "
                    "AND m.deleted_at IS NULL FOR UPDATE",
                    model_pk,
                )
                if record is None:
                    continue
                model = Model(*record)
                # Checked again with the model locked: a tag or the primary may have moved.
                # The version is locked too, so an eval link made meanwhile is seen (D182).
                live = await conn.fetchval(
                    "SELECT 1 FROM model_versions WHERE pk = $1 AND deleted_at IS NULL FOR UPDATE",
                    pk,
                )
                evaluated = await conn.fetchval(
                    f"SELECT 1 FROM {LIVE_EVALS.format(column='$1')} LIMIT 1", pk
                )
                if not live or evaluated or await self._refusal(conn, model, pk, "it"):
                    continue
                await self._mark_deleted(conn, pk, None)
            log.info(
                "model version deleted by retention",
                org_pk=model.org,
                project=model.project,
                model=model.name,
                version_pk=pk,
            )
            deleted += 1
        return deleted

    async def _move_pending(self) -> int:
        """Finish moving deleted versions to the trash: those whose request died, and those
        retention just deleted."""
        pks = await self.store.db.fetch(
            "SELECT pk FROM model_versions WHERE deleted_at IS NOT NULL AND trashed_at IS NULL "
            "ORDER BY pk"
        )
        moved = 0
        for (pk,) in pks:
            with telemetry.job("move deleted models to the trash", version_pk=pk):
                moved += await self._move_to_trash(pk)
        return moved

    async def _purge_trash(self) -> int:
        """Remove deleted versions and models after 14 days in the trash."""
        trash = await self._ensure_trash()
        purged = 0
        while True:
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                await lift_idle_timeout(conn)
                record = await conn.fetchrow(
                    "SELECT v.pk, m.org_pk FROM model_versions v "
                    "JOIN models m ON m.pk = v.model_pk WHERE v.trashed_at IS NOT NULL "
                    "AND v.deleted_at < now() - make_interval(days => $1) "
                    "AND v.deleted_at IS DISTINCT FROM m.deleted_at "
                    "ORDER BY v.pk LIMIT 1 FOR UPDATE OF v SKIP LOCKED",
                    self.TRASH_DAYS,
                )
                if record is None:
                    break
                pk, org_pk = record
                with telemetry.job("sweep the model trash", org_pk=org_pk, version_pk=pk):
                    await self._remove(trash, self._trash_prefix(org_pk, pk))
                    await conn.execute("DELETE FROM model_versions WHERE pk = $1", pk)
            log.info("deleted model version expired", org_pk=org_pk, version_pk=pk)
            purged += 1
        skipped: list[int] = []
        while True:
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                await lift_idle_timeout(conn)
                record = await conn.fetchrow(
                    "SELECT pk, org_pk FROM models WHERE deleted_at IS NOT NULL "
                    "AND deleted_at < now() - make_interval(days => $1) AND pk <> ALL($2) "
                    "ORDER BY pk LIMIT 1 FOR UPDATE SKIP LOCKED",
                    self.TRASH_DAYS,
                    skipped,
                )
                if record is None:
                    break
                pk, org_pk = record
                try:
                    with telemetry.job("sweep the model trash", org_pk=org_pk, model_pk=pk):
                        async with conn.transaction():
                            await self._purge_model(conn, trash, org_pk, pk)
                except Conflict:  # a version is still being moved: next time
                    skipped.append(pk)
                    continue
            log.info("deleted model expired", org_pk=org_pk, model_pk=pk)
            purged += 1
        return purged

    async def _sweep_orphans(self) -> int:
        """Remove ``{org}/models/{pk}/`` prefixes of the trash whose version isn't deleted (a
        restore that didn't finish removing its copy, or no row at all) and whose objects are
        all older than a day."""
        upstream = self._upstream()
        trash = await self._ensure_trash()
        deleted = {
            pk
            for (pk,) in await self.store.db.fetch(
                "SELECT pk FROM model_versions WHERE deleted_at IS NOT NULL"
            )
        }
        cutoff = time.time() - self.STRAY_AFTER
        removed = 0
        for org_prefix in await self._prefixes(trash, ""):
            for entry in await self._prefixes(trash, f"{org_prefix}models/"):
                pk = entry.removeprefix(f"{org_prefix}models/").removesuffix("/")
                if pk.isdigit() and int(pk) in deleted:
                    continue
                objects = await self._call(upstream.list_all(trash, entry))
                if objects and all(o.last_modified <= cutoff for o in objects):
                    with telemetry.job("remove orphaned trash", path=entry):
                        count = await self._remove(trash, entry)
                        log.info("orphaned trash removed", count=count)
                    removed += 1
        return removed

    async def _prefixes(self, bucket: str, prefix: str) -> list[str]:
        """Every folder one level under ``prefix``, over all pages."""
        upstream = self._upstream()
        found: list[str] = []
        token = None
        while True:
            page = await self._call(upstream.list_objects(bucket, prefix, "/", token))
            found.extend(page.prefixes)
            token = page.cursor
            if token is None:
                return found

    async def _sweep_loop(self) -> None:
        rounds = metrics.Loop("sweep models", self.SWEEP_INTERVAL)
        while True:
            await asyncio.sleep(self.SWEEP_INTERVAL)
            started = time.perf_counter()
            try:
                done = await self.sweep()
                rounds.done()
                if any(done.values()):
                    log.info("models swept", **done, duration_ms=telemetry.since(started))
            except Exception:
                log.exception("could not sweep models")
