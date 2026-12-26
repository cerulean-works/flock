"""S3 access (D53-D57, D65, D69): org buckets, S3 keys, the key lifetimes orgs set, and the
objects the dashboard's file browser lists, deletes and presigns URLs for.

A provider issues the keys and enforces them (047, ``core/key_provider.py``). ``s3_keys`` is
Flock's record of the ones it asked for, whose foreign keys end them with their session or user,
and ``core/s3_sync.py`` tells the provider what changed. The org's two lifetimes live on ``Org``.
"""

import asyncio
import contextlib
import math
import re
import time
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Awaitable
from dataclasses import dataclass, replace
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import quote, urlsplit

import httpx
import orjson

from app.api.src import metrics, telemetry
from app.api.src.core.errors import BadGateway, Conflict, Forbidden, Invalid, NotFound
from app.api.src.core.key_provider import (
    Credential,
    ExpiryTooLong,
    KeyProvider,
    KeyRequest,
    ProviderError,
)
from app.api.src.core.s3_sync import S3Sync, principal_id, tenant_id
from app.api.src.s3_proxy import sigv4
from app.api.src.s3_proxy.upstream import DELETE_BATCH, Upstream, UpstreamError

if TYPE_CHECKING:
    import asyncpg

    from app.api.src.core.accounts import User
    from app.api.src.core.store import Org, Store

log = telemetry.logger(__name__)

# Lowercase letters, digits, hyphens and dots, starting and ending with a letter or digit.
BUCKET_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
# Endings S3 reserves for its own kinds of buckets.
RESERVED_SUFFIXES = ("-s3alias", "--ol-s3", ".mrap", "--x-s3", "--table-s3")
MIB = 1024 * 1024
# Types a preview may ask the proxy to answer with (``response-content-type``): never HTML, or
# anything else a browser would run as a page.
PREVIEW_TYPES = re.compile(
    r"image/(png|jpeg|gif|webp|svg\+xml)|application/pdf|text/plain|(video|audio)/[\w.+-]+"
)


@dataclass(frozen=True)
class Bucket:
    pk: int
    org: int | None  # None once the org is deleted
    name: str
    upstream_name: str
    created_at: float
    created_by: int | None
    deleted_at: float | None = None
    purged_at: float | None = None
    # "datasets" for the org's flock-datasets (D85), "models" for its flock-models (D97)
    managed: str | None = None


@dataclass(frozen=True)
class Key:
    """An S3 key. ``session`` or ``api_key`` is the credential an ephemeral key was exchanged
    for (a wandb key's only before D72); ``source`` names it (a machine or a wandb key)."""

    pk: int
    access_key_id: str
    user: int
    org: int
    name: str
    read_only: bool
    created_at: float
    expires_at: float | None
    session: int | None
    api_key: int | None
    last_used_at: float | None
    source: str | None = None

    @property
    def ephemeral(self) -> bool:
        return self.session is not None or self.api_key is not None


class TooMany(Exception):
    """A folder delete of more than ``S3.FOLDER_DELETE_LIMIT`` objects, refused (HTTP 409)."""

    def __init__(self, message: str, limit: int, command: str) -> None:
        super().__init__(message)
        self.message = message
        self.limit = limit
        self.command = command


class LeaseLost(Exception):
    """Another replica took over a purge whose lease ran out (D296)."""


