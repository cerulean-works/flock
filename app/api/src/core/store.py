import asyncio
import contextlib
import secrets
import string
import time
from collections.abc import AsyncGenerator, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Self

import asyncpg
import orjson
from opentelemetry.metrics import Observation

from app.api.src import metrics, telemetry
from app.api.src.core import gpus, live, values
from app.api.src.core.accounts import Accounts, User
from app.api.src.core.avatars import Avatars
from app.api.src.core.budgets import Budgets
from app.api.src.core.bus import Bus
from app.api.src.core.datasets import Datasets, Scope
from app.api.src.core.errors import BadGateway, Conflict, Discarded, Forbidden, Invalid, NotFound
from app.api.src.core.feed import Feed
from app.api.src.core.files import RunFiles
from app.api.src.core.forks import Forks
from app.api.src.core.hf_imports import HFImports
from app.api.src.core.history import History, SampledCache, Series, write_chunks
from app.api.src.core.imports import Imports
from app.api.src.core.key_provider import KeyProvider
from app.api.src.core.live import Hub
from app.api.src.core.metric_defs import parse_metric_defs
from app.api.src.core.models import Models
from app.api.src.core.names import ADJECTIVES, NOUNS
from app.api.src.core.proxy_keys import ProxyKeys
from app.api.src.core.s3 import S3
from app.api.src.db.database import Database
from app.api.src.db.instances import Instance
from app.api.src.db.migrate import Migrations, SchemaError
from app.api.src.db.s3_database import ensure_s3_database
from app.api.src.settings import Settings
from app.api.src.utils import encode_id, loads_lenient, parse_rows

log = telemetry.logger(__name__)


def _count(status: str) -> int:
    """How many rows a statement changed, from its status (``DELETE 3``)."""
    return int(status.rsplit(" ", 1)[-1])


def _runs(names: Sequence[str]) -> dict[str, Any]:
    """Fields naming the runs of one change, which may be of thousands: the first 100."""
    named = {"run": names[0]} if len(names) == 1 else {"runs": list(names[:100])}
    return {"count": len(names), **named}


def _log_state(old: str, state: str, **fields: Any) -> None:
    """Log that a run ended, or goes on after it had."""
    if state != old and state not in ACTIVE_STATES:
        log.info("run finished", state=state, **fields)
        if old in ACTIVE_STATES:  # else it was counted, as crashed for one
            # Clients can name any state.
            known = state if state in ("finished", "failed", "crashed", "killed") else "other"
            metrics.RUNS_ENDED.add(1, {"state": known})
    elif state in ACTIVE_STATES and old not in ACTIVE_STATES:
        log.info("run resumed", previous_state=old, **fields)


DEFAULT_PROJECT = "uncategorized"

# States in which a client is still logging to a run.
ACTIVE_STATES = ("running", "preempting")

# The columns ``Org.load`` reads, of ``orgs`` aliased ``o``.
ORG_COLUMNS = """
    o.pk, o.name, extract(epoch FROM o.created_at)::float8,
    extract(epoch FROM o.updated_at)::float8, o.currency, o.avatar, o.display_name,
    o.s3_ephemeral_ttl, o.s3_key_max_ttl, o.model_retention
"""
# The columns ``Project.load`` reads, of ``projects`` aliased ``p`` (and its org's).
PROJECT_COLUMNS = f"""
    p.pk, p.name, p.description, extract(epoch FROM p.created_at)::float8,
    extract(epoch FROM p.updated_at)::float8, {ORG_COLUMNS}, p.visibility, p.created_by
"""
# The columns ``Run.load`` reads, of ``runs`` aliased ``r``.
RUN_COLUMNS = """
    r.pk, r.project_pk, r.name, r.display_name, r.state,
    extract(epoch FROM r.created_at)::float8, extract(epoch FROM r.updated_at)::float8,
    extract(epoch FROM r.heartbeat_at)::float8, r.tags, r.notes, r.group_name, r.job_type,
    r.host, r.program, r.commit_hash, r.description, r.sweep, r.exitcode, r.owner_pk,
    r.gpu_type, r.gpu_count, r.gpu_type_override, r.gpu_count_override,
    r.history_line_count, r.events_line_count, r.log_line_count, r.metric_defs::text,
    (SELECT coalesce(sum(u.seconds), 0) FROM gpu_usage u WHERE u.run_pk = r.pk)
"""


@dataclass(eq=False)
class Run:
    """A run as read from the database by one request (D76): nothing keeps it up to date."""

    ACTIVE_STATES: ClassVar[frozenset[str]] = frozenset(ACTIVE_STATES)
    # Attributes stored in the run table alongside config.* and summary.* columns.
    ATTRIBUTES: ClassVar[tuple[str, ...]] = values.ATTRIBUTES

    pk: int
    project: Project
    name: str
    display_name: str | None
    state: str
    created_at: float
    updated_at: float
    heartbeat_at: float
    tags: list[str]
    notes: str | None = None
    group: str | None = None
    job_type: str | None = None
    host: str | None = None
    program: str | None = None
    commit: str | None = None
    description: str | None = None
    sweep: str | None = None
    exitcode: int | None = None
    # The user who logged the run (a user pk); runs from before accounts existed have none.
    owner: int | None = None
    # GPUs read from the wandb metadata (a None count: not known yet), and those set by hand,
    # which take precedence.
    gpu_type_detected: str | None = None
    gpu_count_detected: int | None = None
    gpu_type_override: str | None = None
    gpu_count_override: int | None = None
    history_line_count: int = 0
    events_line_count: int = 0
    log_line_count: int = 0
    # What ``wandb.define_metric`` set for plotting: step metrics and hidden metrics.
    metric_defs: list[dict[str, Any]] = field(default_factory=list)
    # Seconds the run was alive (sending heartbeats), over all its resumes: its ledger entries.
    runtime: float = 0.0

    @classmethod
    def load(cls, record: Any, project: Project, offset: int = 0) -> Self:
        """A run from ``RUN_COLUMNS`` at ``offset`` in ``record``."""
        r = record[offset : offset + 28]
        return cls(
            pk=r[0],
            project=project,
            name=r[2],
            display_name=r[3],
            state=r[4],
            created_at=r[5],
            updated_at=r[6],
            heartbeat_at=r[7],
            tags=list(r[8]),
            notes=r[9],
            group=r[10],
            job_type=r[11],
            host=r[12],
            program=r[13],
            commit=r[14],
            description=r[15],
            sweep=r[16],
            exitcode=r[17],
            owner=r[18],
            gpu_type_detected=r[19],
            gpu_count_detected=r[20],
            gpu_type_override=r[21],
            gpu_count_override=r[22],
            history_line_count=r[23],
            events_line_count=r[24],
            log_line_count=r[25],
            metric_defs=orjson.loads(r[26]) if r[26] else [],
            runtime=r[27],
        )

    @property
    def active(self) -> bool:
        return self.state in self.ACTIVE_STATES

    @property
    def entity(self) -> str:
        return self.project.entity

    @property
    def gpu_type(self) -> str | None:
        override = self.gpu_type_override
        return override if override is not None else self.gpu_type_detected

    @property
    def gpu_count(self) -> int | None:
        override = self.gpu_count_override
        return override if override is not None else self.gpu_count_detected

    @property
    def gpu_hours(self) -> float | None:
        return values.gpu_hours(self.runtime, self.gpu_count)

    @property
    def path(self) -> str:
        return f"{self.project.entity}/{self.project.name}/{self.name}"

    @property
    def graphql_id(self) -> str:
        return encode_id("Run", "v1", self.name, self.project.name, self.project.entity)

    def attributes(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in self.ATTRIBUTES}

    def lines(self, stream: str) -> int:
        """Lines received for a series stream: history rows, or system metric samples."""
        return self.history_line_count if stream == "history" else self.events_line_count


@dataclass
class ImportedRun:
    """A finished run copied from another tracker (see ``Store.import_run``).

    ``history`` and ``events`` are wandb-history.jsonl and wandb-events.jsonl lines, ``logs``
    output.log lines, and ``files`` run files by name. Times are epoch seconds.
    """

    name: str
    display_name: str | None
    state: str
    created_at: float
    heartbeat_at: float
    config: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)
    notes: str | None = None
    group: str | None = None
    job_type: str | None = None
    host: str | None = None
    program: str | None = None
    commit: str | None = None
    sweep: str | None = None
    exitcode: int | None = None
    owner: int | None = None
    history: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)


class Org:
    """An organization: the wandb entity its projects and runs are logged under, as read by
    one request.

    ``name`` is its ID: the entity in URLs, API paths and the wandb SDK, fixed at creation.
    ``display_name`` is what people see, and changes freely.
    """

    def __init__(
        self,
        pk: int,
        name: str,
        created_at: float = 0.0,
        updated_at: float = 0.0,
        currency: str = "USD",
        avatar: bytes | None = None,
        display_name: str | None = None,
        s3_ephemeral_ttl: int = 8 * 3600,
        s3_key_max_ttl: int | None = 30 * 86400,
        model_retention: int | None = None,
    ) -> None:
        self.pk = pk
        self.name = name
        self.display_name = display_name if display_name is not None else name
        self.created_at = created_at
        self.updated_at = updated_at
        self.currency = currency
        self.avatar = avatar  # the digest of its avatar image (see Avatars)
        # S3 key lifetimes in seconds (D56): of keys exchanged for a CLI token, and the longest
        # any key may live (None: no limit).
        self.s3_ephemeral_ttl = s3_ephemeral_ttl
        self.s3_key_max_ttl = s3_key_max_ttl
        # How many untagged versions of each model the sweep keeps (D109); None: all of them.
        self.model_retention = model_retention

    @classmethod
    def load(cls, record: Any, offset: int = 0) -> Self:
        """An org from ``ORG_COLUMNS`` at ``offset`` in ``record``."""
        (
            pk, name, created_at, updated_at, currency, avatar, display_name, ephemeral, max_ttl,
            retention,
        ) = record[offset : offset + 10]  # fmt: skip
        return cls(
            pk,
            name,
            created_at,
            updated_at,
            currency,
            bytes(avatar) if avatar else None,
            display_name,
            ephemeral,
            max_ttl,
            retention,
        )


class Project:
    """A project as read by one request."""

    def __init__(
        self,
        pk: int,
        org: Org,
        name: str,
        description: str | None = None,
        created_at: float = 0.0,
        updated_at: float = 0.0,
        visibility: str = "private",
        created_by: int | None = None,
    ) -> None:
        self.pk = pk
        self.org = org
        self.name = name
        self.description = description
        self.created_at = created_at
        self.updated_at = updated_at
        self.visibility = visibility  # "private" or "public" (D110)
        self.created_by = created_by  # the creator's user pk, who may change visibility (D118)

    @classmethod
    def load(cls, record: Any, offset: int = 0) -> Self:
        """A project from ``PROJECT_COLUMNS`` at ``offset`` in ``record``."""
        pk, name, description, created_at, updated_at = record[offset : offset + 5]
        org = Org.load(record, offset + 5)
        visibility, created_by = record[offset + 15 : offset + 17]
        return cls(pk, org, name, description, created_at, updated_at, visibility, created_by)

    @property
    def public(self) -> bool:
        return self.visibility == "public"

    @property
    def entity(self) -> str:
        return self.org.name

    @property
    def key(self) -> tuple[str, str]:
        return (self.entity, self.name)