class S3:
    """Buckets, keys and lifetimes."""

    NAME_LIMIT: ClassVar[int] = 63  # S3's limit on bucket names
    PK_DIGITS: ClassVar[int] = 5
    # The shortest lifetime an org may set, in seconds: clients renew keys 5 minutes early.
    MIN_TTL: ClassVar[int] = 600
    SWEEP_INTERVAL: ClassVar[float] = 3600.0
    # A purge that failed (the S3 server was down, say) is tried again this much later, and
    # every replica looks for work this often anyway, in case it missed a notification.
    PURGE_RETRY: ClassVar[float] = 60.0
    PURGE_CHANNEL: ClassVar[str] = "flock_s3_purge"
    # A purge holds its bucket's lease this long (D296), and renews it this often while the S3
    # server empties the bucket. A replica that dies frees its buckets when the lease runs out.
    PURGE_LEASE: ClassVar[float] = 300.0
    PURGE_RENEW: ClassVar[float] = 60.0
    # The file browser (D65, D69).
    OBJECT_PAGE: ClassVar[int] = 200
    FOLDER_DELETE_LIMIT: ClassVar[int] = 10_000
    BROWSER_KEY: ClassVar[str] = "browser"
    # A browser key is reused while it has this long left (or the URL's lifetime, if longer).
    BROWSER_KEY_MARGIN: ClassVar[int] = 900
    BROWSER_KEYS: ClassVar[int] = 10_000  # kept in memory, the least recently used going first
    URL_TTL: ClassVar[int] = 900  # uploads, downloads and previews
    LINK_TTL: ClassVar[int] = 3600  # "Copy presigned link"
    SINGLE_PUT_LIMIT: ClassVar[int] = 100 * MIB
    PART_SIZE: ClassVar[int] = 16 * MIB
    UPLOAD_LIMIT: ClassVar[int] = 50 * 1024 * MIB
    BUCKET_COLUMNS: ClassVar[str] = (
        "pk, org_pk, name, upstream_name, extract(epoch FROM created_at)::float8, created_by, "
        "extract(epoch FROM deleted_at)::float8, extract(epoch FROM purged_at)::float8, managed"
    )
    # The buckets of each org that Flock creates and owns (D85, D97), by kind, and the prefix
    # new bucket names can't start with, so Flock can add more of its own later.
    DATASETS: ClassVar[str] = "flock-datasets"
    MODELS: ClassVar[str] = "flock-models"
    RUNS: ClassVar[str] = "flock-runs"
    MANAGED: ClassVar[dict[str, str]] = {"datasets": DATASETS, "models": MODELS, "runs": RUNS}
    RESERVED_PREFIX: ClassVar[str] = "flock-"

    def __init__(self, store: Store, provider: KeyProvider) -> None:
        self.store = store
        self.settings = store.settings
        self.provider = provider
        self.sync = S3Sync(store, provider)
        self._upstream: Upstream | None = None
        # The browser key of each session and org. Only here, since its secret can't be read
        # back: after a restart, or on another replica, a session gets another.
        self._browser_keys: OrderedDict[tuple[int, int], Credential] = OrderedDict()
        self._browser_locks: weakref.WeakValueDictionary[tuple[int, int], asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )
        self._purge_wanted = asyncio.Event()
        self._unpurged: set[int] = set()  # buckets whose purge failed, which was logged
        self._tasks: list[asyncio.Task] = []
        self._notifying: set[asyncio.Task] = set()
        # A bucket deleted on any replica wakes every replica's purge (D81).
        store.bus.listen(self.PURGE_CHANNEL, lambda _: self._purge_wanted.set())

    async def load(self) -> None:
        prefix = self.settings.s3_bucket_prefix
        if prefix and not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", prefix):
            raise RuntimeError(
                "FLOCK_S3_BUCKET_PREFIX may only hold lowercase letters, digits, hyphens "
                "and dots, starting with a letter or digit"
            )
        if self.name_limit < 3:
            raise RuntimeError("FLOCK_S3_BUCKET_PREFIX leaves no room for bucket names")
        self._upstream = Upstream(self.settings)
        self.sync.start(
            await self.store.db.fetchval("SELECT value FROM meta WHERE key = 's3_key_secret'")
        )
        self._tasks.append(asyncio.create_task(self._purge_loop()))
        self._tasks.append(asyncio.create_task(self._sweep_loop()))

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        await self.sync.close()
        if self._upstream is not None:
            await self._upstream.close()
            self._upstream = None

    @property
    def upstream(self) -> Upstream:
        """The S3 server."""
        assert self._upstream is not None, "the store is not open"
        return self._upstream

    def config(self) -> dict[str, str]:
        """What clients need to reach S3 (``auth/config``'s ``s3``)."""
        return {"endpoint": self.settings.s3_public_url or "", "region": self.region}

    @property
    def region(self) -> str:
        return self.settings.s3_upstream_region

    # ------------------------------------------------------------------ lifetimes (D56)

    async def set_ttls(self, org: Org, fields: dict[str, Any]) -> None:
        """Change ``s3_ephemeral_ttl`` and/or ``s3_key_max_ttl`` (None: no maximum). The
        ephemeral lifetime can't exceed the maximum; lowering only the maximum below it lowers
        it too."""
        ephemeral = fields.get("s3_ephemeral_ttl", org.s3_ephemeral_ttl)
        maximum = fields.get("s3_key_max_ttl", org.s3_key_max_ttl)
        for value in (ephemeral, maximum):
            if value is not None and value < self.MIN_TTL:
                raise Invalid(f"key lifetimes must be at least {self.MIN_TTL} seconds")
            self._check_supported(value)
        if maximum is not None and ephemeral > maximum:
            if "s3_ephemeral_ttl" in fields:
                raise Invalid("the ephemeral key lifetime can't exceed the maximum key lifetime")
            ephemeral = maximum
        await self.store.db.execute(
            "UPDATE orgs SET s3_ephemeral_ttl = $2, s3_key_max_ttl = $3 WHERE pk = $1",
            org.pk,
            ephemeral,
            maximum,
        )
        changed = (ephemeral, maximum) != (org.s3_ephemeral_ttl, org.s3_key_max_ttl)
        org.s3_ephemeral_ttl, org.s3_key_max_ttl = ephemeral, maximum
        if changed:
            log.info(
                "S3 key lifetimes changed", org=org.name, ephemeral_ttl=ephemeral, max_ttl=maximum
            )

    # ------------------------------------------------------------------ keys (D55, D57, D60)

    def _check_supported(self, ttl: float | None) -> None:
        """Raises ``Invalid`` for a lifetime the provider's keys can't have. None is "no
        maximum" for an org, which the provider's own then applies to."""
        longest = self.provider.limits.max_ttl
        if longest is not None and ttl is not None and ttl > longest:
            raise Invalid(f"keys can live at most {longest:g} seconds on this server")

    async def _issue(
        self,
        user: User,
        org: Org,
        name: str,
        read_only: bool,
        ttl: float | None,
        session: int | None = None,
        api_key: int | None = None,
    ) -> tuple[Key, Credential]:
        """A key from the provider, recorded in ``s3_keys``."""
        request = KeyRequest(tenant_id(org.pk), principal_id(org.pk, user.pk), name, read_only, ttl)
        try:
            made = await self.sync.issue(org.pk, request)
        except ExpiryTooLong as e:
            raise Invalid(f"{org.name}'s keys can't live that long: {e}") from None
        except ProviderError as e:
            log.warning("could not issue an S3 key", org=org.name, user=user.pk, error=e)
            raise BadGateway("the S3 service can't issue keys now: try again in a moment") from None
        try:
            pk = await self.store.db.fetchval(
                "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, "
                "created_at, expires_at, session_pk, api_key_pk) VALUES "
                "($1, $2, $3, $4, $5, to_timestamp($6), to_timestamp($7), $8, $9) RETURNING pk",
                made.access_key_id,
                user.pk,
                org.pk,
                name,
                read_only,
                made.created_at,
                made.expires_at,
                session,
                api_key,
            )
        except BaseException:
            # Nothing would ever revoke a key with no row (the session it's for may have just
            # ended, say). Failing that, the comparison every 10 minutes finds it.
            log.warning(
                "S3 key could not be recorded, revoking it",
                org=org.name,
                user=user.pk,
                access_key_id=made.access_key_id,
            )
            with contextlib.suppress(Exception):
                await asyncio.shield(
                    asyncio.wait_for(
                        asyncio.gather(
                            self.provider.revoke([made.access_key_id]),
                            # Issuing it let the user in, who may have left the org meanwhile.
                            self.store.db.execute(
                                "SELECT s3_outbox_orgs(ARRAY[$1::bigint])", org.pk
                            ),
                            return_exceptions=True,
                        ),
                        self.sync.REVOKE_WAIT,
                    )
                )
            raise
        key = Key(
            pk, made.access_key_id, user.pk, org.pk, name, read_only, made.created_at,
            made.expires_at, session, api_key, None,
        )  # fmt: skip
        # Jobs fetch ephemeral keys all the time.
        (log.debug if key.ephemeral else log.info)(
            "S3 key issued",
            org=org.name,
            user=user.pk,
            access_key_id=key.access_key_id,
            read_only=read_only,
            ttl=ttl,
        )
        return key, made

    async def issue_ephemeral(
        self,
        user: User,
        org: Org,
        name: str,
        ttl: float | None = None,
        read_only: bool = False,
        session: int | None = None,
        api_key: int | None = None,
    ) -> tuple[Key, Credential]:
        """A key for the credential that asked (a session; a wandb key before D72), living ``ttl``
        seconds or the org's ephemeral lifetime, whichever is shorter. Returns it and what
        signs with it."""
        if ttl is not None and ttl <= 0:
            raise Invalid("ttl must be positive")
        lifetime = min(ttl, org.s3_ephemeral_ttl) if ttl is not None else org.s3_ephemeral_ttl
        return await self._issue(
            user, org, f"{name} (ephemeral)", read_only, lifetime, session, api_key
        )

    async def create_key(
        self, user: User, org: Org, name: str, read_only: bool, ttl: float | None
    ) -> tuple[Key, Credential]:
        """A long-lived key living ``ttl`` seconds (None: forever), within the org's maximum.
        Returns it and its credential, whose secret is shown only now."""
        maximum = org.s3_key_max_ttl
        if ttl is not None and ttl <= 0:
            raise Invalid("ttl must be positive")
        if maximum is not None and (ttl is None or ttl > maximum):
            raise Invalid(f"{org.name}'s keys can live at most {maximum} seconds")
        self._check_supported(math.inf if ttl is None else ttl)
        return await self._issue(user, org, name, read_only, ttl)

    async def expires_at(self, key: Key) -> float | None:
        """When the proxy stops taking ``key``: its expiry, or sooner if the org's maximum
        lifetime has been lowered since it was made."""
        maximum = await self.store.db.fetchval(
            "SELECT s3_key_max_ttl FROM orgs WHERE pk = $1 AND deleted_at IS NULL", key.org
        )
        ends = [t for t in (key.expires_at, maximum and key.created_at + maximum) if t]
        return min(ends) if ends else None

    async def keys(self, user: User) -> list[Key]:
        """``user``'s keys that still work, oldest first. When each was last used comes from the
        provider, or from what the proxies before it noted, when it can't be asked."""
        records = await self.store.db.fetch(
            "SELECT k.pk, k.access_key_id, k.user_pk, k.org_pk, k.name, k.read_only, "
            "extract(epoch FROM k.created_at)::float8, extract(epoch FROM k.expires_at)::float8, "
            "k.session_pk, k.api_key_pk, extract(epoch FROM k.last_used_at)::float8, "
            "coalesce(s.name, a.name) FROM s3_keys k "
            "LEFT JOIN sessions s ON s.pk = k.session_pk "
            "LEFT JOIN api_keys a ON a.pk = k.api_key_pk "
            "WHERE k.user_pk = $1 ORDER BY k.pk",
            user.pk,
        )
        now = time.time()
        keys = [Key(*record) for record in records]
        live = [k for k in keys if (ends := await self.expires_at(k)) is None or ends > now]
        usage = await self.sync.key_usage([k.access_key_id for k in live])
        found = [(k, usage.get(k.access_key_id)) for k in live]
        return [
            k if at is None else replace(k, last_used_at=max(at, k.last_used_at or at))
            for k, at in found
        ]

    async def delete_key(self, user: User, pk: int) -> None:
        """Revoke one of ``user``'s keys, waiting a little for the provider to hear of it."""
        deleted = await self.store.db.fetchval(
            "DELETE FROM s3_keys WHERE pk = $1 AND user_pk = $2 RETURNING access_key_id",
            pk,
            user.pk,
        )
        if deleted is None:
            raise NotFound(f"S3 key {pk} not found")
        log.info("S3 key revoked", user=user.pk, access_key_id=deleted)
        await self.sync.revoked(deleted)

    async def sweep(self) -> int:
        """Delete expired keys; returns how many."""
        deleted = await self.store.db.fetch(
            "DELETE FROM s3_keys WHERE expires_at <= now() RETURNING pk"
        )
        return len(deleted)

    async def _sweep_loop(self) -> None:
        rounds = metrics.Loop("sweep S3 keys", self.SWEEP_INTERVAL)
        while True:
            try:
                if swept := await self.sweep():
                    log.info("expired S3 keys deleted", count=swept)
                await self._forget_browser_keys()
                rounds.done()
            except Exception:
                log.exception("sweeping expired S3 keys failed")
            await asyncio.sleep(self.SWEEP_INTERVAL)

    # ------------------------------------------------------------------ buckets (D53)

    @property
    def name_limit(self) -> int:
        """The longest bucket name an org may use: S3's 63 characters, less the prefix and
        the org's ``00017-``."""
        return self.NAME_LIMIT - len(self.settings.s3_bucket_prefix) - self.PK_DIGITS - 1

    def check_name(self, name: str, reserved: bool = False) -> None:
        """Raises ``Invalid`` unless ``name`` is a bucket name S3 takes once prefixed, and (unless
        ``reserved``, for Flock's own buckets) doesn't start with ``flock-``."""
        if not reserved and name.startswith(self.RESERVED_PREFIX):
            raise Invalid(f"Names starting with {self.RESERVED_PREFIX} are reserved.")
        limit = self.name_limit
        if not 1 <= len(name) <= limit:
            raise Invalid(f"bucket names are 1 to {limit} characters")
        if not BUCKET_NAME.fullmatch(name):
            raise Invalid(
                "bucket names hold lowercase letters, digits, hyphens and dots, and start and "
                "end with a letter or digit"
            )
        if ".." in name or name.endswith(RESERVED_SUFFIXES):
            raise Invalid("bucket names can't hold two dots in a row or end like S3's own")

    def upstream_name(self, org: Org, name: str) -> str:
        return f"{self.settings.s3_bucket_prefix}{org.pk:0{self.PK_DIGITS}d}-{name}"

    async def buckets(self, org: Org, deleting: bool = False) -> list[Bucket]:
        """The org's buckets by name; with ``deleting``, also those deleted but not yet purged
        (whose names can't be used again until they are)."""
        gone = " OR (deleted_at IS NOT NULL AND purged_at IS NULL)" if deleting else ""
        records = await self.store.db.fetch(
            f"SELECT {self.BUCKET_COLUMNS} FROM s3_buckets "
            f"WHERE org_pk = $1 AND (deleted_at IS NULL{gone}) ORDER BY name, pk",
            org.pk,
        )
        return [Bucket(*record) for record in records]

    async def bucket(self, org: Org, name: str) -> Bucket:
        record = await self.store.db.fetchrow(
            f"SELECT {self.BUCKET_COLUMNS} FROM s3_buckets "
            "WHERE org_pk = $1 AND name = $2 AND deleted_at IS NULL",
            org.pk,
            name,
        )
        if record is None:
            raise NotFound(f"bucket {name} not found")
        return Bucket(*record)

    @staticmethod
    async def _event(
        conn: asyncpg.Connection, bucket: int, kind: str, user: int | None, detail: dict
    ) -> None:
        await conn.execute(
            "INSERT INTO s3_bucket_events (bucket_pk, kind, user_pk, at, detail) "
            "VALUES ($1, $2, $3, now(), $4::jsonb)",
            bucket,
            kind,
            user,
            orjson.dumps(detail).decode(),
        )

    async def create_bucket(self, org: Org, name: str, user: User, detail: dict) -> Bucket:
        """Create ``name`` in ``org``: the bucket upstream, then its row and event. If the S3
        server refuses, neither stays. ``detail`` says how it was asked for (see events).
        Keys reach the bucket once this returns (D308)."""
        self.check_name(name)
        await self.sync.check()
        bucket = await self._create(org, name, user.pk, detail)
        await self.sync.confirm(org.pk, f"Bucket {name} was created")
        return bucket

    async def _create(
        self, org: Org, name: str, user: int | None, detail: dict, managed: str | None = None
    ) -> Bucket:
        self.check_name(name, reserved=True)
        upstream_name = self.upstream_name(org, name)
        lock = "hashtextextended('s3:' || $1::text, 0)"
        async with self.store.db.pool.acquire() as conn:
            # A session lock, not a transaction's (D297): two creates of one name wait for each
            # other, and no transaction stays open while the S3 server answers.
            await conn.execute(f"SELECT pg_advisory_lock({lock})", upstream_name)
            try:
                return await self._create_locked(
                    conn, org, name, upstream_name, user, detail, managed
                )
            finally:
                # A broken connection has lost the lock already, and the pool resets the rest.
                with contextlib.suppress(Exception):
                    await conn.execute(f"SELECT pg_advisory_unlock({lock})", upstream_name)

    async def _create_locked(
        self,
        conn: asyncpg.Connection,
        org: Org,
        name: str,
        upstream_name: str,
        user: int | None,
        detail: dict,
        managed: str | None,
    ) -> Bucket:
        """``_create`` with the name's lock held: the bucket upstream first, then its row."""
        upstream = self.upstream
        taken = await conn.fetchval(
            "SELECT deleted_at IS NOT NULL FROM s3_buckets "
            "WHERE upstream_name = $1 AND purged_at IS NULL",
            upstream_name,
        )
        if taken is not None:
            raise Conflict(
                f"bucket {name} is still being deleted: try again in a moment"
                if taken
                else f"bucket {name} already exists"
            )
        if not await conn.fetchval(
            "SELECT true FROM orgs WHERE pk = $1 AND deleted_at IS NULL", org.pk
        ):
            raise NotFound(f"organization {org.name} not found")
        outside = Conflict(f"a bucket {upstream_name} exists on the S3 server, outside Flock")
        try:
            # Some servers answer creating a bucket that exists with a 200: look first, so a
            # bucket made outside Flock is never adopted.
            if await upstream.bucket_exists(upstream_name):
                raise outside
            await upstream.create_bucket(upstream_name)
        except UpstreamError as e:
            if e.code in ("BucketAlreadyExists", "BucketAlreadyOwnedByYou"):
                raise outside from None
            raise BadGateway(f"the S3 server refused to create the bucket: {e}") from None
        except httpx.HTTPError as e:
            raise BadGateway(f"the S3 server couldn't be reached: {e}") from None
        try:
            async with conn.transaction():
                # An org deleted meanwhile gets no bucket: its row couldn't go then.
                await self.store._lock_org(conn, org)
                record = await conn.fetchrow(
                    "INSERT INTO s3_buckets (org_pk, name, upstream_name, created_at, "
                    "created_by, managed) VALUES ($1, $2, $3, now(), $4, $5) "
                    f"RETURNING {self.BUCKET_COLUMNS}",
                    org.pk,
                    name,
                    upstream_name,
                    user,
                    managed,
                )
                assert record is not None
                bucket = Bucket(*record)
                await self._event(conn, bucket.pk, "created", user, detail)
        except BaseException:
            # No row: remove the empty bucket again, or the name would look taken outside
            # Flock. Nothing can write to it meanwhile, since no key reaches a bucket without
            # a row. Unless the row committed after all (the connection dropped during the
            # commit, say), or that can't be told: then the bucket stays.
            try:
                if not await self.store.db.fetchval(
                    "SELECT true FROM s3_buckets WHERE upstream_name = $1 AND purged_at IS NULL",
                    upstream_name,
                ):
                    await upstream.purge_bucket(upstream_name)
            except Exception as e:  # noqa: BLE001 - the first error is raised
                log.warning(
                    "could not remove a bucket that wasn't recorded",
                    org=org.name,
                    bucket=upstream_name,
                    error=e,
                )
            raise
        log.info("bucket created", org=org.name, bucket=name, managed=managed, user=user)
        return bucket

    async def delete_bucket(self, org: Org, name: str, user: User, detail: dict) -> None:
        """Delete ``name``: its name is free in the org at once, and the bucket is emptied and
        removed upstream in the background."""
        async with self.store.db.pool.acquire() as conn, conn.transaction():
            pk, managed = await conn.fetchrow(
                "SELECT pk, managed FROM s3_buckets "
                "WHERE org_pk = $1 AND name = $2 AND deleted_at IS NULL FOR UPDATE",
                org.pk,
                name,
            ) or (None, None)
            if pk is None:
                raise NotFound(f"bucket {name} not found")
            if managed is not None:
                raise Conflict(f"{name} is managed by Flock and can't be deleted")
            await conn.execute("UPDATE s3_buckets SET deleted_at = now() WHERE pk = $1", pk)
            await self._event(conn, pk, "deleted", user.pk, detail)
        log.info("bucket deleted", org=org.name, bucket=name, bucket_pk=pk, user=user.pk)
        self.purge_later()

    async def managed_bucket(self, org: Org, kind: str = "datasets") -> Bucket | None:
        """The org's live managed bucket of ``kind``, if it has one."""
        record = await self.store.db.fetchrow(
            f"SELECT {self.BUCKET_COLUMNS} FROM s3_buckets "
            "WHERE org_pk = $1 AND managed = $2 AND deleted_at IS NULL",
            org.pk,
            kind,
        )
        return Bucket(*record) if record is not None else None

    async def ensure_managed(self, org: Org, kind: str = "datasets") -> Bucket:
        """The org's managed bucket of ``kind`` (``flock-datasets``, D85, ``flock-models``, D97,
        or ``flock-runs``, D324), created if it has none: by Flock, with no user, its event saying
        ``via: flock``. A bucket of that name the org already has is marked managed instead. The S3
        service is told, but not waited for if it's down. Raises as ``create_bucket`` does
        otherwise."""
        if (found := await self.managed_bucket(org, kind)) is not None:
            return found
        name = self.MANAGED[kind]
        adopted = await self.store.db.fetchrow(
            "UPDATE s3_buckets SET managed = $3 "
            "WHERE org_pk = $1 AND name = $2 AND deleted_at IS NULL AND managed IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM s3_buckets WHERE org_pk = $1 AND managed = $3 "
            f"AND deleted_at IS NULL) RETURNING {self.BUCKET_COLUMNS}",
            org.pk,
            name,
            kind,
        )
        if adopted is not None:
            log.info("bucket became managed", org=org.name, bucket=name, managed=kind)
            await self.sync.prompt(org.pk)
            return Bucket(*adopted)
        try:
            created = await self._create(org, name, None, {"via": "flock"}, kind)
        except Conflict:
            # Another replica (or the startup pass) made it meanwhile.
            if (found := await self.managed_bucket(org, kind)) is not None:
                return found
            raise
        await self.sync.prompt(org.pk)
        return created

    async def ensure_every_managed(self, org: Org) -> None:
        """All of the org's managed buckets (at its creation). A failure is logged and leaves
        the org be: startup and the tabs try again."""
        for kind, name in self.MANAGED.items():
            try:
                await self.ensure_managed(org, kind)
            except BadGateway as e:
                log.warning("could not create a managed bucket", org=org.name, bucket=name, error=e)
            except Exception:
                log.exception("could not create a managed bucket", org=org.name, bucket=name)

    async def ensure_all_managed(self) -> None:
        """``ensure_managed`` for every org that lacks one of its buckets (at startup, in the
        background: orgs from before Flock made them). Failures are logged and left for
        the Datasets and Models tabs to retry."""
        for org in await self.store.orgs():
            await self.ensure_every_managed(org)

    async def delete_org_buckets(self, conn: asyncpg.Connection, org: Org) -> None:
        """Delete every bucket of ``org``, in ``conn``'s transaction (the org's deletion); call
        ``purge_later`` after it commits."""
        pks = await conn.fetch(
            "UPDATE s3_buckets SET deleted_at = now() "
            "WHERE org_pk = $1 AND deleted_at IS NULL RETURNING pk",
            org.pk,
        )
        for (pk,) in pks:
            await self._event(conn, pk, "deleted", None, {"via": "org", "org": org.name})

    async def events(self, org: Org, name: str) -> list[dict[str, Any]]:
        """What happened to the bucket ``name`` of ``org``, oldest first."""
        bucket = await self.bucket(org, name)
        records = await self.store.db.fetch(
            "SELECT kind, user_pk, extract(epoch FROM at)::float8, detail FROM s3_bucket_events "
            "WHERE bucket_pk = $1 ORDER BY pk",
            bucket.pk,
        )
        return [
            {"kind": kind, "user": user, "at": at, "detail": orjson.loads(detail)}
            for kind, user, at, detail in records
        ]

    def purge_later(self) -> None:
        """Wake the purge up, on every replica: deleted buckets get emptied and removed
        upstream."""
        self._purge_wanted.set()

        async def notify() -> None:
            with contextlib.suppress(Exception):
                await self.store.db.execute("SELECT pg_notify($1, '')", self.PURGE_CHANNEL)

        task = asyncio.get_running_loop().create_task(notify())
        self._notifying.add(task)
        task.add_done_callback(self._notifying.discard)

    async def purge(self) -> int:
        """Empty and remove upstream every deleted bucket not yet purged. Returns how many
        were; raises the first failure after trying them all. Each bucket is leased while it is
        purged (D296), so replicas purging at once take different ones, and a replica that
        dies mid-purge leaves the bucket to another once its lease runs out."""
        upstream = self.upstream
        failure: Exception | None = None
        purged = 0
        skipped: list[int] = []
        while True:
            claim = uuid.uuid4()
            async with self.store.db.pool.acquire() as conn, conn.transaction():
                record = await conn.fetchrow(
                    "SELECT b.pk, b.upstream_name FROM s3_buckets b "
                    "WHERE b.deleted_at IS NOT NULL AND b.purged_at IS NULL "
                    "AND b.pk <> ALL($1) AND NOT EXISTS (SELECT FROM s3_bucket_purges p "
                    "WHERE p.bucket_pk = b.pk AND p.until > now()) "
                    "ORDER BY b.pk LIMIT 1 FOR UPDATE OF b SKIP LOCKED",
                    skipped,
                )
                if record is None:
                    break
                pk, upstream_name = record
                # A lease another replica committed after this statement's snapshot isn't seen
                # above, but this upsert reads the latest row: then the bucket is theirs.
                leased = await conn.fetchval(
                    "INSERT INTO s3_bucket_purges (bucket_pk, claim, until) "
                    "VALUES ($1, $2, now() + make_interval(secs => $3)) "
                    "ON CONFLICT (bucket_pk) DO UPDATE SET claim = excluded.claim, "
                    "until = excluded.until WHERE s3_bucket_purges.until <= now() "
                    "RETURNING true",
                    pk,
                    claim,
                    self.PURGE_LEASE,
                )
            if not leased:
                skipped.append(pk)
                continue
            started = time.perf_counter()
            with telemetry.job("purge bucket", bucket=upstream_name, bucket_pk=pk) as span:
                try:
                    objects = await self._purge_leased(upstream, pk, upstream_name, claim)
                except LeaseLost:
                    log.warning("another replica took over the purge")
                    skipped.append(pk)
                    continue
                except asyncio.CancelledError:
                    # Stopped (a shutdown): free the bucket now rather than when the lease runs out.
                    await self._release_lease(pk, claim)
                    raise
                except Exception as e:  # noqa: BLE001 - raised after the other buckets are tried
                    telemetry.failed(span, e)
                    if pk not in self._unpurged:
                        self._unpurged.add(pk)
                        log.warning("could not purge bucket, trying again", error=e)
                    failure = failure or e
                    skipped.append(pk)
                    await self._release_lease(pk, claim)
                    continue
                async with self.store.db.pool.acquire() as conn, conn.transaction():
                    # Recorded only by the lease's holder: one that lost it leaves the record to
                    # the replica that took it over.
                    held = await conn.fetchval(
                        "DELETE FROM s3_bucket_purges WHERE bucket_pk = $1 AND claim = $2 "
                        "RETURNING true",
                        pk,
                        claim,
                    )
                    # A replica of the release before, which takes no lease, may have purged it.
                    if held and await conn.fetchval(
                        "UPDATE s3_buckets SET purged_at = now() "
                        "WHERE pk = $1 AND purged_at IS NULL RETURNING true",
                        pk,
                    ):
                        await self._event(
                            conn, pk, "purged", None, {"via": "purge", "objects": objects}
                        )
                if held:
                    log.info("bucket purged", count=objects, duration_ms=telemetry.since(started))
                    self._unpurged.discard(pk)
                    purged += 1
        if failure is not None:
            raise failure
        return purged

    async def _release_lease(self, pk: int, claim: uuid.UUID) -> None:
        """Give up the lease ``claim`` on bucket ``pk``, if it's still held (best effort)."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(
                self.store.db.execute(
                    "DELETE FROM s3_bucket_purges WHERE bucket_pk = $1 AND claim = $2", pk, claim
                ),
                5,
            )

    async def _purge_leased(
        self, upstream: Upstream, pk: int, upstream_name: str, claim: uuid.UUID
    ) -> int:
        """Purge the bucket ``pk`` with no transaction open, renewing its lease meanwhile.
        Raises ``LeaseLost`` (and stops) if another replica took the lease over."""
        work = asyncio.ensure_future(upstream.purge_bucket(upstream_name))
        try:
            while True:
                done, _ = await asyncio.wait({work}, timeout=self.PURGE_RENEW)
                if done:
                    return work.result()
                renewed = await self.store.db.fetchval(
                    "UPDATE s3_bucket_purges SET until = now() + make_interval(secs => $3) "
                    "WHERE bucket_pk = $1 AND claim = $2 RETURNING true",
                    pk,
                    claim,
                    self.PURGE_LEASE,
                )
                if not renewed:
                    raise LeaseLost(f"another replica took over purging {upstream_name}")
        finally:
            if not work.done():
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await work

    async def _purge_loop(self) -> None:
        """Purges after each deletion, at startup (resuming what a restart cut short), and again
        after ``PURGE_RETRY`` while purges fail."""
        failing: type[Exception] | None = None  # what was logged
        rounds = metrics.Loop("purge buckets", self.PURGE_RETRY)
        while True:
            self._purge_wanted.clear()
            try:
                await self.purge()
            except Exception as e:
                # Those two are logged with their bucket.
                if not isinstance(e, UpstreamError | httpx.HTTPError) and type(e) is not failing:
                    log.exception("purging deleted S3 buckets failed, trying again")
                failing = type(e)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._purge_wanted.wait(), self.PURGE_RETRY)
                continue
            rounds.done()
            failing = None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._purge_wanted.wait(), self.PURGE_RETRY)

    # ------------------------------------------------------------------ objects (D65, D67, D69)

    @staticmethod
    def check_key(key: str, folder: bool = False) -> None:
        """Raises ``Invalid`` unless ``key`` is an object key S3 takes (``folder``: one ending
        in ``/``)."""
        if not key or len(key.encode()) > 1024:
            raise Invalid("object keys are 1 to 1024 bytes")
        if folder and (not key.endswith("/") or key.startswith("/")):
            raise Invalid("folder names end with / and don't start with one")
        if any(ord(c) < 32 or ord(c) == 127 for c in key):
            raise Invalid("object keys can't hold control characters")

    @staticmethod
    async def call[T](call: Awaitable[T]) -> T:
        """An upstream call, its failures as ``BadGateway`` (and a missing bucket as 404)."""
        try:
            return await call
        except UpstreamError as e:
            if e.code == "NoSuchBucket":
                log.warning("a bucket is missing on the S3 server", error=e)
                raise NotFound("the bucket is missing on the S3 server") from None
            raise BadGateway(f"the S3 server refused: {e}") from None
        except httpx.HTTPError as e:
            raise BadGateway(f"the S3 server couldn't be reached: {e}") from None

    async def list_objects(
        self, org: Org, name: str, prefix: str, cursor: str | None, limit: int
    ) -> dict[str, Any]:
        """One level of ``name`` under ``prefix``: its folders (common prefixes) and objects, and
        the cursor of the next page. A folder's own marker (``prefix`` itself) isn't listed."""
        upstream = self.upstream
        bucket = await self.bucket(org, name)
        listing = await self.call(
            upstream.list_objects(bucket.upstream_name, prefix, "/", cursor, limit)
        )
        return {
            "prefix": prefix,
            "folders": listing.prefixes,
            "objects": [
                {
                    "key": o.key,
                    "size": o.size,
                    "last_modified": o.last_modified,
                    "etag": o.etag.strip('"'),
                }
                for o in listing.objects
                if o.key != prefix
            ],
            "cursor": listing.cursor,
        }

    async def head_object(self, org: Org, name: str, key: str) -> dict[str, Any]:
        """An object's details (D67), from a HEAD."""
        upstream = self.upstream
        self.check_key(key)
        bucket = await self.bucket(org, name)
        response = await self.call(upstream.head(bucket.upstream_name, key))
        if response is None:
            raise NotFound(f"object {key} not found")
        headers = response.headers
        modified = headers.get("last-modified")
        return {
            "key": key,
            "size": int(headers.get("content-length", 0)),
            "last_modified": parsedate_to_datetime(modified).timestamp() if modified else None,
            "etag": headers.get("etag", "").strip('"'),
            "content_type": headers.get("content-type"),
            "metadata": {
                header.removeprefix("x-amz-meta-"): value
                for header, value in headers.items()
                if header.startswith("x-amz-meta-")
            },
        }

    @staticmethod
    def _check_writable(bucket: Bucket) -> None:
        """Refuse generic writes to the managed buckets of models (D97, D109) and run files."""
        if bucket.managed == "models":
            raise Forbidden(
                "Files in flock-models change only through flock models push and the Models tab."
            )
        if bucket.managed == "runs":
            raise Forbidden("Files in flock-runs change only through the runs they belong to.")

    async def create_folder(self, org: Org, name: str, prefix: str) -> None:
        """The empty ``prefix`` object (ending in ``/``) that makes a folder show up."""
        upstream = self.upstream
        self.check_key(prefix, folder=True)
        bucket = await self.bucket(org, name)
        self._check_writable(bucket)
        await self.call(upstream.put_empty(bucket.upstream_name, prefix))
        log.info("folder created", org=org.name, bucket=name, path=prefix)

    async def delete_objects(
        self, org: Org, name: str, keys: list[str], prefixes: list[str]
    ) -> int:
        """Delete ``keys``, and every object under each of ``prefixes``; returns how many were
        asked to go. More than ``FOLDER_DELETE_LIMIT`` in all is refused before any is deleted,
        naming the CLI command that can do it."""
        upstream = self.upstream
        for key in keys:
            self.check_key(key)
        for prefix in prefixes:
            self.check_key(prefix, folder=True)
        bucket = await self.bucket(org, name)
        self._check_writable(bucket)
        limit = self.FOLDER_DELETE_LIMIT
        doomed = dict.fromkeys(keys)
        for prefix in prefixes:
            cursor = None
            while True:
                page = await self.call(
                    upstream.list_objects(bucket.upstream_name, prefix, None, cursor)
                )
                doomed.update(dict.fromkeys(o.key for o in page.objects))
                if len(doomed) > limit:
                    command = f"aws s3 rm --recursive s3://{name}/{prefix} --profile flock"
                    raise TooMany(
                        f"This would delete more than {limit:,} objects. Delete them from the "
                        f"command line instead with {command}",
                        limit,
                        command,
                    )
                cursor = page.cursor
                if cursor is None:
                    break
        listed = list(doomed)
        deleted = 0
        try:
            for start in range(0, len(listed), DELETE_BATCH):
                batch = listed[start : start + DELETE_BATCH]
                await self.call(upstream.delete_keys(bucket.upstream_name, batch))
                deleted += len(batch)
        finally:  # also when a later batch failed
            if deleted:
                log.info(
                    "objects deleted",
                    org=org.name,
                    bucket=name,
                    count=deleted,
                    requested=len(listed),
                    keys=keys[:10],
                    folders=prefixes[:10],
                )
        return len(listed)

    # ------------------------------------------------------------------ presigned URLs (D69)

    async def browser_key(
        self, user: User, org: Org, lifetime: float, session: int
    ) -> tuple[Credential, float | None]:
        """The browser key of this session and org: the one it has, if it still works for more
        than ``BROWSER_KEY_MARGIN`` seconds (or ``lifetime``, if longer), else a new one. Returns
        it and when it stops working."""
        name = (session, org.pk)
        lock = self._browser_locks.setdefault(name, asyncio.Lock())
        async with lock:  # a page asks for several URLs at once: one key for them all
            if (held := self._browser_keys.get(name)) is not None:
                record = await self.store.db.fetchrow(
                    "SELECT k.pk, k.access_key_id, k.user_pk, k.org_pk, k.name, k.read_only, "
                    "extract(epoch FROM k.created_at)::float8, "
                    "extract(epoch FROM k.expires_at)::float8, k.session_pk, k.api_key_pk, NULL "
                    "FROM s3_keys k WHERE k.access_key_id = $1",
                    held.access_key_id,
                )
                if record is not None:
                    ends = await self.expires_at(Key(*record))
                    if ends is None or ends - time.time() > max(self.BROWSER_KEY_MARGIN, lifetime):
                        if name in self._browser_keys:  # others may have pushed it out meanwhile
                            self._browser_keys.move_to_end(name)
                        return held, ends
                self._browser_keys.pop(name, None)  # revoked, or about to end
            key, made = await self.issue_ephemeral(user, org, self.BROWSER_KEY, session=session)
            self._browser_keys[name] = made
            while len(self._browser_keys) > self.BROWSER_KEYS:
                self._browser_keys.popitem(last=False)
            return made, await self.expires_at(key)

    async def _forget_browser_keys(self) -> None:
        """Drop the browser keys whose session has ended, or that expired: their rows are
        gone."""
        held = {made.access_key_id: name for name, made in self._browser_keys.items()}
        rows = await self.store.db.fetch(
            "SELECT access_key_id FROM s3_keys WHERE access_key_id = ANY($1)", list(held)
        )
        for akid in held.keys() - {akid for (akid,) in rows}:
            made = self._browser_keys.get(held[akid])
            if made is not None and made.access_key_id == akid:
                del self._browser_keys[held[akid]]

    def _presigned(
        self,
        key: Credential,
        method: str,
        bucket: str,
        object_key: str,
        params: list[tuple[str, str]],
        expires: int,
    ) -> str:
        """A URL to the S3 service for one request on an object."""
        public = urlsplit(key.endpoint)
        path = f"{public.path.rstrip('/')}/{sigv4.uri_encode(bucket, slash=False)}/"
        path += sigv4.uri_encode(object_key)
        query = sigv4.presign(
            method, public.netloc, path, params, key.access_key_id,
            key.secret_access_key, key.region, time.time(), expires,
        )  # fmt: skip
        return f"{public.scheme}://{public.netloc}{path}?{query}"

    async def presign(
        self,
        user: User,
        org: Org,
        name: str,
        body: dict[str, Any],
        session: int,
    ) -> dict[str, Any]:
        """Presigned URLs to the proxy for the browser (D69), signed with the browser key.

        ``body["method"]`` is ``get`` (with ``disposition``, ``link`` and ``content_type``),
        ``put`` (``size``), ``multipart`` (creates an upload of ``size`` bytes), ``parts``
        (``upload_id`` and the ``parts`` to sign), ``complete`` or ``abort`` (``upload_id``).
        """
        upstream = self.upstream
        method, object_key = body["method"], body["key"]
        self.check_key(object_key)
        bucket = await self.bucket(org, name)
        if method != "get":
            self._check_writable(bucket)
        if method == "abort":
            await self.call(
                upstream.abort_upload(bucket.upstream_name, object_key, body["upload_id"])
            )
            log.info("object upload aborted", org=org.name, bucket=name, path=object_key)
            return {}
        if method == "multipart":
            size = body.get("size")
            if not size or size <= 0:
                raise Invalid("a multipart upload needs the file's size")
            if size > self.UPLOAD_LIMIT:
                raise Invalid(
                    f"files over {self.UPLOAD_LIMIT // (1024 * MIB)} GiB can't be uploaded "
                    "here: use the command line (aws s3 cp)"
                )
            upload_id = await self.call(
                upstream.create_upload(bucket.upstream_name, object_key, body.get("content_type"))
            )
            log.info(
                "object upload started", org=org.name, bucket=name, path=object_key, bytes=size
            )
            return {
                "upload_id": upload_id,
                "part_size": self.PART_SIZE,
                "part_count": math.ceil(size / self.PART_SIZE),
            }
        if method == "put" and (body.get("size") or 0) > self.SINGLE_PUT_LIMIT:
            raise Invalid(f"files over {self.SINGLE_PUT_LIMIT // MIB} MiB are uploaded in parts")

        wanted = self.LINK_TTL if method == "get" and body.get("link") else self.URL_TTL
        key, ends = await self.browser_key(user, org, wanted, session)
        now = time.time()
        # A URL can't outlive its key: with an ephemeral lifetime this short, it lives less.
        expires = int(min(wanted, ends - now)) if ends is not None else wanted
        if expires < 60:
            raise Invalid("the browser's S3 key has too little time left: try again")

        def url(http: str, params: list[tuple[str, str]]) -> str:
            return self._presigned(key, http, name, object_key, params, expires)

        out: dict[str, Any] = {"expires_at": now + expires}
        if method == "get":
            filename = quote(object_key.rpartition("/")[2] or "download", safe="")
            disposition = "inline" if body.get("disposition") == "inline" else "attachment"
            params = [
                ("response-content-disposition", f"{disposition}; filename*=UTF-8''{filename}")
            ]
            content_type = body.get("content_type")
            if content_type is not None:
                if disposition != "inline" or not PREVIEW_TYPES.fullmatch(content_type):
                    raise Invalid(f"objects can't be shown as {content_type}")
                params.append(("response-content-type", content_type))
            out["url"] = url("GET", params)
            if body.get("link"):
                log.info(
                    "object link created",
                    org=org.name,
                    bucket=name,
                    path=object_key,
                    user=user.pk,
                    ttl=expires,
                )
        elif method == "put":
            out["url"] = url("PUT", [])
            log.info(
                "object upload started",
                org=org.name,
                bucket=name,
                path=object_key,
                bytes=body.get("size"),
            )
        elif method == "parts":
            upload_id = body["upload_id"]
            out["parts"] = {
                str(n): url("PUT", [("partNumber", str(n)), ("uploadId", upload_id)])
                for n in body["parts"]
            }
        elif method == "complete":
            out["url"] = url("POST", [("uploadId", body["upload_id"])])
        return out