class Store:
    # Upsertable run fields -> SQL column names.
    FIELD_COLUMNS: ClassVar[dict[str, str]] = {
        "display_name": "display_name",
        "notes": "notes",
        "description": "description",
        "group": "group_name",
        "job_type": "job_type",
        "host": "host",
        "program": "program",
        "commit": "commit_hash",
        "sweep": "sweep",
        "state": "state",
    }
    # A run's row, locked by a write to it (D80), with what resends, summary diffs and the
    # usage ledger need. Live runs only: a run deleted while the writer waited isn't found.
    LOCK_RUN: ClassVar[str] = """
        SELECT state, exitcode, extract(epoch FROM updated_at)::float8,
               extract(epoch FROM heartbeat_at)::float8, history_line_count, events_line_count,
               log_line_count, coalesce(gpu_type_override, gpu_type),
               coalesce(gpu_count_override, gpu_count),
               (SELECT coalesce(sum(seconds), 0) FROM gpu_usage u WHERE u.run_pk = r.pk),
               owner_pk, gpu_type, gpu_count
        FROM runs r WHERE pk = $1 AND deleted_at IS NULL FOR UPDATE
    """
    # The same for the run a wandb client names (entity, project, run).
    LOCK_NAMED_RUN: ClassVar[str] = """
        SELECT r.state, r.exitcode, extract(epoch FROM r.updated_at)::float8,
               extract(epoch FROM r.heartbeat_at)::float8, r.history_line_count,
               r.events_line_count, r.log_line_count,
               coalesce(r.gpu_type_override, r.gpu_type),
               coalesce(r.gpu_count_override, r.gpu_count),
               (SELECT coalesce(sum(seconds), 0) FROM gpu_usage u WHERE u.run_pk = r.pk),
               r.owner_pk, r.pk, r.project_pk, p.org_pk, r.events_base, r.log_base
        FROM runs r
        JOIN projects p ON p.pk = r.project_pk AND p.deleted_at IS NULL
        JOIN orgs o ON o.pk = p.org_pk AND o.deleted_at IS NULL
        WHERE o.name = $1 AND p.name = $2 AND r.name = $3 AND r.deleted_at IS NULL
        FOR UPDATE OF r
    """
    # Tables holding one row per line of a wandb file.
    LINE_TABLES: ClassVar[frozenset[str]] = frozenset({"history", "events", "logs"})
    # Plottable series streams -> the table holding their raw lines.
    STREAMS: ClassVar[dict[str, str]] = {"history": "history", "system": "events"}
    # Org pks stay below 100000 so S3 bucket names have room for them (D53).
    MAX_ORG_PK: ClassVar[int] = 99999

    # How often each API process applies the contract migrations that are due (D147).
    CONTRACT_INTERVAL: ClassVar[float] = 60.0

    def __init__(
        self,
        settings: Settings,
        migrations: Migrations | None = None,
        key_provider: KeyProvider | None = None,
    ) -> None:
        """``key_provider``: who issues S3 keys, when it isn't Flock's own S3 proxy (D309)."""
        self.settings = settings
        self.files = RunFiles(self)  # D324
        self.migrations = migrations or Migrations()
        self.db = Database(
            settings.database_url,
            max_size=settings.pool_size,
            migrations=self.migrations,
            acquire_timeout=settings.pool_acquire_timeout,
            statement_timeout=settings.statement_timeout,
        )
        # Run logging waits here before it takes a connection: a burst of writers (an outage's
        # backlog, `wandb sync`) leaves the pool's other connections to reads.
        self._writers = asyncio.Semaphore(
            max(1, min(settings.write_connections, settings.pool_size - 1))
        )
        self.instance: Instance | None = None
        self._contracts: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        # Wakes this replica's background work early: a run finished, or runs were deleted.
        self._work_wanted = asyncio.Event()
        self._worker: asyncio.Task | None = None
        self._meter: asyncio.Task | None = None
        # Runs whose compaction failed, and until when they are left out (D292).
        self._compaction_failed: dict[int, float] = {}
        # What has been logged as failing, so that it isn't again each time it's tried.
        self._unparseable: set[str] = set()  # paths of runs
        self._unpurged_projects: set[int] = set()
        self._unpurged_files = False
        self.draining = False
        self.live = Hub()
        self.sampled = SampledCache(settings.sampled_cache_mb << 20)  # D245
        self.relay = live.Relay(self.live, None)
        self.secret = b""
        # Notifications from every replica (D79): created first, as the parts below listen.
        self.bus = Bus(settings.listen_database_url or settings.database_url)
        self.bus.listen(live.CHANNEL, self.relay.receive)
        self.bus.on_reset(self.relay.reset)
        self.accounts = Accounts(self)
        self.budgets = Budgets(self)
        self.avatars = Avatars(self)
        self.feed = Feed(self)
        self.imports = Imports(self)
        self.s3 = S3(self, key_provider or ProxyKeys(settings))
        self.datasets = Datasets(self)
        self.forks = Forks(self)
        self.models = Models(self)
        self.hf_imports = HFImports(self)

    @staticmethod
    async def _prefixed(conn: asyncpg.Connection, pk: int, prefix: str) -> dict[str, Any]:
        """A run's stored columns starting with ``prefix`` (``"summary."``, ``"config."``)."""
        # Keys sort by code point: those starting with "summary." lie below "summary/".
        upper = prefix[:-1] + chr(ord(prefix[-1]) + 1)
        rows = await conn.fetch(
            "SELECT key, num, txt, obj::text FROM run_values "
            "WHERE run_pk = $1 AND key >= $2 AND key < $3",
            pk,
            prefix,
            upper,
        )
        return {key: values.decode(num, txt, obj) for key, num, txt, obj in rows}

    @staticmethod
    def _pg_text(lines: list[str]) -> list[str]:
        """Postgres text cannot hold NUL bytes, which raw console output occasionally contains."""
        return [line.replace("\x00", "") for line in lines]

    async def open(self) -> None:
        """Connect, check the schema is migrated and start listening (D83: nothing is loaded,
        so this takes the same time whatever the data)."""
        if missing := self.settings.missing():
            raise RuntimeError(f"Flock needs S3 storage (D311): set {', '.join(missing)}")
        await self.db.open(migrate=self.settings.migrate_on_startup)
        try:
            if self.settings.s3_db_password:
                await ensure_s3_database(
                    self.settings.listen_database_url or self.settings.database_url,
                    self.settings.s3_db_password,
                )
            self.instance = Instance(self.db.pool, "api", self.migrations)
            await self.instance.start()
            if await self.db.fetchval(
                "SELECT value FROM meta WHERE key = 'experiment_metric_points'"
            ):
                raise SchemaError("the experimental point layouts are gone (design 044)")
            # This release writes no points: an earlier one has to end `active` storage (D294).
            if (
                await self.db.fetchval("SELECT value FROM meta WHERE key = 'curve_storage'")
                == "active"
            ):
                raise SchemaError(
                    "TimescaleDB curve storage is still active: run `python -m "
                    "app.api.src.db.curve_migration switch` with the release before 0036 "
                    "(design 044)"
                )
            secret = await self.db.fetchval("SELECT value FROM meta WHERE key = 'upload_secret'")
            self.secret = bytes.fromhex(secret)
            self.relay.start(self.db.pool)
            await self.bus.start()
            await self.accounts.load()
            await self.imports.load()
            await self.s3.load()
            await self.datasets.load()
            await self.models.load()
            await self.hf_imports.load()
            await self.forks.load()
            self._background(self._detect_missing_gpus())
            self._worker = asyncio.get_running_loop().create_task(self._work_loop())
            if metrics.exporting:
                self._meter = asyncio.get_running_loop().create_task(self._measure_loop())
            # With migrations on startup off, the migration Job applies contracts too.
            if self.settings.migrate_on_startup:
                loop = asyncio.get_running_loop()
                self._contracts = loop.create_task(self._contract_loop())
            log.info("replica ready", listening=self.bus.listening)
        except BaseException:
            await self._stop_instance()
            await self.bus.close()
            await self.relay.close()
            await self.db.close()
            raise

    async def close(self) -> None:
        await self.forks.close()
        await self.hf_imports.close()
        await self.models.close()
        await self.datasets.close()
        await self.s3.close()
        await self.imports.close()
        for task in (self._worker, self._meter):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await self.avatars.flush()
        await self.accounts.flush()
        while self._tasks:
            tasks = list(self._tasks)
            await asyncio.gather(*tasks, return_exceptions=True)
            self._tasks.difference_update(tasks)
        await self._stop_instance()
        await self.bus.close()
        await self.relay.close()
        await self.db.close()
        log.info("replica stopped")

    async def _stop_instance(self) -> None:
        if self._contracts is not None:
            self._contracts.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._contracts
            self._contracts = None
        if self.instance is not None:
            await self.instance.close()
            self.instance = None

    async def _contract_loop(self) -> None:
        """Apply the contract migrations that are due every ``CONTRACT_INTERVAL`` (D147). The
        advisory lock lets one process apply each, and the others skip that round."""
        rounds = metrics.Loop("apply contract migrations", self.CONTRACT_INTERVAL)
        while True:
            await asyncio.sleep(self.CONTRACT_INTERVAL)
            try:
                await self.migrations.apply_contracts(
                    self.settings.database_url, self.settings.contract_delay, wait=False
                )
                rounds.done()
            except Exception:
                log.exception("applying contract migrations failed")

    @property
    def ready(self) -> bool:
        """Whether this replica should get traffic (D83): it hears every replica's writes,
        and isn't shutting down."""
        return self.bus.listening and not self.draining

    def drain(self) -> None:
        """Start shutting down (on SIGTERM): fail readiness, and end dashboard streams, which
        never finish on their own (clients reconnect to another replica and replay)."""
        if not self.draining:
            log.info("replica draining")
        self.draining = True
        self.live.close()

    def _background(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------------ lookups (D76)

    async def org(self, name: str) -> Org:
        org = await self.find_org(name)
        if org is None:
            raise NotFound(f"organization {name} not found")
        return org

    async def find_org(self, name: str) -> Org | None:
        record = await self.db.fetchrow(
            f"SELECT {ORG_COLUMNS} FROM orgs o WHERE o.name = $1 AND o.deleted_at IS NULL", name
        )
        return Org.load(record) if record is not None else None

    async def orgs(self, pks: Iterable[int] | None = None) -> list[Org]:
        """Every org (or those of ``pks``), in pk order."""
        records = await self.db.fetch(
            f"SELECT {ORG_COLUMNS} FROM orgs o WHERE o.deleted_at IS NULL "
            "AND ($1::bigint[] IS NULL OR o.pk = ANY($1)) ORDER BY o.pk",
            None if pks is None else list(pks),
        )
        return [Org.load(record) for record in records]

    async def has_public(self, org: Org) -> bool:
        """Whether ``org`` has a public project, which outsiders may see it for (D114). Public datasets don't count: they're reached by URL, not listed."""
        return await self.db.fetchval(
            "SELECT EXISTS (SELECT FROM projects WHERE org_pk = $1 AND deleted_at IS NULL "
            "AND visibility = 'public')",
            org.pk,
        )

    async def org_by_pk(self, pk: int) -> Org | None:
        found = await self.orgs([pk])
        return found[0] if found else None

    async def project(self, entity: str, name: str) -> Project | None:
        record = await self.db.fetchrow(
            f"SELECT {PROJECT_COLUMNS} FROM projects p JOIN orgs o ON o.pk = p.org_pk "
            "WHERE o.name = $1 AND p.name = $2 AND o.deleted_at IS NULL "
            "AND p.deleted_at IS NULL",
            entity,
            name,
        )
        return Project.load(record) if record is not None else None

    async def projects(self, orgs: Iterable[Org] | None = None) -> list[Project]:
        """Every project (or those of ``orgs``), by org then creation."""
        records = await self.db.fetch(
            f"SELECT {PROJECT_COLUMNS} FROM projects p JOIN orgs o ON o.pk = p.org_pk "
            "WHERE o.deleted_at IS NULL AND p.deleted_at IS NULL "
            "AND ($1::bigint[] IS NULL OR o.pk = ANY($1)) ORDER BY o.pk, p.pk",
            None if orgs is None else [org.pk for org in orgs],
        )
        return [Project.load(record) for record in records]

    async def project_infos(
        self, projects: Sequence[Project], viewer: User | None = None
    ) -> list[dict[str, Any]]:
        """What the API shows of each project, with its run and column counts, and when the
        viewer pinned it (``pinned_at``, null if they didn't)."""
        counts = {
            pk: (runs, active)
            for pk, runs, active in await self.db.fetch(
                "SELECT project_pk, count(*)::int, (count(*) FILTER (WHERE state = ANY($2)))::int "
                "FROM runs WHERE project_pk = ANY($1) AND deleted_at IS NULL GROUP BY project_pk",
                [project.pk for project in projects],
                list(ACTIVE_STATES),
            )
        }
        columns: dict[int, int] = {
            pk: count
            for pk, count in await self.db.fetch(
                """
                SELECT c.project_pk, count(*)::int FROM (
                    SELECT project_pk, key FROM (
                        SELECT project_pk, key, runs FROM project_keys
                        WHERE project_pk = ANY($1)
                        UNION ALL
                        SELECT project_pk, key, runs FROM project_key_changes
                        WHERE project_pk = ANY($1)
                    ) k GROUP BY project_pk, key HAVING sum(runs) > 0
                ) c GROUP BY c.project_pk
                """,
                [project.pk for project in projects],
            )
        }
        pins: dict[int, float] = (
            {
                pk: at
                for pk, at in await self.db.fetch(
                    "SELECT project_pk, extract(epoch FROM pinned_at)::float8 FROM project_pins "
                    "WHERE user_pk = $1 AND project_pk = ANY($2)",
                    viewer.pk,
                    [project.pk for project in projects],
                )
            }
            if viewer is not None
            else {}
        )
        out = []
        for project in projects:
            runs, active = counts.get(project.pk, (0, 0))
            out.append(
                {
                    # Names its folder in flock-datasets and flock-models, -projects/{id}/ (D160).
                    "id": project.pk,
                    "entity": project.entity,
                    "name": project.name,
                    "description": project.description,
                    "created_at": project.created_at,
                    "updated_at": project.updated_at,
                    "run_count": runs,
                    "active_run_count": active,
                    "column_count": columns.get(project.pk, 0),
                    "visibility": project.visibility,
                    "created_by": project.created_by,
                    "pinned_at": pins.get(project.pk),
                }
            )
        return out

    async def project_info(self, project: Project, viewer: User | None = None) -> dict[str, Any]:
        return (await self.project_infos([project], viewer))[0]

    async def pin_project(self, project: Project, user: User, pinned: bool) -> None:
        """Pin the project to the top of the user's sidebar, or unpin it. Pinning again keeps
        the first pin's time, so the order stays put."""
        if pinned:
            status = await self.db.execute(
                "INSERT INTO project_pins (user_pk, project_pk) VALUES ($1, $2) "
                "ON CONFLICT DO NOTHING",
                user.pk,
                project.pk,
            )
        else:
            status = await self.db.execute(
                "DELETE FROM project_pins WHERE user_pk = $1 AND project_pk = $2",
                user.pk,
                project.pk,
            )
        if _count(status):
            log.info(
                "project pin changed",
                org=project.entity,
                project=project.name,
                user=user.pk,
                pinned=pinned,
            )

    async def get_run(self, entity: str, project: str, name: str) -> Run | None:
        found = await self.project(entity, project)
        return await self.project_run(found, name) if found is not None else None

    async def project_run(self, project: Project, name: str) -> Run | None:
        return (await self.project_runs(project, [name])).get(name)

    async def project_runs(self, project: Project, names: Iterable[str]) -> dict[str, Run]:
        """The live runs of ``project`` named ``names``, by name."""
        records = await self.db.fetch(
            f"SELECT {RUN_COLUMNS} FROM runs r WHERE r.project_pk = $1 AND r.name = ANY($2) "
            "AND r.deleted_at IS NULL",
            project.pk,
            list(names),
        )
        return {record[2]: Run.load(record, project) for record in records}

    async def run_keys(
        self, runs: Sequence[Run], stream: str = "history", keys: Sequence[str] | None = None
    ) -> list[set[str]]:
        """The plottable metrics each run logged to a series stream, without wandb's
        bookkeeping (``_step``, ``_runtime``, ...), which every row carries."""
        found: dict[int, set[str]] = {run.pk: set() for run in runs}
        for run_pk, key in await self.db.fetch(
            "SELECT run_pk, key FROM run_metrics WHERE run_pk = ANY($1) AND stream = $2 "
            "AND ($3::text[] IS NULL OR key = ANY($3)) AND key NOT LIKE '\\_%'",
            list(found),
            stream,
            keys,
        ):
            found[run_pk].add(key)
        return [found[run.pk] for run in runs]

    async def versions(self, run_pks: Iterable[int]) -> dict[int, str]:
        """The version of each run's row (``xmin``) by pk. Every write to a run replaces it, those to its values and history included, so what was read of the run holds while it stays."""
        sql = "SELECT pk, xmin::text FROM runs WHERE pk = ANY($1)"
        return dict(await self.db.pool.fetch(sql, list(run_pks)))

    async def run_counts(self, project: Project) -> tuple[int, int]:
        """How many runs ``project`` has, and how many of them are active."""
        record = await self.db.fetchrow(
            "SELECT count(*)::int, (count(*) FILTER (WHERE state = ANY($2)))::int FROM runs "
            "WHERE project_pk = $1 AND deleted_at IS NULL",
            project.pk,
            list(ACTIVE_STATES),
        )
        assert record is not None
        return record[0], record[1]

    async def ordinals(self, project: Project, runs: Sequence[Run]) -> list[int]:
        """Each run's position among ``project``'s runs in creation order (from 0)."""
        found: dict[int, int] = {
            pk: ordinal
            for pk, ordinal in await self.db.fetch(
                "SELECT pk, ordinal FROM (SELECT pk, (row_number() OVER (ORDER BY created_at, pk)"
                " - 1)::int AS ordinal FROM runs WHERE project_pk = $1 AND deleted_at IS NULL) o "
                "WHERE pk = ANY($2)",
                project.pk,
                [run.pk for run in runs],
            )
        }
        return [found.get(run.pk, 0) for run in runs]

    async def active_runs(self, project: Project) -> list[str]:
        return [
            name
            for (name,) in await self.db.fetch(
                "SELECT name FROM runs WHERE project_pk = $1 AND deleted_at IS NULL "
                "AND state = ANY($2) ORDER BY created_at, pk",
                project.pk,
                list(ACTIVE_STATES),
            )
        ]

    async def read_config(self, run: Run) -> dict[str, Any]:
        raw = await self.db.fetchval("SELECT config FROM runs WHERE pk = $1", run.pk)
        return loads_lenient(raw) if raw else {}

    async def read_summary(self, run: Run) -> dict[str, Any]:
        raw = await self.db.fetchval("SELECT summary FROM runs WHERE pk = $1", run.pk)
        return loads_lenient(raw) if raw else {}

    async def tail_lines(self, table: str, run: Run, count: int) -> list[str]:
        assert table in self.LINE_TABLES
        rows = await self.db.fetch(
            f"SELECT data FROM {table} WHERE run_pk = $1 ORDER BY line DESC LIMIT $2",
            run.pk,
            count,
        )
        return [r[0] for r in reversed(rows)]

    async def read_lines(
        self, table: str, run: Run, offset: int, limit: int
    ) -> list[tuple[int, str]]:
        assert table in self.LINE_TABLES
        rows = await self.db.fetch(
            f"SELECT line, data FROM {table} WHERE run_pk = $1 AND line >= $2 "
            "ORDER BY line LIMIT $3",
            run.pk,
            offset,
            limit,
        )
        return [(r[0], r[1]) for r in rows]

    async def list_files(self, run: Run) -> list[tuple[str, int, float]]:
        rows = await self.db.fetch(
            "SELECT name, size, extract(epoch FROM updated_at)::float8 FROM run_files "
            "WHERE run_pk = $1 ORDER BY name",
            run.pk,
        )
        return [(r[0], r[1], r[2]) for r in rows]

    @staticmethod
    def file_parts(name: str) -> tuple[str, ...] | None:
        """The path components of a run file's name; None if it would leave the run's directory."""
        parts = Path(name).parts
        if not parts or Path(name).is_absolute() or any(p in ("..", "") for p in parts):
            return None
        return parts

    async def read_file(self, run: Run, name: str, max_bytes: int | None = None) -> bytes | None:
        """A run file's bytes (for small files the server reads itself). A file over
        ``max_bytes`` is ``Invalid``, refused before any of it is read."""
        if self.file_parts(name) is None:
            return None
        found = await self.files.get(run.project.org, run.pk, name)
        if found is None:
            return None
        limit = -1 if max_bytes is None else max_bytes
        too_big = Invalid(f"{name} is more than the {max_bytes} bytes read here")
        chunks, size = found
        # Counted as it arrives too: a response may not say its length.
        received, parts = 0, []
        try:
            if limit >= 0 and size > limit:
                raise too_big
            async for chunk in chunks:
                received += len(chunk)
                if limit >= 0 and received > limit:
                    raise too_big
                parts.append(chunk)
        finally:
            await chunks.aclose()
        return b"".join(parts)

    # ------------------------------------------------------------------ locks (D80)

    @staticmethod
    async def _lock_org(conn: asyncpg.Connection, org: Org, update: bool = False) -> None:
        """Lock ``org``'s row (shared: no one deletes it meanwhile; ``update``: no one else
        changes its projects meanwhile); NotFound if it was deleted."""
        mode = "UPDATE" if update else "SHARE"
        if not await conn.fetchval(
            f"SELECT true FROM orgs WHERE pk = $1 AND deleted_at IS NULL FOR {mode}", org.pk
        ):
            raise NotFound(f"organization {org.name} not found")

    @staticmethod
    async def _lock_projects(
        conn: asyncpg.Connection, projects: Sequence[Project], update: bool = False
    ) -> None:
        """Lock projects' rows in pk order, after their org's (catalog changes lock orgs, then
        projects, then runs, so they never deadlock); NotFound if one was deleted."""
        mode = "UPDATE" if update else "SHARE"
        pks = sorted({project.pk for project in projects})
        found = await conn.fetch(
            f"SELECT pk FROM projects WHERE pk = ANY($1) AND deleted_at IS NULL "
            f"ORDER BY pk FOR {mode}",
            pks,
        )
        if len(found) < len(pks):
            alive = {pk for (pk,) in found}
            gone = next(p for p in projects if p.pk not in alive)
            raise NotFound(f"project {gone.entity}/{gone.name} not found")

    # ------------------------------------------------------------------ mutations

    async def upsert_run(
        self,
        entity: str,
        project_name: str | None,
        name: str | None,
        fields: dict[str, Any],
        owner: int | None = None,
        admin: bool = True,
    ) -> tuple[Run, bool]:
        """Create or update a run. ``fields`` holds only the values the client provided.

        Recognised fields: the keys of ``FIELD_COLUMNS`` plus ``tags`` (list), ``config``
        (wandb-style config dict) and ``summary`` (dict). A new run belongs to ``owner``; an
        existing one can only be updated by its owner, unless ``admin``.
        """
        project_name = project_name or DEFAULT_PROJECT
        # Clients that don't name the run get a random 8 character id, as wandb does.
        alphabet = string.ascii_lowercase + string.digits
        name = name or "".join(secrets.choice(alphabet) for _ in range(8))
        if await self.discarding(entity, project_name, name):
            raise Discarded(project_name, name)
        while True:
            project = await self.ensure_project(entity, project_name, creator=owner)
            try:
                async with self.db.pool.acquire() as conn, conn.transaction():
                    # Shared: deleting, renaming or moving runs out of it waits for this.
                    await self._lock_projects(conn, [project])
                    pk = await self._create_run(conn, project, name, fields, owner)
                    created = pk is not None
                    states = None
                    if pk is None:
                        pk = await conn.fetchval(
                            "SELECT pk FROM runs WHERE project_pk = $1 AND name = $2 "
                            "AND deleted_at IS NULL",
                            project.pk,
                            name,
                        )
                        states = await self._update_run(
                            conn, project, pk, name, fields, owner, admin
                        )
                    if fields.get("config") is not None:
                        # An eval of a version in the registry links to it (014, D106; 025, D182).
                        await self.models.link_eval(conn, project.org, pk, fields["config"])
            except NotFound:
                continue  # deleted or renamed meanwhile: resolve the name again
            if states is None:
                log.info("run created", org=entity, project=project_name, run=name)
            else:
                _log_state(*states, org=entity, project=project_name, run=name)
            run = await self.project_run(project, name)
            if run is None:  # deleted right after
                raise NotFound(f"run {entity}/{project_name}/{name} not found")
            return run, created

    @staticmethod
    def _check_owner(path: str, run_owner: int | None, owner: int | None, admin: bool) -> None:
        if not admin and run_owner != owner:
            raise Forbidden(f"run {path} belongs to another user", [path.rsplit("/", 1)[-1]])

    async def _create_run(
        self,
        conn: asyncpg.Connection,
        project: Project,
        name: str,
        fields: dict[str, Any],
        owner: int | None = None,
    ) -> int | None:
        """Insert the run ``name``; None if the project has one (it is left alone)."""
        now = time.time()
        display_name = fields.get("display_name")
        if not display_name:
            # wandb-style "adjective-noun-N" unless the client named the run.
            count = await conn.fetchval(
                "SELECT count(*) FROM runs WHERE project_pk = $1 AND deleted_at IS NULL",
                project.pk,
            )
            display_name = f"{secrets.choice(ADJECTIVES)}-{secrets.choice(NOUNS)}-{count + 1}"
        cols = {col: fields.get(key) for key, col in self.FIELD_COLUMNS.items()}
        cols["display_name"] = display_name
        cols["state"] = fields.get("state") or "running"
        tags = [str(tag) for tag in fields.get("tags") or []]
        config = fields.get("config")
        summary = fields.get("summary")
        metric_defs = parse_metric_defs(config) if config else []
        pk = await conn.fetchval(
            """
            INSERT INTO runs (project_pk, name, display_name, state, created_at, updated_at,
                              heartbeat_at, config, summary, tags, notes, group_name,
                              job_type, host, program, commit_hash, description, sweep,
                              owner_pk, metric_defs)
            VALUES ($1, $2, $3, $4, to_timestamp($5), to_timestamp($5), to_timestamp($5),
                    $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18::jsonb)
            ON CONFLICT (project_pk, name) WHERE deleted_at IS NULL DO NOTHING
            RETURNING pk
            """,
            project.pk,
            name,
            display_name,
            cols["state"],
            now,
            orjson.dumps(config).decode() if config is not None else None,
            orjson.dumps(summary).decode() if summary is not None else None,
            tags,
            cols["notes"],
            cols["group_name"],
            cols["job_type"],
            cols["host"],
            cols["program"],
            cols["commit_hash"],
            cols["description"],
            cols["sweep"],
            owner,
            orjson.dumps(metric_defs).decode(),
        )
        if pk is None:
            return None
        columns = {
            "name": name,
            "display_name": display_name,
            "state": cols["state"],
            "created_at": now,
            "updated_at": now,
            "heartbeat_at": now,
            "tags": tags,
            "group": cols["group_name"],
            "job_type": cols["job_type"],
            "notes": cols["notes"],
            "description": cols["description"],
            "host": cols["host"],
            "program": cols["program"],
            "commit": cols["commit_hash"],
            "sweep": cols["sweep"],
            "owner": owner,
            **(values.config_columns(config) if config else {}),
            **(values.summary_columns(summary) if summary else {}),
        }
        await values.write(conn, project.pk, [(pk, values.diff({}, columns))])
        created = {"run": name, "display_name": display_name, "state": cols["state"]}
        await live.publish(conn, [live.event_message(project.pk, None, "created", created)])
        return pk

    async def _update_run(
        self,
        conn: asyncpg.Connection,
        project: Project,
        pk: int,
        name: str,
        fields: dict[str, Any],
        owner: int | None,
        admin: bool,
    ) -> tuple[str, str]:
        """Update the run ``pk``; returns its state before and after."""
        now = time.time()
        sets: dict[str, Any] = {}
        for key, col in self.FIELD_COLUMNS.items():
            if fields.get(key) is not None:
                sets[col] = fields[key]
        tags = fields.get("tags")
        if tags is not None:
            tags = [str(tag) for tag in tags]
            sets["tags"] = tags
        config = fields.get("config")
        summary = fields.get("summary")
        if config is not None:
            sets["config"] = orjson.dumps(config).decode()
        if summary is not None:
            sets["summary"] = orjson.dumps(summary).decode()
        defs = parse_metric_defs(config) if config is not None else None
        if defs is not None:
            sets["metric_defs"] = orjson.dumps(defs).decode()
        assignments = ", ".join(f"{col} = ${i}" for i, col in enumerate(sets, start=3))
        attributes: dict[str, Any] = {"updated_at": now}
        for key in self.FIELD_COLUMNS:
            if fields.get(key) is not None:
                attributes[key] = fields[key]
        if tags is not None:
            attributes["tags"] = tags
        old = await conn.fetchrow(
            "SELECT display_name, notes, description, group_name, job_type, host, program, "
            "commit_hash, sweep, state, tags, extract(epoch FROM updated_at)::float8, "
            "history_line_count, metric_defs::text, owner_pk FROM runs WHERE pk = $1 FOR UPDATE",
            pk,
        )
        assert old is not None
        self._check_owner(f"{project.entity}/{project.name}/{name}", old[14], owner, admin)
        # A run that finishes has its tail sealed (D292), even with no new chunks.
        finishing = old[9] in ACTIVE_STATES and sets.get("state", old[9]) not in ACTIVE_STATES
        await conn.execute(
            f"UPDATE runs SET updated_at = to_timestamp($2){', ' if sets else ''}"
            f"{assignments}{', uncompacted = uncompacted + 1' if finishing else ''} "
            "WHERE pk = $1",
            pk,
            now,
            *sets.values(),
        )
        before = dict(zip((*self.FIELD_COLUMNS, "tags", "updated_at"), old, strict=False))
        before["tags"] = list(before["tags"])
        changes = values.diff(before, attributes, keys=attributes)
        if config is not None:
            previous = await self._prefixed(conn, pk, "config.")
            values.diff(previous, values.config_columns(config), into=changes)
        if summary is not None:
            previous = await self._prefixed(conn, pk, "summary.")
            values.diff(previous, values.summary_columns(summary), into=changes)
        await values.write(conn, project.pk, [(pk, changes)])
        state = attributes.get("state", old[9])
        data: dict[str, Any] = {"run": name, "state": state, "lines": old[12], "updated_at": now}
        summary_changed = {
            key: value for key, value in changes.values.items() if key.startswith("summary.")
        }
        if summary_changed:
            data["summary"] = summary_changed
        if defs is not None and defs != orjson.loads(old[13] or "[]"):
            data["metric_defs"] = defs
        await live.publish(conn, [live.event_message(project.pk, name, "run", data)])
        if old[9] in ACTIVE_STATES and state not in ACTIVE_STATES:
            self._work_wanted.set()  # compact its chunks
        return old[9], state

    @contextlib.asynccontextmanager
    async def _write_slot(self) -> AsyncGenerator[None]:
        """One of the connections run logging may use at once."""
        started = time.perf_counter()
        async with self._writers:
            metrics.WRITE_WAIT.record(time.perf_counter() - started)
            yield

    async def file_stream(
        self,
        entity: str,
        project_name: str,
        name: str,
        payload: dict[str, Any],
        owner: int | None = None,
        admin: bool = True,
    ) -> None:
        """Apply one wandb ``file_stream`` request (from ``owner``, see ``upsert_run``)."""
        path = f"{entity}/{project_name}/{name}"
        files = payload.get("files") or {}
        history = files.get("wandb-history.jsonl")
        summary = files.get("wandb-summary.json")
        events = files.get("wandb-events.jsonl")
        output = files.get("output.log")

        if payload.get("complete"):
            exitcode = payload.get("exitcode")
            exitcode = int(exitcode) if exitcode is not None else 0
            state = "finished" if exitcode == 0 else "failed"
        else:
            exitcode = None
            state = "preempting" if payload.get("preempting") else "running"

        # Each wandb file arrives as {"offset": first line number, "content": [lines]}.
        chunks = []
        for item in (history, events, output):
            content = (item or {}).get("content") or []
            chunks.append((int((item or {}).get("offset") or 0), [str(c) for c in content]))
        (h_off, h_lines), (e_off, e_lines), (o_off, o_lines) = chunks
        summary_raw = None
        summary_data = None
        if summary and summary.get("content"):
            summary_raw = summary["content"][-1]
            try:
                if isinstance(summary_raw, (str, bytes)):
                    summary_data = loads_lenient(summary_raw)
                else:
                    summary_data = summary_raw
                    summary_raw = orjson.dumps(summary_raw).decode()
            except ValueError:
                summary_data = None
            if not isinstance(summary_data, dict):
                if path not in self._unparseable:
                    self._unparseable.add(path)
                    log.warning(
                        "dropping a run's unparseable summaries",
                        org=entity,
                        project=project_name,
                        run=name,
                    )
                summary_raw = summary_data = None
            elif isinstance(summary_raw, bytes):
                summary_raw = summary_raw.decode()
        now = time.time()

        async with self._write_slot(), self.db.pool.acquire() as conn, conn.transaction():
            # Only UpsertBucket creates runs: a client still logging to a deleted run must not
            # bring back a partial copy of it.
            locked = await conn.fetchrow(self.LOCK_NAMED_RUN, entity, project_name, name)
            if locked is None:
                if await self.discarding(entity, project_name, name):
                    log.debug(
                        "deleted run's lines dropped", org=entity, project=project_name, run=name
                    )
                    return
                raise NotFound(f"run {path} not found")
            old_state, old_exitcode, old_updated, old_heartbeat, *counts = locked[:7]
            gpu_type, gpu_count, runtime, run_owner, pk, project_pk, org_pk = locked[7:14]
            events_base, log_base = locked[14:]
            self._check_owner(path, run_owner, owner, admin)
            old_history, old_events, old_logs = counts
            # A client that rewound the run numbers these from 0 again (see rewind_run).
            e_off += events_base
            o_off += log_base
            history_count = max(old_history, h_off + len(h_lines))
            events_count = max(old_events, e_off + len(e_lines))
            log_count = max(old_logs, o_off + len(o_lines))
            # Clients resend lines they couldn't confirm: only lines past those stored become
            # points, so chunks never overlap (D78). Each metric's are one chunk per stream.
            fresh: dict[str, int] = {}
            chunk_rows = []
            for stream, offset, lines, stored in (
                ("history", h_off, h_lines, old_history),
                ("system", e_off, e_lines, old_events),
            ):
                new_from = max(offset, stored)
                if new_from < offset + len(lines):
                    with telemetry.span("parse logged lines", stream=stream, count=len(lines)):
                        hist = History()
                        hist.append_rows(new_from, parse_rows(lines[new_from - offset :]))
                        if hist.series:
                            fresh[stream] = new_from
                            chunk_rows.extend(
                                (stream, key, new_from, s.n, s.encode(new_from))
                                for key, s in hist.series.items()
                            )
            accrued = self.budgets.accrual(old_heartbeat, now)
            previous = (
                await self._prefixed(conn, pk, "summary.") if summary_data is not None else {}
            )
            # The request's lines, ledger and chunks in one statement, so one round trip.
            # Lines are upserted because clients resend chunks they could not confirm.
            await conn.execute(
                """
                WITH history_lines AS (
                    INSERT INTO history (run_pk, line, data)
                    SELECT $1, line, data FROM unnest($2::int[], $3::text[]) AS t(line, data)
                    ON CONFLICT (run_pk, line) DO UPDATE SET data = excluded.data
                ), event_lines AS (
                    INSERT INTO events (run_pk, line, data)
                    SELECT $1, line, data FROM unnest($4::int[], $5::text[]) AS t(line, data)
                    ON CONFLICT (run_pk, line) DO UPDATE SET data = excluded.data
                ), log_lines AS (
                    INSERT INTO logs (run_pk, line, data)
                    SELECT $1, line, data FROM unnest($6::int[], $7::text[]) AS t(line, data)
                    ON CONFLICT (run_pk, line) DO UPDATE SET data = excluded.data
                ), usage AS (
                    INSERT INTO gpu_usage (org_pk, project_pk, run_pk, run_name, month,
                                           seconds, gpu_type, gpu_count)
                    SELECT $15::bigint, $16::bigint, $1, $17::text, month, seconds,
                           $18::text, $19::int
                    FROM unnest($20::date[], $21::float8[]) AS t(month, seconds)
                    ON CONFLICT (run_pk, month)
                    DO UPDATE SET seconds = gpu_usage.seconds + excluded.seconds
                ), chunks AS (
                    INSERT INTO series_chunks (run_pk, stream, key, first_line, n, data)
                    SELECT $1, stream, key, first_line, n, data
                    FROM unnest($22::text[], $23::text[], $24::int[], $25::int[],
                                $26::bytea[]) AS t(stream, key, first_line, n, data)
                ), metrics AS (
                    INSERT INTO run_metrics (run_pk, stream, key)
                    SELECT $1, stream, key FROM unnest($22::text[], $23::text[]) AS t(stream, key)
                    ON CONFLICT DO NOTHING
                )
                UPDATE runs
                SET state = $8, exitcode = $9, updated_at = to_timestamp($10),
                    heartbeat_at = to_timestamp($10), summary = COALESCE($11, summary),
                    history_line_count = $12, events_line_count = $13,
                    log_line_count = $14, uncompacted = uncompacted + $27
                WHERE pk = $1
                """,
                pk,
                list(range(h_off, h_off + len(h_lines))),
                self._pg_text(h_lines),
                list(range(e_off, e_off + len(e_lines))),
                self._pg_text(e_lines),
                list(range(o_off, o_off + len(o_lines))),
                self._pg_text(o_lines),
                state,
                exitcode,
                now,
                summary_raw.replace("\x00", "") if summary_raw else None,
                history_count,
                events_count,
                log_count,
                org_pk,
                project_pk,
                name,
                gpu_type,
                gpu_count,
                [month for month, _ in accrued],
                [seconds for _, seconds in accrued],
                *([row[i] for row in chunk_rows] for i in range(5)),
                # A run that finishes has its tail sealed (D292), even with no new chunks.
                1
                if chunk_rows or (old_state in ACTIVE_STATES and state not in ACTIVE_STATES)
                else 0,
            )
            accrued_seconds = sum(seconds for _, seconds in accrued)
            changes = values.diff(
                {
                    "state": old_state,
                    "exitcode": old_exitcode,
                    "updated_at": old_updated,
                    "heartbeat_at": old_heartbeat,
                    "gpu_hours": values.gpu_hours(runtime, gpu_count),
                },
                {
                    "state": state,
                    "exitcode": exitcode,
                    "updated_at": now,
                    "heartbeat_at": now,
                    "gpu_hours": values.gpu_hours(runtime + accrued_seconds, gpu_count),
                },
            )
            if summary_data is not None:
                values.diff(previous, values.summary_columns(summary_data), into=changes)
            await values.write(conn, project_pk, [(pk, changes)])
            # Every replica's dashboards hear of it (D79): new points as line ranges, which
            # replicas with watchers read back, and the run's new state and summary.
            ends = {"history": history_count, "system": events_count}
            messages = [
                live.points_message(project_pk, pk, name, stream, start, ends[stream])
                for stream, start in fresh.items()
            ]
            summary_changed = {
                key: value for key, value in changes.values.items() if key.startswith("summary.")
            }
            if summary_changed or state != old_state:
                data: dict[str, Any] = {
                    "run": name,
                    "state": state,
                    "lines": history_count,
                    "updated_at": now,
                }
                if summary_changed:
                    data["summary"] = summary_changed
                messages.append(live.event_message(project_pk, name, "run", data))
            await live.publish(conn, messages)
        for stream, new in (
            ("history", history_count - old_history),
            ("system", events_count - old_events),
            ("console", log_count - old_logs),
        ):
            if new:
                metrics.INGESTED_LINES.add(new, {"stream": stream})
        if state not in ACTIVE_STATES:
            self._unparseable.discard(path)
            if old_state in ACTIVE_STATES:
                self._work_wanted.set()  # compact its chunks
        _log_state(old_state, state, org=entity, project=project_name, run=name, exit_code=exitcode)

    async def rewind_run(
        self,
        entity: str,
        project_name: str,
        name: str,
        step: float,
        owner: int | None = None,
        admin: bool = True,
    ) -> Run | None:
        """Rewind a run to its history row ``step`` (wandb's ``resume_from``): drop the
        history lines logged after it, which the client logs again. None if there's no such run.

        Line numbers aren't reused: the client goes on after the run's line count, one past it
        if lines were dropped, so samples kept at a line count (D245, D246) never match the
        rewound curves. Curves are plotted against ``_step``, so the gap doesn't show. The
        client numbers its system metric and console lines from 0 again; they go after those
        stored, until a client resumes the run from its line counts.
        """
        async with self._write_slot(), self.db.pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchrow(self.LOCK_NAMED_RUN, entity, project_name, name)
            if locked is None:
                return None
            lines, events, logs = locked[4:7]
            run_owner, pk, project_pk = locked[10:13]
            self._check_owner(f"{entity}/{project_name}/{name}", run_owner, owner, admin)
            cut = await self._rewind_line(conn, pk, step)
            if cut is not None:
                lines += 1
                await self._drop_history(conn, pk, cut)
            await conn.execute(
                "UPDATE runs SET history_line_count = $2, events_base = $3, log_base = $4 "
                "WHERE pk = $1",
                pk,
                lines,
                events,
                logs,
            )
            data = {"run": name, "state": locked[0], "lines": lines, "updated_at": locked[2]}
            if cut is not None:
                data["rewound"] = True
            await live.publish(conn, [live.event_message(project_pk, name, "run", data)])
        log.info("run rewound", org=entity, project=project_name, run=name, step=step)
        return await self.get_run(entity, project_name, name)

    async def _rewind_line(self, conn: asyncpg.Connection, pk: int, step: float) -> int | None:
        """The first history line logged after row ``step``, from the run's ``_step`` series
        (raw lines may hold NaN, which PostgreSQL's JSON refuses); None when there's none."""
        found = None
        for first_line, n, data in await conn.fetch(
            "SELECT first_line, n, data FROM series_chunks WHERE run_pk = $1 "
            "AND stream = 'history' AND key = '_step'",
            pk,
        ):
            series = Series.decode(data, n, first_line)
            after = series.rows[series.vals > step]
            if len(after) and (found is None or after[0] < found):
                found = int(after[0])
        return found

    async def _drop_history(self, conn: asyncpg.Connection, pk: int, cut: int) -> None:
        """Delete a run's history from line ``cut`` on: raw lines, chunks and kept samples."""
        await conn.execute("DELETE FROM history WHERE run_pk = $1 AND line >= $2", pk, cut)
        await conn.execute(
            "DELETE FROM series_samples WHERE run_pk = $1 AND stream = 'history'", pk
        )
        await conn.execute(
            "DELETE FROM series_chunks WHERE run_pk = $1 AND stream = 'history' "
            "AND first_line >= $2",
            pk,
            cut,
        )
        # Compacted chunks start before the cut and may run past it: keep their head.
        for key, first_line, n, data in await conn.fetch(
            "SELECT key, first_line, n, data FROM series_chunks WHERE run_pk = $1 "
            "AND stream = 'history'",
            pk,
        ):
            series = Series.decode(data, n, first_line)
            if not len(series.rows) or series.rows[-1] < cut:
                continue
            keep = series.rows < cut
            head = Series(series.rows[keep].copy(), series.vals[keep].copy())
            if head.n:
                await conn.execute(
                    "UPDATE series_chunks SET n = $4, data = $5 WHERE run_pk = $1 "
                    "AND stream = 'history' AND key = $2 AND first_line = $3",
                    pk,
                    key,
                    first_line,
                    head.n,
                    head.encode(first_line),
                )
            else:
                await conn.execute(
                    "DELETE FROM series_chunks WHERE run_pk = $1 AND stream = 'history' "
                    "AND key = $2 AND first_line = $3",
                    pk,
                    key,
                    first_line,
                )

    async def resuming(self, run: Run) -> None:
        """A client resumes ``run`` from its stored line counts: its system metric and console
        lines no longer follow a rewind's."""
        await self.db.execute(
            "UPDATE runs SET events_base = 0, log_base = 0 WHERE pk = $1 "
            "AND (events_base <> 0 OR log_base <> 0)",
            run.pk,
        )

    async def save_file(self, run: Run, name: str, data: bytes) -> None:
        """Store a run file and its ``run_files`` row (D298): the file first, with no
        transaction open, then the row under the run's lock."""
        if self.file_parts(name) is None:
            raise ValueError(f"invalid file name {name!r}")
        if not await self.db.fetchval(
            "SELECT true FROM runs WHERE pk = $1 AND deleted_at IS NULL", run.pk
        ):
            raise NotFound(f"run {run.path} not found")
        await self.files.put(run.project.org, run.pk, name, data)
        purged = False
        async with self.db.pool.acquire() as conn, conn.transaction():
            locked = await conn.fetchrow(self.LOCK_RUN, run.pk)
            if locked is None:
                # Deleted while the file was written. A deleted run's purge removes its files
                # after its row, so only a run already purged leaves this file behind.
                purged = not await conn.fetchval("SELECT true FROM runs WHERE pk = $1", run.pk)
            else:
                await conn.execute(
                    "INSERT INTO run_files (run_pk, name, size, updated_at) "
                    "VALUES ($1, $2, $3, to_timestamp($4)) "
                    "ON CONFLICT (run_pk, name) DO UPDATE "
                    "SET size = excluded.size, updated_at = excluded.updated_at",
                    run.pk,
                    name,
                    len(data),
                    time.time(),
                )
                if name == self.METADATA_FILE:
                    await self._set_detected_gpus(conn, run, locked, *self._read_gpus(data))
        if locked is None:
            if purged:
                await self._discard_files(run.project.org, run.pk)
            raise NotFound(f"run {run.path} not found")
        log.debug("run file saved", run_pk=run.pk, path=name, bytes=len(data))

    # The file the wandb SDK describes the machine in, GPUs included.
    METADATA_FILE: ClassVar[str] = "wandb-metadata.json"
    METADATA_MAX_BYTES: ClassVar[int] = 1 << 20

    @classmethod
    def _read_gpus(cls, data: bytes) -> tuple[str | None, int]:
        if len(data) > cls.METADATA_MAX_BYTES:
            return None, 0
        try:
            return gpus.detect(orjson.loads(data))
        except ValueError:
            return None, 0

    async def _set_detected_gpus(
        self,
        conn: asyncpg.Connection,
        run: Run,
        locked: Any,
        gpu_type: str | None,
        count: int,
    ) -> None:
        """Record the GPUs found in a run's metadata (``locked``: its ``LOCK_RUN`` row)."""
        state, _, updated_at, _, lines, *_ = locked
        old_type, old_count, runtime, _, detected_type, detected_count = locked[7:]
        if (detected_type, detected_count) == (gpu_type, count):
            return
        overrides = await conn.fetchrow(
            "SELECT gpu_type_override, gpu_count_override FROM runs WHERE pk = $1", run.pk
        )
        assert overrides is not None
        effective = (
            overrides[0] if overrides[0] is not None else gpu_type,
            overrides[1] if overrides[1] is not None else count,
        )
        await conn.execute(
            "WITH usage AS (UPDATE gpu_usage SET gpu_type = $4, gpu_count = $5 "
            "WHERE run_pk = $1) UPDATE runs SET gpu_type = $2, gpu_count = $3 WHERE pk = $1",
            run.pk,
            gpu_type,
            count,
            *effective,
        )
        await self._gpus_written(
            conn, run, (old_type, old_count), effective, runtime, (state, lines, updated_at)
        )

    async def _gpus_written(
        self,
        conn: asyncpg.Connection,
        run: Run,
        before: tuple[str | None, int | None],
        after: tuple[str | None, int | None],
        runtime: float,
        status: tuple[str, int, float],
    ) -> None:
        """Write a run's new effective GPUs to the run table, and tell dashboards."""
        if before == after:
            return
        old = {"gpu_type": before[0], "gpu_count": before[1]}
        new = {"gpu_type": after[0], "gpu_count": after[1]}
        old["gpu_hours"] = values.gpu_hours(runtime, before[1])
        new["gpu_hours"] = values.gpu_hours(runtime, after[1])
        await values.write(conn, run.project.pk, [(run.pk, values.diff(old, new))])
        state, lines, updated_at = status
        data = {
            "run": run.name,
            "state": state,
            "lines": lines,
            "updated_at": updated_at,
            "attributes": new,
        }
        await live.publish(conn, [live.event_message(run.project.pk, run.name, "run", data)])

    async def _detect_missing_gpus(self) -> None:
        """Read the GPUs of runs whose metadata was uploaded before GPUs were tracked (in the
        background: every replica may, and the second finds nothing left)."""
        try:
            records = await self.db.fetch(
                f"SELECT {RUN_COLUMNS}, {PROJECT_COLUMNS} FROM runs r "
                "JOIN projects p ON p.pk = r.project_pk JOIN orgs o ON o.pk = p.org_pk "
                "JOIN run_files f ON f.run_pk = r.pk AND f.name = $1 "
                "WHERE r.gpu_count IS NULL AND r.deleted_at IS NULL",
                self.METADATA_FILE,
            )
            runs = [Run.load(record, Project.load(record, 28)) for record in records]
            if not runs:
                return

            with telemetry.job("read GPUs of older runs", count=len(runs)):
                found = []
                for run in runs:
                    data = await self.read_file(run, self.METADATA_FILE) or b""
                    found.append(self._read_gpus(data))

                for run, (gpu_type, count) in zip(runs, found, strict=True):
                    async with self.db.pool.acquire() as conn, conn.transaction():
                        locked = await conn.fetchrow(self.LOCK_RUN, run.pk)
                        if locked is not None:
                            await self._set_detected_gpus(conn, run, locked, gpu_type, count)
                log.info("read the GPUs of older runs")
        except Exception:
            log.exception("could not read the GPUs of older runs")

    async def mark_crashed_runs(self) -> list[str]:
        """Mark active runs whose client stopped sending heartbeats as crashed; returns their
        paths. Safe on every replica (D81): each stale run is claimed by one of them."""
        cutoff = time.time() - self.settings.crash_timeout
        async with self.db.pool.acquire() as conn, conn.transaction():
            records = await conn.fetch(
                """
                WITH stale AS (
                    SELECT pk FROM runs
                    WHERE state = ANY($1) AND deleted_at IS NULL
                        AND heartbeat_at < to_timestamp($2)
                    ORDER BY pk FOR UPDATE SKIP LOCKED
                )
                UPDATE runs r SET state = 'crashed', uncompacted = r.uncompacted + 1
                FROM stale, projects p, orgs o
                WHERE r.pk = stale.pk AND p.pk = r.project_pk AND o.pk = p.org_pk
                RETURNING r.pk, r.project_pk, r.name, r.history_line_count,
                    extract(epoch FROM r.updated_at)::float8, o.name, p.name
                """,
                list(ACTIVE_STATES),
                cutoff,
            )
            if not records:
                return []
            with telemetry.job("mark crashed runs", count=len(records)):
                by_project: dict[int, list[tuple[int, values.Changes]]] = {}
                messages = []
                for pk, project_pk, name, lines, updated_at, *_ in records:
                    changes = values.Changes()
                    changes.set("state", "running", "crashed")
                    by_project.setdefault(project_pk, []).append((pk, changes))
                    data = {
                        "run": name,
                        "state": "crashed",
                        "lines": lines,
                        "updated_at": updated_at,
                    }
                    messages.append(live.event_message(project_pk, name, "run", data))
                for project_pk, runs in sorted(by_project.items()):
                    await values.write(conn, project_pk, runs)
                await live.publish(conn, messages)
        self._work_wanted.set()
        for _, _, name, _, _, entity, project in records:
            log.info("run crashed", org=entity, project=project, run=name)
            metrics.RUNS_ENDED.add(1, {"state": "crashed"})
        return [f"{entity}/{project}/{name}" for _, _, name, _, _, entity, project in records]

    # ------------------------------------------------------------------ projects and edits

    # Run attributes editable through the API (not by the SDK alone).
    EDITABLE: ClassVar[tuple[str, ...]] = (
        "display_name",
        "notes",
        "tags",
        "group",
        "job_type",
        "description",
        "gpu_type",
        "gpu_count",
    )
    # Editable attributes that override detected values: attribute -> (field, SQL column).
    OVERRIDES: ClassVar[dict[str, str]] = {
        "gpu_type": "gpu_type_override",
        "gpu_count": "gpu_count_override",
    }

    async def _insert_project(
        self,
        conn: asyncpg.Connection,
        org: Org,
        name: str,
        description: str | None = None,
        created_at: float | None = None,
        *,
        creator: int | None = None,
    ) -> Project | None:
        """Insert a project row (with ``org`` locked), created by the user ``creator``; None if
        the name is taken.

        ``created_at`` is for projects copied from elsewhere, which keep their creation time."""
        # Stamped with this process's clock, like runs: the database's can run ahead of it, which
        # would date a project created by a run's upload after that run started.
        record = await conn.fetchrow(
            "INSERT INTO projects (org_pk, name, description, created_at, updated_at, created_by) "
            "VALUES ($1, $2, $3, to_timestamp($4), to_timestamp($4), $5) "
            "ON CONFLICT (org_pk, name) WHERE deleted_at IS NULL DO NOTHING "
            "RETURNING pk, name, description, "
            "extract(epoch FROM created_at)::float8, extract(epoch FROM updated_at)::float8",
            org.pk,
            name,
            description,
            time.time() if created_at is None else created_at,
            creator,
        )
        if record is None:
            return None
        pk, *rest = record
        return Project(pk, org, *rest, created_by=creator)

    async def create_project(
        self, entity: str, name: str, description: str | None = None, *, creator: int | None = None
    ) -> Project:
        org = await self.org(entity)
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_org(conn, org)
            project = await self._insert_project(conn, org, name, description, creator=creator)
        if project is None:
            raise Conflict(f"project {entity}/{name} already exists")
        log.info("project created", org=entity, project=name)
        # So that writing to its datasets works at once. One made by a run's first write isn't
        # waited for: the outbox takes milliseconds.
        await self.s3.sync.prompt(org.pk)
        return project

    async def ensure_project(
        self,
        entity: str,
        name: str,
        description: str | None = None,
        created_at: float | None = None,
        *,
        creator: int | None = None,
    ) -> Project:
        """The project ``entity/name``, created by the user ``creator`` if it doesn't exist (as
        ``wandb.init`` does).

        Organizations are never created implicitly: an unknown ``entity`` is ``NotFound``.
        """
        while True:
            project = await self.project(entity, name)
            if project is not None:
                return project
            org = await self.org(entity)
            async with self.db.pool.acquire() as conn, conn.transaction():
                await self._lock_org(conn, org)
                project = await self._insert_project(
                    conn, org, name, description, created_at, creator=creator
                )
            if project is not None:
                log.info("project created", org=entity, project=name)
                return project
            # Another request created it meanwhile: read that one.

    async def update_project(
        self, project: Project, fields: dict[str, Any], user: User | None = None
    ) -> Project:
        """Rename a project, change its description or its visibility (D110, by ``user``);
        returns it as it now is."""
        now = time.time()
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_org(conn, project.org)
            await self._lock_projects(conn, [project], update=True)
            # The locked row's: another admin may have changed it since the request read it,
            # and a field this request leaves alone must keep that change.
            row = await conn.fetchrow(
                "SELECT name, description, visibility FROM projects WHERE pk = $1", project.pk
            )
            old = row["visibility"]
            name = fields.get("name") or row["name"]
            renamed = name != row["name"]
            description = fields.get("description", row["description"])
            visibility = fields.get("visibility") or old
            if renamed:
                active = await self.active_runs(project)
                if active:
                    # Their clients address them by the old name in every request.
                    raise Conflict("cannot rename a project with active runs", active)
            try:
                await conn.execute(
                    "UPDATE projects SET name = $2, description = $3, visibility = $5, "
                    "updated_at = to_timestamp($4) WHERE pk = $1",
                    project.pk,
                    name,
                    description,
                    now,
                    visibility,
                )
            except asyncpg.UniqueViolationError:
                raise Conflict(f"project {project.entity}/{name} already exists") from None
            if old != visibility:
                await conn.execute(
                    "INSERT INTO visibility_events (org_pk, project_pk, kind, from_visibility, "
                    "to_visibility, user_pk) VALUES ($1, $2, 'visibility', $3, $4, $5)",
                    project.org.pk,
                    project.pk,
                    old,
                    visibility,
                    user.pk if user is not None else None,
                )
                if visibility == "private":
                    # Outsiders' streams end, with an event saying why; members' carry on.
                    await live.publish(conn, [live.close_message(project.pk, outsiders=True)])
            if renamed:
                # Dashboards address the project by name: tell them, then end their streams.
                event = {"renamed_to": name}
                await live.publish(
                    conn,
                    [
                        live.event_message(project.pk, None, "project", event),
                        live.close_message(project.pk),
                    ],
                )
        names = {"org": project.entity, "project": row["name"]}
        if renamed:
            log.info("project renamed", **names, to=name)
        if description != row["description"]:
            log.info("project description changed", **names)
        if old != visibility:
            log.info("project visibility changed", **names, previous=old, visibility=visibility)
        return Project(
            project.pk,
            project.org,
            name,
            description,
            project.created_at,
            now,
            visibility,
            project.created_by,
        )

    async def delete_project(self, project: Project, force: bool = False) -> None:
        """Delete a project with all its runs; refused while runs are active unless ``force``.

        The delete commits at once; a background purge removes the rows and files (D80)."""
        now = time.time()
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_org(conn, project.org)
            await self._lock_projects(conn, [project], update=True)
            await self.forks.refuse_project(conn, project.org, Scope(project.pk).root)
            runs = await self._delete_projects(conn, [project], force, now)
        log.info("project deleted", org=project.entity, project=project.name, runs=runs)
        self._work_wanted.set()

    async def _delete_projects(
        self,
        conn: asyncpg.Connection,
        projects: Sequence[Project],
        force: bool,
        now: float,
        org: bool = False,
    ) -> int:
        """Mark ``projects`` (locked) and their runs deleted, telling their dashboards; returns
        how many runs."""
        if not projects:
            return 0
        by_pk = {project.pk: project for project in projects}
        # Waits for writes to their runs in flight, so the states are the latest.
        runs = await conn.fetch(
            "UPDATE runs SET deleted_at = to_timestamp($2) "
            "WHERE project_pk = ANY($1) AND deleted_at IS NULL RETURNING project_pk, name, state",
            list(by_pk),
            now,
        )
        active = [(by_pk[pk], name) for pk, name, state in runs if state in ACTIVE_STATES]
        if active and not force:
            # An org's delete names them with their project.
            names = [f"{p.name}/{name}" if org else name for p, name in active]
            what = "organization" if org else "project"
            raise Conflict(f"{what} has active runs (pass force=true)", names)
        await self._mark_discarded(
            conn, [(project.entity, project.name, name) for project, name in active]
        )
        for project in projects:
            # Its ledger entries lose the project: keep which deleted project they were of.
            deleted = await conn.fetchval(
                "INSERT INTO deleted_projects (org_pk, name, deleted_at) "
                "SELECT $1, $2, to_timestamp($3) "
                "WHERE EXISTS (SELECT FROM gpu_usage WHERE project_pk = $4) RETURNING pk",
                project.org.pk,
                project.name,
                now,
                project.pk,
            )
            if deleted is not None:
                await conn.execute(
                    "UPDATE gpu_usage SET deleted_project_pk = $1 WHERE project_pk = $2",
                    deleted,
                    project.pk,
                )
        await conn.execute(
            "UPDATE projects SET deleted_at = to_timestamp($2) WHERE pk = ANY($1)",
            list(by_pk),
            now,
        )
        await live.publish(conn, [m for project in projects for m in self._closing(project)])
        return len(runs)

    @staticmethod
    def _closing(project: Project) -> list[str]:
        """Messages telling a deleted project's dashboards, then ending their streams."""
        event = live.event_message(project.pk, None, "project", {"deleted": True})
        return [event, live.close_message(project.pk)]

    # ------------------------------------------------------------------ imports

    async def import_project(
        self,
        org: Org,
        name: str,
        description: str | None,
        created_at: float | None,
        creator: int | None = None,
    ) -> Project:
        """The project ``name`` of ``org``, created with the given creation time (by the user
        ``creator``) if missing."""
        return await self.ensure_project(org.name, name, description, created_at, creator=creator)

    async def import_run(self, project: Project, data: ImportedRun) -> Run | None:
        """Add a finished run copied from elsewhere, with its timestamps, series, logs and
        files; None if the project already has a run of that name (so imports can resume).

        Series are stored as one chunk per metric straight away, and its lifetime is entered
        in the usage ledger as if it had sent heartbeats throughout.
        """
        if data.state in Run.ACTIVE_STATES:
            raise ValueError(f"cannot import a {data.state} run")
        for name in data.files:
            if self.file_parts(name) is None:
                raise ValueError(f"invalid file name {name!r}")
        gpu_type, gpu_count = None, None
        if self.METADATA_FILE in data.files:
            gpu_type, gpu_count = self._read_gpus(data.files[self.METADATA_FILE])
        series = {}
        for stream, lines in (("history", data.history), ("system", data.events)):
            hist = History()
            hist.append_rows(0, parse_rows(lines))
            series[stream] = hist
        heartbeat_at = max(data.heartbeat_at, data.created_at)
        ledger = gpus.split_by_month(data.created_at, heartbeat_at)
        history, events, logs = (
            self._pg_text(lines) for lines in (data.history, data.events, data.logs)
        )
        if await self.db.fetchval(
            "SELECT true FROM runs WHERE project_pk = $1 AND name = $2 AND deleted_at IS NULL",
            project.pk,
            data.name,
        ):
            return None
        # The files go up first, under a pk reserved for the run, with no transaction open
        # (D298). If the run isn't inserted they belong to no run: removed below, or once the
        # reservation expires, after a crash.
        reserved = await self.db.fetchval(
            "INSERT INTO run_pk_reservations (pk, org_pk) "
            "VALUES (nextval(pg_get_serial_sequence('runs', 'pk')), $1) RETURNING pk",
            project.org.pk,
        )
        try:
            for name, content in data.files.items():
                await self.files.put(project.org, reserved, name, content)
            pk = await self._insert_imported(
                project, data, reserved, history, events, logs, series, ledger, gpu_type, gpu_count
            )
        except BaseException:
            # Unless the run was inserted after all (cancelled as it committed, say).
            try:
                if not await self.db.fetchval("SELECT true FROM runs WHERE pk = $1", reserved):
                    await self._discard_files(project.org, reserved)
            except Exception as e:  # noqa: BLE001 - the import's own error is raised
                log.warning("a failed import's files are removed later", run_pk=reserved, error=e)
            raise
        if pk is None:
            await self._discard_files(project.org, reserved)
            return None
        log.debug("run copied in", org=project.entity, project=project.name, run=data.name)
        return await self.project_run(project, data.name)

    async def _insert_imported(
        self,
        project: Project,
        data: ImportedRun,
        reserved: int,
        history: list[str],
        events: list[str],
        logs: list[str],
        series: dict[str, History],
        ledger: list[tuple[Any, float]],
        gpu_type: str | None,
        gpu_count: int | None,
    ) -> int | None:
        """``import_run``'s rows, in one transaction, the run's with the pk ``reserved``; None
        if the project has a run of that name."""
        heartbeat_at = max(data.heartbeat_at, data.created_at)
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_projects(conn, [project])
            pk = await conn.fetchval(
                """
                INSERT INTO runs (pk, project_pk, name, display_name, state, created_at,
                    updated_at, heartbeat_at, config, summary, tags, notes, group_name,
                    job_type, host, program, commit_hash, sweep, exitcode,
                    history_line_count, events_line_count, log_line_count, owner_pk,
                    gpu_type, gpu_count, metric_defs)
                OVERRIDING SYSTEM VALUE
                VALUES ($25, $1, $2, $3, $4, to_timestamp($5), to_timestamp($6),
                    to_timestamp($6), $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18,
                    $19, $20, $21, $22, $23, $24::jsonb)
                ON CONFLICT (project_pk, name) WHERE deleted_at IS NULL DO NOTHING
                RETURNING pk
                """,
                project.pk,
                data.name,
                data.display_name,
                data.state,
                data.created_at,
                heartbeat_at,
                orjson.dumps(data.config).decode() if data.config is not None else None,
                orjson.dumps(data.summary).decode() if data.summary is not None else None,
                data.tags,
                data.notes,
                data.group,
                data.job_type,
                data.host,
                data.program,
                data.commit,
                data.sweep,
                data.exitcode,
                len(history),
                len(events),
                len(logs),
                data.owner,
                gpu_type,
                gpu_count,
                orjson.dumps(parse_metric_defs(data.config) if data.config else []).decode(),
                reserved,
            )
            if pk is None:
                return None
            await conn.execute("DELETE FROM run_pk_reservations WHERE pk = $1", pk)
            for table, lines in (("history", history), ("events", events), ("logs", logs)):
                if lines:
                    await conn.copy_records_to_table(
                        table,
                        records=[(pk, i, line) for i, line in enumerate(lines)],
                        columns=("run_pk", "line", "data"),
                    )
            for stream, hist in series.items():
                await write_chunks(conn, pk, stream, 0, hist.series)
            runtime = sum(seconds for _, seconds in ledger)
            imported = {
                "name": data.name,
                "display_name": data.display_name,
                "state": data.state,
                "created_at": data.created_at,
                "updated_at": heartbeat_at,
                "heartbeat_at": heartbeat_at,
                "tags": list(data.tags),
                "group": data.group,
                "job_type": data.job_type,
                "notes": data.notes,
                "host": data.host,
                "program": data.program,
                "commit": data.commit,
                "sweep": data.sweep,
                "exitcode": data.exitcode,
                "owner": data.owner,
                "gpu_type": gpu_type,
                "gpu_count": gpu_count,
                "gpu_hours": values.gpu_hours(runtime, gpu_count),
                **(values.config_columns(data.config) if data.config else {}),
                **(values.summary_columns(data.summary) if data.summary else {}),
            }
            await values.write(conn, project.pk, [(pk, values.diff({}, imported))])
            event = {"run": data.name, "display_name": data.display_name, "state": data.state}
            await live.publish(conn, [live.event_message(project.pk, None, "created", event)])
            if ledger:
                await conn.copy_records_to_table(
                    "gpu_usage",
                    records=[
                        (project.org.pk, project.pk, pk, data.name, month, seconds)
                        + (gpu_type, gpu_count)
                        for month, seconds in ledger
                    ],
                    columns=(
                        "org_pk",
                        "project_pk",
                        "run_pk",
                        "run_name",
                        "month",
                        "seconds",
                        "gpu_type",
                        "gpu_count",
                    ),
                )
            if data.files:
                await conn.executemany(
                    "INSERT INTO run_files (run_pk, name, size, updated_at) "
                    "VALUES ($1, $2, $3, to_timestamp($4))",
                    [
                        (pk, name, len(content), heartbeat_at)
                        for name, content in data.files.items()
                    ],
                )
        return pk

    # ------------------------------------------------------------------ organizations

    async def create_org(self, name: str, display_name: str | None = None) -> Org:
        """Create the organization ``name`` (its ID, which never changes), shown as
        ``display_name`` (``name`` if not given)."""
        display_name = display_name if display_name is not None else name
        # Raising inside the transaction rolls the insert back.
        async with self.db.pool.acquire() as conn, conn.transaction():
            record = await conn.fetchrow(
                "INSERT INTO orgs (name, display_name, created_at, updated_at) "
                "VALUES ($1, $2, now(), now()) "
                "ON CONFLICT (name) WHERE deleted_at IS NULL DO NOTHING "
                "RETURNING pk, name, extract(epoch FROM created_at)::float8, "
                "extract(epoch FROM updated_at)::float8",
                name,
                display_name,
            )
            if record is None:
                raise Conflict(f"organization {name} already exists")
            # S3 bucket names start with the org's pk in five digits (D53).
            if record[0] > self.MAX_ORG_PK:
                raise Conflict("this server can't hold more organizations")
        org = Org(*record, display_name=display_name)
        log.info("organization created", org=name)
        # Its flock-datasets, flock-models and flock-runs buckets (D85, D97, D324).
        await self.s3.ensure_every_managed(org)
        return org

    async def set_org_display_name(self, org: Org, display_name: str) -> None:
        """Change what an organization is called. Its ID (``name``), which its projects, runs
        and clients address it by, never changes."""
        if display_name == org.display_name:
            return
        found = await self.db.fetchval(
            "UPDATE orgs SET display_name = $2, updated_at = now() "
            "WHERE pk = $1 AND deleted_at IS NULL RETURNING pk",
            org.pk,
            display_name,
        )
        if found is None:
            raise NotFound(f"organization {org.name} not found")
        log.info("organization display name changed", org=org.name)
        org.display_name = display_name

    async def set_model_retention(self, org: Org, keep: int | None) -> None:
        """Keep the newest ``keep`` untagged versions of each of the org's models (D109); None
        keeps them all. The sweep applies it."""
        await self.db.execute("UPDATE orgs SET model_retention = $2 WHERE pk = $1", org.pk, keep)
        log.info("model retention changed", org=org.name, keep=keep)
        org.model_retention = keep

    async def delete_org(self, org: Org, force: bool = False) -> None:
        """Delete an organization with all its projects and runs; refused while runs are
        active unless ``force``. A background purge removes the rows and files (D80)."""
        # Its import stops first: it would wait on the locks taken below.
        await self.imports.cancel(org)
        await self.hf_imports.cancel_org(org)
        now = time.time()
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_org(conn, org, update=True)
            projects = await self.projects([org])
            await self._lock_projects(conn, projects, update=True)
            runs = await self._delete_projects(conn, projects, force, now, org=True)
            # Its S3 buckets outlive it until the background purge removes them upstream, no
            # longer anyone's (as the org's row will be gone).
            await self.s3.delete_org_buckets(conn, org)
            await self.datasets.delete_org(conn, org)
            await self.models.delete_org(conn, org)
            await conn.execute("UPDATE s3_buckets SET org_pk = NULL WHERE org_pk = $1", org.pk)
            # Its avatar is released now: the row waits for the purge without it.
            await conn.execute(
                "UPDATE orgs SET deleted_at = to_timestamp($2), avatar = NULL WHERE pk = $1",
                org.pk,
                now,
            )
        log.info("organization deleted", org=org.name, projects=len(projects), runs=runs)
        self.s3.purge_later()
        self.datasets.purge_org(org.pk)
        await self.avatars.release(org.avatar)
        self._work_wanted.set()

    async def edit_runs(
        self,
        project: Project,
        runs: Sequence[Run],
        edits: dict[str, Any],
        add_tags: Sequence[str] = (),
        remove_tags: Sequence[str] = (),
    ) -> list[Run]:
        """Set ``edits`` (``EDITABLE`` attributes; None clears) on runs, and add or remove tags;
        returns the runs that still existed.

        Last write wins: a client that later sends tags or notes overwrites these edits.
        """
        if not runs:
            return []
        columns = {**self.FIELD_COLUMNS, **self.OVERRIDES}
        sets = {columns[key]: v for key, v in edits.items() if key != "tags"}
        assignments = "".join(f", {col} = ${i}" for i, col in enumerate(sets, start=4))
        now = time.time()
        # Edited fields by run attribute, overrides under their own name.
        fields = {self.OVERRIDES.get(key, key): v for key, v in edits.items() if key != "tags"}
        async with self.db.pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(
                "SELECT pk, display_name, notes, tags, group_name, job_type, description, "
                "extract(epoch FROM updated_at)::float8, gpu_type, gpu_count, "
                "gpu_type_override, gpu_count_override, state, history_line_count, "
                "(SELECT coalesce(sum(seconds), 0) FROM gpu_usage u WHERE u.run_pk = r.pk) "
                "FROM runs r WHERE pk = ANY($1) AND project_pk = $2 AND deleted_at IS NULL "
                "ORDER BY pk FOR UPDATE",
                [run.pk for run in runs],
                project.pk,
            )
            found = {row[0]: row for row in rows}
            runs = [run for run in runs if run.pk in found]
            if not runs:
                return []
            tags, effective, olds, news = [], [], [], []
            for run in runs:
                row = found[run.pk]
                current = (
                    [str(tag) for tag in edits.get("tags") or []]
                    if "tags" in edits
                    else list(row[3])
                )
                current = list(dict.fromkeys([*current, *add_tags]))
                tags.append([tag for tag in current if tag not in remove_tags])
                old = dict(
                    zip(
                        ("display_name", "notes", "tags", "group", "job_type", "description"),
                        row[1:7],
                        strict=True,
                    )
                )
                old["tags"] = list(old["tags"])
                old["gpu_type"] = row[10] if row[10] is not None else row[8]
                old["gpu_count"] = row[11] if row[11] is not None else row[9]
                old["gpu_hours"] = values.gpu_hours(row[14], old["gpu_count"])
                old["updated_at"] = row[7]
                # What each run's GPUs will be, for its usage ledger rows too.
                gpu_type = fields.get("gpu_type_override", row[10])
                count = fields.get("gpu_count_override", row[11])
                gpus_after = (
                    gpu_type if gpu_type is not None else row[8],
                    count if count is not None else row[9],
                )
                effective.append(gpus_after)
                new = {**old, **{k: v for k, v in fields.items() if k in old}}
                new["tags"] = tags[-1]
                new["gpu_type"], new["gpu_count"] = gpus_after
                new["gpu_hours"] = values.gpu_hours(row[14], gpus_after[1])
                new["updated_at"] = now
                olds.append(old)
                news.append(new)
            usage = ""
            if self.OVERRIDES.keys() & edits.keys():
                usage = (
                    "WITH usage AS (UPDATE gpu_usage u SET gpu_type = g.gpu_type, "
                    "gpu_count = g.gpu_count FROM unnest($1::bigint[], "
                    f"${len(sets) + 4}::text[], ${len(sets) + 5}::int[]) "
                    "AS g(pk, gpu_type, gpu_count) WHERE u.run_pk = g.pk) "
                )
            # One statement for the whole selection; each run's tags travel as JSON.
            await conn.execute(
                f"{usage}UPDATE runs SET tags = "
                "ARRAY(SELECT jsonb_array_elements_text(t.tags::jsonb)), "
                f"updated_at = to_timestamp($3){assignments} "
                "FROM unnest($1::bigint[], $2::text[]) AS t(pk, tags) WHERE runs.pk = t.pk",
                [run.pk for run in runs],
                [orjson.dumps(run_tags).decode() for run_tags in tags],
                now,
                *sets.values(),
                *([[t for t, _ in effective], [c for _, c in effective]] if usage else []),
            )
            await values.write(
                conn,
                project.pk,
                [
                    (run.pk, values.diff(old, new))
                    for run, old, new in zip(runs, olds, news, strict=True)
                ],
            )
            messages = []
            for run, old, new in zip(runs, olds, news, strict=True):
                row = found[run.pk]
                status = {"run": run.name, "state": row[12], "lines": row[13]}
                status["updated_at"] = now
                edited = ("display_name", "notes", "tags", "group", "job_type", "description")
                changed = {key: new[key] for key in edited if new[key] != old[key]}
                overrides = {"gpu_type": row[10], "gpu_count": row[11]}
                for attribute, field_name in self.OVERRIDES.items():
                    if field_name in fields and fields[field_name] != overrides[attribute]:
                        changed[attribute] = new[attribute]  # the effective value
                gpus = ("gpu_type", "gpu_count", "gpu_hours")
                if any(new[key] != old[key] for key in gpus):
                    attributes = {key: new[key] for key in gpus}
                    event = {**status, "attributes": attributes}
                    messages.append(live.event_message(project.pk, run.name, "run", event))
                    changed.pop("gpu_type", None)
                    changed.pop("gpu_count", None)
                if changed:
                    event = {**status, "attributes": changed}
                    messages.append(live.event_message(project.pk, run.name, "run", event))
            await live.publish(conn, messages)
        changed = {*edits, "tags"} if add_tags or remove_tags else edits
        log.info(
            "runs edited",
            org=project.entity,
            project=project.name,
            changed=sorted(changed),
            **_runs([run.name for run in runs]),
        )
        return runs

    # Deletes of at most this many runs are purged before they return, so their columns'
    # counts are right at once; larger ones in the background (D80).
    PURGE_INLINE: ClassVar[int] = 100

    async def delete_runs(
        self, project: Project, runs: Sequence[Run], force: bool = False
    ) -> list[str]:
        """Delete runs with everything they logged; active runs only with ``force``."""
        if not runs:
            return []
        now = time.time()
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_projects(conn, [project])
            rows = await conn.fetch(
                "SELECT pk, name, state FROM runs WHERE pk = ANY($1) AND project_pk = $2 "
                "AND deleted_at IS NULL ORDER BY pk FOR UPDATE",
                [run.pk for run in runs],
                project.pk,
            )
            active = [name for _, name, state in rows if state in ACTIVE_STATES]
            if active and not force:
                order = {run.pk: i for i, run in enumerate(runs)}
                ordered = sorted(rows, key=lambda row: order[row[0]])
                active = [name for _, name, state in ordered if state in ACTIVE_STATES]
                raise Conflict("cannot delete active runs (pass force=true)", active)
            if not rows:
                return []
            pks = [row[0] for row in rows]
            await conn.execute(
                "UPDATE runs SET deleted_at = to_timestamp($2) WHERE pk = ANY($1)", pks, now
            )
            await self._mark_discarded(
                conn, [(project.entity, project.name, name) for name in active]
            )
            alive = {row[0] for row in rows}
            names = [run.name for run in runs if run.pk in alive]
            message = live.event_message(project.pk, None, "deleted", {"runs": names})
            await live.publish(conn, [message])
        log.info("runs deleted", org=project.entity, project=project.name, **_runs(names))
        if len(pks) <= self.PURGE_INLINE:
            await self.purge(pks)
        else:
            self._work_wanted.set()
        return names

    async def move_runs(self, source: Project, runs: Sequence[Run], target: Project) -> list[str]:
        """Move finished runs to another project, keeping everything they logged."""
        if target.pk == source.pk or not runs:
            return []
        async with self.db.pool.acquire() as conn, conn.transaction():
            await self._lock_projects(conn, [source, target])
            rows = await conn.fetch(
                "SELECT pk, name, state, display_name FROM runs WHERE pk = ANY($1) "
                "AND project_pk = $2 AND deleted_at IS NULL ORDER BY pk FOR UPDATE",
                [run.pk for run in runs],
                source.pk,
            )
            order = {run.pk: i for i, run in enumerate(runs)}
            rows = sorted(rows, key=lambda row: order[row[0]])
            if not rows:
                return []
            active = [name for _, name, state, _ in rows if state in ACTIVE_STATES]
            if active:
                # Their clients address them by the old project in every request.
                raise Conflict("cannot move active runs", active)
            names = [name for _, name, _, _ in rows]
            clashes = await conn.fetch(
                "SELECT name FROM runs WHERE project_pk = $1 AND name = ANY($2) "
                "AND deleted_at IS NULL",
                target.pk,
                names,
            )
            if clashes:
                taken = {name for (name,) in clashes}
                raise Conflict(
                    f"{target.name} already has runs with these ids",
                    [name for name in names if name in taken],
                )
            pks = [row[0] for row in rows]
            await values.shift(conn, pks, source.pk, target.pk)
            # A group belongs to one project: moved runs leave the source's groups (D216).
            await conn.execute(
                "WITH usage AS (UPDATE gpu_usage SET project_pk = $2 WHERE run_pk = ANY($1)),"
                " moved AS (UPDATE run_values SET project_pk = $2 WHERE run_pk = ANY($1)),"
                " ungrouped AS (DELETE FROM run_group_runs WHERE run_pk = ANY($1)) "
                "UPDATE runs SET project_pk = $2 WHERE pk = ANY($1)",
                pks,
                target.pk,
            )
            gone = {"runs": names, "moved_to": target.name}
            messages = [live.event_message(source.pk, None, "deleted", gone)]
            for _, name, state, display_name in rows:
                event = {"run": name, "display_name": display_name, "state": state}
                messages.append(live.event_message(target.pk, None, "created", event))
            await live.publish(conn, messages)
        log.info(
            "runs moved", org=source.entity, project=source.name, to=target.name, **_runs(names)
        )
        return names

    # ------------------------------------------------------------------ deleted while logging

    async def discarding(self, entity: str, project: str, name: str) -> bool:
        """Whether writes to this run come from the client of a run deleted while it was running.

        That client keeps sending (wandb even re-creates its run with UpsertBucket when it
        finishes); its writes are acknowledged and dropped. The mark lasts until the client has
        been quiet for ``crash_timeout``, after which the run id is free again.
        """
        found = await self.db.fetchval(
            "UPDATE discarded_runs SET last_seen = now() "
            "WHERE entity = $1 AND project = $2 AND name = $3 "
            "AND last_seen > now() - make_interval(secs => $4) RETURNING true",
            entity,
            project,
            name,
            self.settings.crash_timeout,
        )
        return bool(found)

    @staticmethod
    async def _mark_discarded(
        conn: asyncpg.Connection, runs: Sequence[tuple[str, str, str]]
    ) -> None:
        """Note runs deleted while active (D80's ``discarded_runs``)."""
        if runs:
            await conn.execute(
                "INSERT INTO discarded_runs (entity, project, name, last_seen) "
                "SELECT entity, project, name, now() "
                "FROM unnest($1::text[], $2::text[], $3::text[]) AS t(entity, project, name) "
                "ON CONFLICT (entity, project, name) DO UPDATE SET last_seen = now()",
                [run[0] for run in runs],
                [run[1] for run in runs],
                [run[2] for run in runs],
            )

    # ------------------------------------------------------------------ the purge (D80, D81)

    PURGE_BATCH: ClassVar[int] = 200
    # Background work isn't a request: it may take longer than FLOCK_STATEMENT_TIMEOUT.
    NO_STATEMENT_TIMEOUT: ClassVar[str] = "SET LOCAL statement_timeout = 0"

    async def purge(self, pks: Sequence[int] | None = None) -> int:
        """Remove deleted runs (``pks``, or a batch of any) with what they logged, then
        deleted projects and orgs left empty; returns how many runs. Runs are claimed, so
        replicas purging at once don't wait on each other."""
        kept: list[int] = []  # deleted projects whose storage couldn't be removed yet
        if pks is None:
            kept = await self._purge_project_storage()
        with contextlib.ExitStack() as job:
            async with self.db.pool.acquire() as conn, conn.transaction():
                await conn.execute(self.NO_STATEMENT_TIMEOUT)  # background work
                rows = await conn.fetch(
                    "SELECT r.pk, r.project_pk, p.deleted_at IS NULL, p.org_pk FROM runs r "
                    "JOIN projects p ON p.pk = r.project_pk "
                    "WHERE r.deleted_at IS NOT NULL AND ($1::bigint[] IS NULL OR r.pk = ANY($1)) "
                    "ORDER BY r.pk LIMIT $2 FOR UPDATE OF r SKIP LOCKED",
                    None if pks is None else list(pks),
                    self.PURGE_BATCH if pks is None else len(pks),
                )
                if rows and pks is None:
                    job.enter_context(telemetry.job("purge deleted runs", count=len(rows)))
                by_project: dict[int, list[int]] = {}
                for pk, project_pk, project_alive, _ in rows:
                    if project_alive:  # a deleted project's counts go with it
                        by_project.setdefault(project_pk, []).append(pk)
                for project_pk, project_pks in sorted(by_project.items()):
                    await values.shift(conn, project_pks, project_pk, None)
                purged = [row[0] for row in rows]
                if purged:
                    await conn.execute("DELETE FROM runs WHERE pk = ANY($1)", purged)
                    await conn.execute(
                        "INSERT INTO run_file_purges (run_pk, org_pk) "
                        "SELECT * FROM unnest($1::bigint[], $2::bigint[])",
                        purged,
                        [row[3] for row in rows],
                    )
                if pks is None:
                    projects = await conn.execute(
                        "DELETE FROM projects p WHERE p.deleted_at IS NOT NULL "
                        "AND NOT EXISTS (SELECT FROM runs r WHERE r.project_pk = p.pk) "
                        "AND p.pk <> ALL($1)",
                        kept,
                    )
                    orgs = await conn.execute(
                        "DELETE FROM orgs o WHERE o.deleted_at IS NOT NULL "
                        "AND NOT EXISTS (SELECT FROM projects p WHERE p.org_pk = o.pk)"
                    )
            if pks is None and (purged or _count(projects) or _count(orgs)):
                log.info(
                    "deleted rows purged",
                    runs=len(purged),
                    projects=_count(projects),
                    orgs=_count(orgs),
                )
            if purged:
                await self._purge_files(purged)
            return len(purged)

    async def _purge_project_storage(self) -> list[int]:
        """Remove the datasets and models of deleted projects whose runs are gone, before their
        rows go (D167); returns the projects whose removal failed, to try again next time."""
        projects = await self.db.fetch(
            "SELECT p.pk, p.org_pk FROM projects p WHERE p.deleted_at IS NOT NULL "
            "AND NOT EXISTS (SELECT FROM runs r WHERE r.project_pk = p.pk) ORDER BY p.pk"
        )
        failed = []
        for pk, org_pk in projects:
            with telemetry.job("purge project storage", project_pk=pk, org_pk=org_pk) as span:
                try:
                    await self.models.purge_project(org_pk, pk)
                    await self.datasets.purge_project(org_pk, pk)
                except Exception as e:
                    telemetry.failed(span, e)
                    failed.append(pk)
                    if pk in self._unpurged_projects:
                        continue
                    if isinstance(e, BadGateway):
                        log.warning("a deleted project's storage is removed later", error=e)
                    else:
                        log.exception("could not remove a deleted project's storage")
        self._unpurged_projects = set(failed)
        return failed

    async def _discard_files(self, org: Org, pk: int) -> None:
        """Remove what was written for ``pk``, which isn't a run's (any more)."""
        async with self.db.pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM run_pk_reservations WHERE pk = $1", pk)
            await conn.execute(
                # Queued already: again, or a purge that has just emptied the folder would take
                # this off the queue as done (its delete compares `queued_at`).
                "INSERT INTO run_file_purges (run_pk, org_pk, queued_at) "
                "VALUES ($1, $2, clock_timestamp()) "
                "ON CONFLICT (run_pk) DO UPDATE SET queued_at = EXCLUDED.queued_at",
                pk,
                org.pk,
            )
        await self._purge_files([pk])

    async def _purge_files(self, pks: Sequence[int] | None = None) -> None:
        """Remove the files of the runs queued for it (D325; ``pks``: only of these). Replicas
        may do one run at once, which is harmless. A run that fails goes to the back of the
        queue and ends the round, so it neither blocks the others nor waits out an S3 server
        that is down once per run."""
        removed = 0
        while True:
            rows = await self.db.fetch(
                "SELECT run_pk, org_pk, queued_at FROM run_file_purges "
                "WHERE $1::bigint[] IS NULL OR run_pk = ANY($1) ORDER BY queued_at LIMIT $2",
                None if pks is None else list(pks),
                self.PURGE_BATCH,
            )
            for run_pk, org_pk, queued_at in rows:
                job = telemetry.job("purge run files", run_pk=run_pk, org_pk=org_pk)
                failure: BadGateway | None = None
                with job if pks is None else contextlib.nullcontext() as span:
                    try:
                        await self.files.delete(org_pk, run_pk)
                    except BadGateway as e:
                        failure = e
                        if span is not None:
                            telemetry.failed(span, e)
                        if not self._unpurged_files:
                            log.warning(
                                "deleted runs' files are removed later", run_pk=run_pk, error=e
                            )
                if failure is not None:
                    self._unpurged_files = True
                    await self.db.execute(
                        "UPDATE run_file_purges SET queued_at = clock_timestamp() "
                        "WHERE run_pk = $1",
                        run_pk,
                    )
                    return
                await self.db.execute(
                    "DELETE FROM run_file_purges WHERE run_pk = $1 AND queued_at = $2",
                    run_pk,
                    queued_at,
                )
                self._unpurged_files = False
                removed += 1
            if len(rows) < self.PURGE_BATCH:
                if removed and pks is None:
                    log.info("deleted runs' files removed", count=removed)
                return

    # How long a pk stays reserved for an import (D298): far longer than any import's upload.
    # Past it, the import died, and its files go.
    RESERVATION_TTL: ClassVar[float] = 86400.0

    async def _cleanup(self) -> None:
        """Expired rows nothing reads any more (D81: idempotent, so every replica runs it)."""
        # Imports that died: what files they wrote belong to no run.
        dead = await self.db.execute(
            "WITH dead AS (DELETE FROM run_pk_reservations "
            "WHERE reserved_at < now() - make_interval(secs => $1) RETURNING pk, org_pk) "
            "INSERT INTO run_file_purges (run_pk, org_pk) "
            "SELECT pk, org_pk FROM dead WHERE org_pk IS NOT NULL ON CONFLICT DO NOTHING",
            self.RESERVATION_TTL,
        )
        if _count(dead):
            log.info("imports that died are cleaned up", count=_count(dead))
        await self.db.execute(
            "DELETE FROM discarded_runs WHERE last_seen < now() - make_interval(secs => $1)",
            self.settings.crash_timeout,
        )
        # Large notifications are read as soon as they are sent: a minute is plenty.
        await self.db.execute(
            "DELETE FROM bus_messages WHERE created_at < now() - interval '1 minute'"
        )
        await self.accounts.sweep()
        await self.imports.sweep()
        await self.hf_imports.sweep()

    # ------------------------------------------------------------------ series

    # Every chunk of the runs $1 in stream $2, of the keys $3 (all if NULL), oldest first, and
    # the names of the runs' other metrics (with NULL chunks).
    HISTORIES: ClassVar[str] = """
        SELECT m.run_pk, m.key, c.first_line, c.n, c.data
        FROM run_metrics m
        LEFT JOIN series_chunks c ON c.run_pk = m.run_pk AND c.stream = m.stream
            AND c.key = m.key AND ($3::text[] IS NULL OR m.key = ANY($3))
        WHERE m.run_pk = ANY($1) AND m.stream = $2
        ORDER BY m.run_pk, m.key, c.first_line
    """

    # The chunks of the keys $3 of the runs $1 in stream $2, oldest first.
    CHUNKS: ClassVar[str] = """
        SELECT run_pk, key, first_line, n, data FROM series_chunks
        WHERE run_pk = ANY($1) AND stream = $2 AND key = ANY($3)
        ORDER BY run_pk, key, first_line
    """

    # The chunks of the runs $1 in stream $2 that may hold lines from $3 on: per series, the
    # last chunk starting at or before $3 and every later one (an SSE replay).
    TAIL: ClassVar[str] = """
        SELECT c.run_pk, c.key, c.first_line, c.n, c.data FROM series_chunks c
        WHERE c.run_pk = ANY($1) AND c.stream = $2 AND c.first_line >= coalesce((
            SELECT max(b.first_line) FROM series_chunks b
            WHERE b.run_pk = c.run_pk AND b.stream = c.stream AND b.key = c.key
                AND b.first_line <= $3
        ), 0)
        ORDER BY c.run_pk, c.key, c.first_line
    """

    async def series_present(
        self, runs: Sequence[Run], keys: Iterable[str] | None, stream: str = "history"
    ) -> list[set[str]]:
        """Which of ``keys`` (every series when None) each run has points of in ``stream``,
        from the chunks' row counts alone: their data isn't read (D244)."""
        found: dict[int, set[str]] = {run.pk: set() for run in runs}
        for run_pk, key in await self.db.fetch(
            "SELECT DISTINCT run_pk, key FROM series_chunks WHERE run_pk = ANY($1) "
            "AND stream = $2 AND ($3::text[] IS NULL OR key = ANY($3)) AND n > 0",
            list(found),
            stream,
            None if keys is None else list(dict.fromkeys(keys)),
        ):
            found[run_pk].add(key)
        return [found[run.pk] for run in runs]

    async def samples(
        self,
        runs: Sequence[Run],
        streams: Sequence[str],
        caps: Iterable[int],
        kinds: Sequence[str] = ("c", "m"),
        keys: Sequence[str] | None = None,
    ) -> list[tuple[int, str, str, str, int, int, bytes]]:
        """The kept samples (``series_samples``, D246) of ``runs`` in ``streams`` at ``caps``:
        ``(run_pk, stream, kind, key, cap, lines, data)``."""
        records = await self.db.fetch(
            "SELECT run_pk, stream, kind, key, cap, lines, data FROM series_samples "
            "WHERE run_pk = ANY($1) AND stream = ANY($2) AND cap = ANY($3) AND kind = ANY($4) "
            "AND ($5::text[] IS NULL OR key = ANY($5))",
            [run.pk for run in runs],
            list(streams),
            sorted(set(caps)),
            list(kinds),
            keys,
        )
        return [tuple(record) for record in records]

    async def keep_samples(
        self, rows: Sequence[tuple[int, str, str, str, int, int, bytes]]
    ) -> None:
        """Keep samples, ``(run_pk, stream, kind, key, cap, lines, data)``, replacing those of
        another line count (D246). A run deleted meanwhile is skipped."""
        if not rows:
            return
        columns = list(zip(*rows, strict=True))
        await self.db.execute(
            """
            INSERT INTO series_samples (run_pk, stream, kind, key, cap, lines, data)
            SELECT t.* FROM unnest($1::bigint[], $2::text[], $3::text[], $4::text[], $5::int[],
                                   $6::int[], $7::bytea[])
                AS t(run_pk, stream, kind, key, cap, lines, data)
            WHERE EXISTS (SELECT 1 FROM runs WHERE pk = t.run_pk)
            ON CONFLICT (run_pk, stream, cap, kind, key)
            DO UPDATE SET lines = excluded.lines, data = excluded.data
            """,
            *(list(column) for column in columns),
        )

    def keep_samples_later(
        self, rows: Sequence[tuple[int, str, str, str, int, int, bytes]]
    ) -> None:
        """``keep_samples`` after the response: a page waits for nothing it doesn't show."""
        if rows:
            self._background(self._keep_samples_logged(rows))

    async def _keep_samples_logged(
        self, rows: Sequence[tuple[int, str, str, str, int, int, bytes]]
    ) -> None:
        try:
            await self.keep_samples(rows)
        except Exception:
            log.exception("could not keep sampled series", count=len(rows))

    async def histories(
        self,
        runs: Sequence[Run],
        keys: Iterable[str] | None = None,
        stream: str = "history",
        since: int | None = None,
    ) -> list[History]:
        """Load the requested series of each run in the history or system stream from its
        packed chunks (D78, D288). With ``since``, every series but only from the chunk that
        holds line ``since`` on: enough for ``History.delta(since)``."""
        if stream not in self.STREAMS:
            raise ValueError(f"unknown series stream {stream!r}")
        wanted = None if keys is None else list(dict.fromkeys(keys))
        pks = [run.pk for run in runs]
        if since is not None:
            if wanted is not None:
                raise ValueError("a tail is read for every series")
            records = await self.db.fetch(self.TAIL, pks, stream, since)
        elif wanted:  # only these: the other metrics' names aren't needed
            records = await self.db.fetch(self.CHUNKS, pks, stream, wanted)
        else:
            records = await self.db.fetch(self.HISTORIES, pks, stream, wanted)
        by_run: dict[int, list[asyncpg.Record]] = {}
        for record in records:
            by_run.setdefault(record[0], []).append(record)
        out = []
        for run in runs:
            # Let other requests run between runs: a page's decoding adds up (see build).
            await asyncio.sleep(0)
            found: dict[str, list[Series]] = {}
            for _, key, first_line, n, data in by_run.get(run.pk, ()):
                parts = found.setdefault(key, [])
                if data is not None:
                    parts.append(Series.decode(data, n, first_line))
            hist = History(
                run.lines(stream),
                (key for key, parts in found.items() if not parts and wanted is not None),
            )
            for key, parts in found.items():
                if parts:
                    hist.series[key] = Series.concat(parts)
            out.append(hist)
        return out

    # ------------------------------------------------------------------ compaction (D78, D81)

    # A run whose chunks need merging: a finished one with any appended, or an active one with
    # COMPACT_AFTER requests' worth. Claimed so that only one replica merges it, and locked like
    # a write.
    CLAIM_COMPACTION: ClassVar[str] = """
        SELECT pk, state NOT IN ('running', 'preempting') FROM runs
        WHERE uncompacted > 0 AND deleted_at IS NULL
            AND (state NOT IN ('running', 'preempting') OR uncompacted >= $1)
            AND pk <> ALL($2::bigint[])
        ORDER BY pk LIMIT 1
        FOR UPDATE SKIP LOCKED
    """
    COMPACT_AFTER: ClassVar[int] = 64
    # Points in a full block: compaction never merges a chunk this long again (D292).
    BLOCK: ClassVar[int] = 4096
    # Chunk bytes one compaction transaction reads at most, past its first series: a run
    # with more to merge (a `wandb sync` of a long run) keeps `uncompacted` and is claimed
    # again, so no transaction holds a run's lock and its memory for long.
    COMPACT_BYTES: ClassVar[int] = 64 << 20
    # Seconds a run whose compaction failed is left out, so it can't hold up the others.
    COMPACT_RETRY: ClassVar[float] = 300.0
    # How often each replica looks for background work, when nothing wakes it sooner.
    WORK_INTERVAL: ClassVar[float] = 5.0

    @classmethod
    def merges(cls, sizes: Sequence[int], seal: bool) -> list[tuple[int, int]]:
        """Which of a series' chunks, of ``sizes`` points in line order, to merge: ranges
        ``[start, stop)`` of two or more chunks (D292).

        Full blocks (``BLOCK`` points or more) are never merged again. The chunks between them
        are its tail. A tail before a full block, and with ``seal`` (the run finished) every
        tail, is merged whole. Otherwise chunks merge like a binary counter: one merges into the
        one before it while that one is no longer, so a tail keeps a few chunks of falling
        size and a point is rewritten about log2(BLOCK / points per round) times, not once per
        round. Once a merge would fill a block, the whole tail before it joins that merge. A
        merge is cut into full blocks from its start, the rest staying its last chunk, so the
        merges leave nothing to merge until more chunks come."""
        ranges = []
        start = 0
        for stop in [*(i for i, n in enumerate(sizes) if n >= cls.BLOCK), len(sizes)]:
            if seal or stop < len(sizes):
                ranges.append((start, stop))
            else:
                # [start, stop, points]: what isn't in full blocks yet decides the merges.
                stack: list[list[int]] = []
                for i in range(start, stop):
                    stack.append([i, i + 1, sizes[i]])
                    while len(stack) > 1:
                        if stack[-1][2] >= cls.BLOCK:
                            # A merge filled a block: the chunks before it would be a tail
                            # before a full block, merged whole next round. Merge them now,
                            # so blocks are cut from the tail's start and nothing is left.
                            stack[:] = [[stack[0][0], stack[-1][1], sum(s[2] for s in stack)]]
                        elif stack[-2][2] % cls.BLOCK and (
                            stack[-2][2] % cls.BLOCK <= stack[-1][2] % cls.BLOCK
                        ):
                            _, end, points = stack.pop()
                            stack[-1][1] = end
                            stack[-1][2] += points
                        else:
                            break
                ranges += [(first, end) for first, end, _ in stack]
            start = stop + 1
        return [(first, end) for first, end in ranges if end - first > 1]

    @classmethod
    def blocks(cls, first_line: int, series: Series) -> list[tuple[int, Series]]:
        """A merged series as chunks, ``(first_line, points)``: full blocks, then the rest."""
        if series.n <= cls.BLOCK:
            return [(first_line, series)]
        out = []
        for i in range(0, series.n, cls.BLOCK):
            part = Series(series.rows[i : i + cls.BLOCK], series.vals[i : i + cls.BLOCK])
            out.append((first_line if i == 0 else int(part.rows[0]), part))
        return out

    async def compact(self) -> bool:
        """Merge the short chunks of one run that needs it (D292): an active run's into
        blocks of up to ``BLOCK`` points, a finished run's tail into full blocks and one last
        chunk. Full blocks are neither read nor rewritten. Returns whether there was a run to
        compact. A run whose compaction fails is logged and left out for ``COMPACT_RETRY``
        seconds, so the others still get theirs."""
        now = time.monotonic()
        self._compaction_failed = {
            pk: until for pk, until in self._compaction_failed.items() if until > now
        }
        pk = None
        try:
            async with self.db.pool.acquire() as conn, conn.transaction():
                await conn.execute(self.NO_STATEMENT_TIMEOUT)
                claimed = await conn.fetchrow(
                    self.CLAIM_COMPACTION, self.COMPACT_AFTER, list(self._compaction_failed)
                )
                if claimed is None:
                    return False
                pk, seal = claimed
                with telemetry.job("compact run", run_pk=pk):
                    await self._compact_run(conn, pk, seal)
            log.debug("run compacted", run_pk=pk, sealed=seal)
        except Exception:
            if pk is None:
                raise
            self._compaction_failed[pk] = time.monotonic() + self.COMPACT_RETRY
            log.exception(
                "compacting a run failed, leaving it out for a while",
                run_pk=pk,
                retry_seconds=self.COMPACT_RETRY,
            )
        return True

    async def _compact_run(self, conn: asyncpg.Connection, pk: int, seal: bool) -> None:
        """Compact the claimed run ``pk`` (``seal``: it finished), up to ``COMPACT_BYTES``."""
        sizes: dict[tuple[str, str], list[tuple[int, int]]] = {}
        for stream, key, first_line, n in await conn.fetch(
            "SELECT stream, key, first_line, n FROM series_chunks WHERE run_pk = $1 "
            "ORDER BY stream, key, first_line",
            pk,
        ):
            sizes.setdefault((stream, key), []).append((first_line, n))
        # The chunks to merge, by series, as their first lines grouped in merges, until
        # this transaction's budget is spent (always one series, so each round progresses).
        plans: dict[tuple[str, str], list[list[int]]] = {}
        budget, cut_short = self.COMPACT_BYTES, False
        for series, chunks in sizes.items():
            if not (merges := self.merges([n for _, n in chunks], seal)):
                continue
            # 12 bytes a point at most: a 4-byte line and an 8-byte value.
            cost = 12 * sum(chunks[i][1] for a, b in merges for i in range(a, b))
            if plans and cost > budget:
                cut_short = True
                break
            budget -= cost
            plans[series] = [[chunks[i][0] for i in range(a, b)] for a, b in merges]
        if plans:
            targets = [
                (stream, key, line)
                for (stream, key), groups in plans.items()
                for group in groups
                for line in group
            ]
            columns = [list(column) for column in zip(*targets, strict=True)]
            # Two statements: one statement's insert would still see the rows it deletes.
            deleted = await conn.fetch(
                "DELETE FROM series_chunks c USING unnest($2::text[], $3::text[], "
                "$4::int[]) AS t(stream, key, first_line) WHERE c.run_pk = $1 "
                "AND c.stream = t.stream AND c.key = t.key "
                "AND c.first_line = t.first_line "
                "RETURNING c.stream, c.key, c.first_line, c.n, c.data",
                pk,
                *columns,
            )
            # Decoding, merging and encoding is NumPy work on up to COMPACT_BYTES: off the
            # event loop.
            with telemetry.span("merge chunks", count=len(deleted)):
                rows = await asyncio.to_thread(self._merged, deleted, plans)
            await conn.execute(
                """
                INSERT INTO series_chunks (run_pk, stream, key, first_line, n, data)
                SELECT $1, stream, key, first_line, n, data
                FROM unnest($2::text[], $3::text[], $4::int[], $5::int[], $6::bytea[])
                    AS t(stream, key, first_line, n, data)
                """,
                pk,
                *([row[i] for row in rows] for i in range(5)),
            )
        if not cut_short:
            await conn.execute("UPDATE runs SET uncompacted = 0 WHERE pk = $1", pk)

    @classmethod
    def _merged(
        cls, deleted: Sequence[asyncpg.Record], plans: dict[tuple[str, str], list[list[int]]]
    ) -> list[tuple[str, str, int, int, bytes]]:
        """The chunks that replace the ``deleted`` ones: each planned group merged and cut
        into blocks."""
        read = {
            (stream, key, first_line): Series.decode(data, n, first_line)
            for stream, key, first_line, n, data in deleted
        }
        rows = []
        for (stream, key), groups in plans.items():
            for group in groups:
                merged = Series.concat([read[stream, key, line] for line in group])
                rows += [
                    (stream, key, first, part.n, part.encode(first))
                    for first, part in cls.blocks(group[0], merged)
                ]
        return rows

    # Column count changes that make a round's writes a bulk load (thousands of new runs).
    BULK_CHANGES: ClassVar[int] = 100_000
    # Runs compacted in one round that are worth a log line.
    BULK_COMPACTIONS: ClassVar[int] = 100

    async def _after_bulk_load(self) -> None:
        """Clean up after a bulk load without waiting for autovacuum: the folded changes leave
        dead rows that every column read would wade through, filters and the budget panel need
        statistics that cover the new runs (without them, they read every run row by row), and
        index-only scans need the new rows marked all-visible (else each one reads the table)."""
        async with self.db.pool.acquire() as conn:
            # VACUUM can't run in a transaction, so not SET LOCAL: the pool resets the setting
            # when the connection goes back.
            await conn.execute("SET statement_timeout = 0")
            await conn.execute(
                "VACUUM (ANALYZE) project_key_changes, project_keys, runs, run_values, gpu_usage"
            )

    async def work(self) -> None:
        """One round of background work (D81), until there is none left: fold column count
        changes, compact chunks, purge deletes and remove expired rows and queued run files."""
        folded = 0
        while count := await values.fold(self.db.pool):
            folded += count
        if folded >= self.BULK_CHANGES:
            with telemetry.job("vacuum after a bulk load", count=folded):
                started = time.perf_counter()
                await self._after_bulk_load()
                log.info("vacuumed after a bulk load", duration_ms=telemetry.since(started))
        compacted, started = 0, time.perf_counter()
        while await self.compact():
            compacted += 1
        if compacted >= self.BULK_COMPACTIONS:
            log.info("many runs compacted", count=compacted, duration_ms=telemetry.since(started))
        while await self.purge():
            pass
        await self._cleanup()
        await self._purge_files()

    async def _work_loop(self) -> None:
        """Every replica does background work every ``WORK_INTERVAL``, or sooner when one of
        its requests leaves some."""
        failing: type[Exception] | None = None
        rounds = metrics.Loop("background work", self.WORK_INTERVAL)
        while True:
            self._work_wanted.clear()
            try:
                await self.work()
            except Exception as e:
                if type(e) is not failing:
                    log.exception("background work failed")
                failing = type(e)
            else:
                rounds.done()
                if failing is not None:
                    log.info("background work succeeds again")
                failing = None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._work_wanted.wait(), self.WORK_INTERVAL)

    # Seconds between readings of the gauges that are read here.
    MEASURE_INTERVAL: ClassVar[float] = 15.0

    async def measure(self) -> None:
        """Read the gauges (053). Those from the database are the same on every replica."""
        pool = self.db.pool
        idle = pool.get_idle_size()
        for state, count in (("idle", idle), ("used", pool.get_size() - idle)):
            metrics.CONNECTIONS.set(count, {"db.client.connection.state": state})
        metrics.CONNECTIONS_MAX.set(pool.get_max_size())
        metrics.DASHBOARDS.set(self.live.open)
        metrics.LIVE_QUEUE.set(self.relay.waiting)
        active, compaction, files, changes, oldest = await pool.fetchrow(
            """
            SELECT
                (SELECT count(*) FROM runs
                    WHERE state IN ('running', 'preempting') AND deleted_at IS NULL),
                (SELECT count(*) FROM runs WHERE uncompacted > 0 AND deleted_at IS NULL
                    AND (state NOT IN ('running', 'preempting') OR uncompacted >= $1)),
                (SELECT count(*) FROM run_file_purges),
                (SELECT count(*) FROM s3_outbox),
                (SELECT coalesce(extract(epoch FROM now() - min(created_at)), 0)::float8
                    FROM s3_outbox)
            """,
            self.COMPACT_AFTER,
        )
        metrics.Database.read(
            {
                "flock.runs.active": [Observation(active)],
                "flock.backlog.size": [
                    Observation(compaction, {"queue": "compaction"}),
                    Observation(files, {"queue": "run files to delete"}),
                    Observation(changes, {"queue": "S3 changes"}),
                ],
                "flock.backlog.age": [Observation(oldest, {"queue": "S3 changes"})],
            }
        )

    async def _measure_loop(self) -> None:
        failing = False
        rounds = metrics.Loop("read gauges", self.MEASURE_INTERVAL)
        while True:
            try:
                await self.measure()
            except Exception:
                if not failing:
                    log.exception("could not read the gauges")
                failing = True
            else:
                rounds.done()
                failing = False
            await asyncio.sleep(self.MEASURE_INTERVAL)

    async def flush(self) -> None:
        """Wait for background tasks, and do all background work there is (tests)."""
        while self._tasks:
            tasks = list(self._tasks)
            await asyncio.gather(*tasks, return_exceptions=True)
            self._tasks.difference_update(tasks)
        await self.accounts.flush()
        await self.work()
