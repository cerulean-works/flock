"""Keeps the S3 service's idea of each org in step with Flock's (047, D305, D308)."""

import asyncio
import contextlib
import time
import weakref
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Sequence
from typing import TYPE_CHECKING, Any, ClassVar

from app.api.src import metrics, telemetry
from app.api.src.core.errors import BadGateway
from app.api.src.core.key_provider import (
    Applied,
    Credential,
    ExistingKey,
    ExpiryTooLong,
    Grant,
    Guard,
    KeyProvider,
    KeyRequest,
    NotPrepared,
    ProviderError,
    Refused,
    TenantBucket,
    TenantState,
    Unavailable,
    UnknownTenant,
)

if TYPE_CHECKING:
    import asyncpg

    from app.api.src.core.store import Store

log = telemetry.logger(__name__)

# What closes the buckets Flock owns (D97, D160), by their kind.
GUARDS = {
    "models": (
        Guard("", allow_delete=False, message="flock-models is written through flock models push"),
    ),
    "runs": (Guard("", allow_delete=False, message="flock-runs holds what runs uploaded"),),
    # Deletes are let through, so what a deleted project left can still be cleaned up.
    "datasets": (
        Guard("-projects/", allow_delete=True, message="{folder}/ isn't a project of this org"),
    ),
}

KEY_COLUMNS = (
    "k.access_key_id, k.org_pk, k.user_pk, k.name, k.read_only, "
    "extract(epoch FROM k.created_at)::float8, extract(epoch FROM k.expires_at)::float8"
)


def tenant_id(org_pk: int) -> str:
    return f"org:{org_pk}"


def principal_id(org_pk: int, user_pk: int) -> str:
    return f"{tenant_id(org_pk)}/user:{user_pk}"


def upload_grant(ulid: str) -> str:
    return f"upload:{ulid}"


def existing_key(record: Sequence[Any]) -> ExistingKey:
    """A row of ``KEY_COLUMNS``."""
    akid, org, user, *rest = record
    return ExistingKey(akid, tenant_id(org), principal_id(org, user), *rest)


async def read_state(
    conn: asyncpg.Connection, org_pk: int, version: int, keys: bool = False
) -> TenantState:
    """The org as the S3 service should know it, in ``conn``'s transaction (one snapshot);
    ``keys``: with the list of all its keys."""
    tenant = tenant_id(org_pk)
    org = await conn.fetchrow(
        "SELECT s3_key_max_ttl FROM orgs WHERE pk = $1 AND deleted_at IS NULL", org_pk
    )
    if org is None:
        return TenantState(tenant, version, deleted=True, keys=() if keys else None)
    # Members of any role, and super admins, who belong to every org (D19), once they have a
    # key here.
    users = await conn.fetch(
        "SELECT user_pk FROM memberships WHERE org_pk = $1 UNION "
        "SELECT k.user_pk FROM s3_keys k JOIN users u ON u.pk = k.user_pk "
        "WHERE k.org_pk = $1 AND u.is_superadmin ORDER BY 1",
        org_pk,
    )
    records = await conn.fetch(
        "SELECT name, upstream_name, extract(epoch FROM created_at)::float8, managed "
        "FROM s3_buckets WHERE org_pk = $1 AND deleted_at IS NULL ORDER BY name",
        org_pk,
    )
    buckets, managed = [], {}
    for name, upstream_name, created_at, kind in records:
        # Forks and blends name their sources by the bucket's upstream name (D172).
        alias = upstream_name if kind == "datasets" else None
        guards = GUARDS.get(kind, ())
        buckets.append(TenantBucket(name, upstream_name, alias, created_at, guards))
        managed[kind] = name
    grants = []
    if "datasets" in managed:
        projects = await conn.fetch(
            "SELECT pk FROM projects WHERE org_pk = $1 AND deleted_at IS NULL ORDER BY pk", org_pk
        )
        grants += [
            Grant(f"project:{pk}", None, managed["datasets"], f"-projects/{pk}/")
            for (pk,) in projects
        ]
    if "models" in managed:
        # An upload whose user is gone is nobody's: a grant for None would be everybody's.
        uploads = await conn.fetch(
            "SELECT u.ulid, u.user_pk, m.prefix FROM model_uploads u "
            "JOIN models m ON m.pk = u.model_pk WHERE m.org_pk = $1 AND m.deleted_at IS NULL "
            "AND u.state = 'open' AND u.user_pk IS NOT NULL ORDER BY u.pk",
            org_pk,
        )
        grants += [
            Grant(
                upload_grant(ulid),
                principal_id(org_pk, user),
                managed["models"],
                f"{prefix}/u/{ulid}/",
            )
            for ulid, user, prefix in uploads
        ]
    listed = None
    if keys:
        rows = await conn.fetch(
            "SELECT access_key_id FROM s3_keys WHERE org_pk = $1 ORDER BY pk", org_pk
        )
        listed = tuple(akid for (akid,) in rows)
    return TenantState(
        tenant,
        version,
        key_max_ttl=org[0],
        principals=tuple(principal_id(org_pk, user) for (user,) in users),
        buckets=tuple(buckets),
        grants=tuple(grants),
        keys=listed,
    )


class S3Sync:
    """Delivers ``s3_outbox`` to the provider, on every replica at once.

    What makes that safe, for orgs: rows are read, then a version is taken, then the state is
    read, then sent. A state with a higher version than another's was read after that one's rows
    were, so it holds their changes too, and it doesn't matter which arrives last. Rows added
    after the read stay for the next delivery. For keys: one that was revoked never comes back.

    No transaction is open while the provider answers (045).
    """

    CHANNEL: ClassVar[str] = "s3_outbox"
    BATCH: ClassVar[int] = 500  # rows taken at once, and keys sent in one call
    # Rows a replica took are left to it this long, then anyone's again (it may have died).
    LEASE: ClassVar[float] = 30.0
    POLL: ClassVar[float] = 15.0  # looks for work this often, whatever was notified
    # Seconds between tries while the provider is down, doubling from the first to the second.
    RETRY: ClassVar[tuple[float, float]] = (0.5, 10.0)
    REFUSED_RETRY: ClassVar[tuple[float, float]] = (5.0, 600.0)  # the same for a refused row
    FULL_EVERY: ClassVar[float] = 600.0
    ORGS_AT_ONCE: ClassVar[int] = 4
    PROMPT: ClassVar[float] = 2.0  # how long ``prompt`` tries
    REVOKE_WAIT: ClassVar[float] = 5.0

    def __init__(self, store: Store, provider: KeyProvider) -> None:
        self.store = store
        self.provider = provider
        self.secret = ""  # what secrets of keys made by earlier releases are derived from
        self.filled = asyncio.Event()  # the first fill, by this process, is complete
        self._wanted = asyncio.Event()
        self._recovered = asyncio.Event()
        self._down = False
        self._tasks: list[asyncio.Task] = []
        self._locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()
        store.bus.listen(self.CHANNEL, lambda _: self._wanted.set())
        store.bus.on_reset(self._wanted.set)  # it may have missed a notification

    def start(self, secret: str) -> None:
        self.secret = secret
        self._tasks = [
            asyncio.create_task(self._deliver_loop()),
            asyncio.create_task(self._full_loop()),
        ]

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        await self.provider.close()

    async def _ask[T](self, call: Coroutine[Any, Any, T]) -> T:
        """A call to the provider, noting whether it could be reached."""
        try:
            answer = await call
        except Unavailable as e:
            if not self._down:
                log.warning("changes to S3 access wait", error=e)
            self._down = True
            raise
        except Refused:
            self._reached()
            raise
        self._reached()
        return answer

    def _reached(self) -> None:
        if self._down:
            log.info("the S3 service answers again")
            self._down = False
            self._recovered.set()

    # ------------------------------------------------------------------ for requests

    async def check(self) -> None:
        """Raises ``BadGateway`` unless the provider can take changes: call it before a change
        that ``confirm`` waits for."""
        try:
            await self._ask(self.provider.check())
        except ProviderError as e:
            log.warning("refused a change to S3 access", error=e)
            raise BadGateway("the S3 service can't be reached, so nothing was changed") from None

    async def confirm(self, org_pk: int, done: str) -> None:
        """Return once the provider has the org's committed changes. ``BadGateway`` if it can't
        be told now: ``done`` says what was changed, which it hears of later."""
        try:
            await self._settle_org(org_pk)
        except ProviderError as e:
            log.warning("a change waits for the S3 service", org_pk=org_pk, error=e)
            raise BadGateway(
                f"{done}, but the S3 service couldn't be told yet. It will be as soon as it "
                "answers."
            ) from None

    async def prompt(self, org_pk: int) -> None:
        """Try to deliver the org's changes now. The outbox carries on if that fails."""
        if self._down:
            return
        try:
            async with asyncio.timeout(self.PROMPT):
                await self._settle_org(org_pk)
        except (ProviderError, TimeoutError) as e:
            log.warning("a change waits for the S3 service", org_pk=org_pk, error=e)

    async def revoked(self, access_key_id: str) -> None:
        """Wait up to ``REVOKE_WAIT`` for the provider to hear that a key is gone."""
        try:
            async with asyncio.timeout(self.REVOKE_WAIT):
                await self._settle_keys([access_key_id])
        except (ProviderError, TimeoutError) as e:
            log.warning(
                "revoking an S3 key waits for the S3 service", access_key_id=access_key_id, error=e
            )

    async def issue(self, org_pk: int, request: KeyRequest) -> Credential:
        """A new key. If the provider is behind on the org (or was never prepared), it's brought
        up to date first."""
        for _ in range(2):  # it may have neither the secret nor the org
            try:
                (credential,) = await self._ask(self.provider.issue(request))
            except NotPrepared:
                await self._ask(self.provider.prepare(self.secret))
            except UnknownTenant, ExpiryTooLong:
                await self._put(org_pk)
            else:
                return credential
        (credential,) = await self._ask(self.provider.issue(request))
        return credential

    # ------------------------------------------------------------------ delivery

    async def _put(self, org_pk: int, keys: bool = False) -> tuple[Applied, bool]:
        """Send the org's state. Also returns whether changes to it were still on their way when
        it was read."""
        version = await self.store.db.fetchval("SELECT nextval('s3_tenant_version')")
        # The snapshot is taken by the first query in the transaction, so after the version.
        async with (
            self.store.db.pool.acquire() as conn,
            conn.transaction(isolation="repeatable_read", readonly=True),
        ):
            state = await read_state(conn, org_pk, version, keys)
            pending = await conn.fetchval(
                "SELECT EXISTS (SELECT FROM s3_outbox WHERE org_pk = $1)", org_pk
            )
        return await self._ask(self.provider.put_tenant(state)), pending

    async def _settle_org(self, org_pk: int) -> None:
        """Deliver every change to the org committed so far (keys aside). Returns once the
        provider has confirmed them, to this process or another."""
        lock = self._locks.setdefault(org_pk, asyncio.Lock())
        async with lock:  # one delivery serves everyone who waited for the one before
            pks = await self.store.db.fetchval(
                "SELECT array_agg(pk) FROM s3_outbox WHERE org_pk = $1 AND access_key_id IS NULL",
                org_pk,
            )
            if pks:
                applied, _ = await self._put(org_pk)
                await self._delete(pks)
                if changed := {kind: n for kind, n in applied.changed.items() if n}:
                    log.info("S3 access changed", org_pk=org_pk, changed=changed)

    async def _settle_keys(self, access_key_ids: Sequence[str]) -> None:
        """Deliver what became of these keys: those that exist are adopted, others revoked. One
        the provider refuses doesn't keep the others from being revoked."""
        try:
            await self._settle_batch(access_key_ids)
        except Refused:
            half = len(access_key_ids) // 2
            if not half:
                raise
            refused = None
            for part in (access_key_ids[:half], access_key_ids[half:]):
                try:
                    await self._settle_keys(part)
                except Refused as e:
                    refused = e
            if refused is not None:
                raise refused from None

    async def _settle_batch(self, access_key_ids: Sequence[str]) -> None:
        db = self.store.db
        pks = await db.fetchval(
            "SELECT array_agg(pk) FROM s3_outbox WHERE access_key_id = ANY($1)", access_key_ids
        )
        if not pks:
            return
        records = await db.fetch(
            f"SELECT {KEY_COLUMNS} FROM s3_keys k JOIN orgs o ON o.pk = k.org_pk "
            "WHERE k.access_key_id = ANY($1) AND o.deleted_at IS NULL",
            access_key_ids,
        )
        there = {record[0] for record in records}
        gone = [akid for akid in dict.fromkeys(access_key_ids) if akid not in there]
        if gone:
            await self._ask(self.provider.revoke(gone))
            log.debug("the S3 service revoked keys", count=len(gone))
        if records:
            await self._adopt(records)
        await self._delete(pks)

    async def _adopt(self, records: Sequence[Any]) -> int:
        keys = [existing_key(record) for record in records]
        try:
            return await self._ask(self.provider.adopt(keys))
        except UnknownTenant:  # an org so new that its own row isn't delivered yet
            for org_pk in dict.fromkeys(record[1] for record in records):
                await self._put(org_pk)
            return await self._ask(self.provider.adopt(keys))

    async def _delete(self, pks: Iterable[int]) -> None:
        """Remove delivered rows: the ones read before, and none added since."""
        await self.store.db.execute("DELETE FROM s3_outbox WHERE pk = ANY($1)", list(pks))

    async def deliver(self) -> int:
        """Deliver a batch of the outbox; returns how many rows it took. Raises ``Unavailable``
        when the provider is down. Rows it refuses are tried again later and later."""
        rows = await self.store.db.fetch(
            "UPDATE s3_outbox SET due_at = now() + make_interval(secs => $1) WHERE pk IN "
            "(SELECT pk FROM s3_outbox WHERE due_at <= now() ORDER BY pk LIMIT $2 "
            "FOR UPDATE SKIP LOCKED) RETURNING pk, org_pk, access_key_id",
            self.LEASE,
            self.BATCH,
        )
        if rows:
            with telemetry.job("deliver S3 changes", count=len(rows)):
                started = time.perf_counter()
                await self._deliver(rows)
                log.debug("S3 changes delivered", duration_ms=telemetry.since(started))
        return len(rows)

    async def _deliver(self, rows: Sequence[Any]) -> None:
        orgs: dict[int, list[int]] = {}
        keys: dict[int, dict[str, list[int]]] = {}
        for pk, org_pk, akid in rows:
            if akid is None:
                orgs.setdefault(org_pk, []).append(pk)
            else:
                keys.setdefault(org_pk, {}).setdefault(akid, []).append(pk)
        limit = asyncio.Semaphore(self.ORGS_AT_ONCE)
        failures: list[Exception] = []

        async def settle(
            org_pk: int, pks: Sequence[int], call: Callable[[], Awaitable[None]]
        ) -> None:
            async with limit:
                if failures:  # the rest would fail too
                    return
                try:
                    await call()
                except Refused as e:
                    log.error(
                        "the S3 service refused a change, trying again later",
                        org_pk=org_pk,
                        error=e,
                    )
                    await self._defer(pks)
                except Exception as e:  # noqa: BLE001 - raised below
                    failures.append(e)

        try:
            # Orgs first: a new org's keys need it. One org's refused keys don't hold up others'.
            await asyncio.gather(
                *(
                    settle(org_pk, pks, lambda org_pk=org_pk: self._settle_org(org_pk))
                    for org_pk, pks in orgs.items()
                )
            )
            await asyncio.gather(
                *(
                    settle(
                        org_pk,
                        [pk for pks in ids.values() for pk in pks],
                        lambda ids=ids: self._settle_keys(list(ids)),
                    )
                    for org_pk, ids in keys.items()
                )
            )
        except asyncio.CancelledError:  # a shutdown: another replica needn't wait for the lease
            with contextlib.suppress(Exception):
                await self._release(rows)
            raise
        if failures:
            await self._release(rows)
            raise failures[0]

    async def _release(self, rows: Sequence[Any]) -> None:
        await self.store.db.execute(
            "UPDATE s3_outbox SET due_at = now() WHERE pk = ANY($1) AND attempts = 0",
            [pk for pk, *_ in rows],
        )

    async def _defer(self, pks: Sequence[int]) -> None:
        start, longest = self.REFUSED_RETRY
        await self.store.db.execute(
            "UPDATE s3_outbox SET attempts = attempts + 1, "
            "due_at = now() + make_interval(secs => least($2 * 2 ^ least(attempts, 20), $3)) "
            "WHERE pk = ANY($1)",
            list(pks),
            start,
            longest,
        )

    async def _deliver_loop(self) -> None:
        delay, longest = self.RETRY
        failing: type[Exception] | None = None  # what was logged, until it works again
        rounds = metrics.Loop("deliver S3 changes", self.POLL)
        while True:
            self._wanted.clear()
            self._recovered.clear()
            try:
                while await self.deliver():
                    delay = self.RETRY[0]
            except Exception as e:
                # Unavailable was logged when it began.
                if not isinstance(e, Unavailable) and type(e) is not failing:
                    failing = type(e)
                    log.exception("delivering changes to the S3 service failed")
                # Not woken by new rows, which would only fail too.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._recovered.wait(), delay)
                delay = min(delay * 2, longest)
                continue
            rounds.done()
            if failing is not None:
                failing = None
                log.info("changes are delivered to the S3 service again")
            delay = self.RETRY[0]
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wanted.wait(), self.POLL)

    # ------------------------------------------------------------------ everything

    async def fill(self) -> None:
        """Send everything: the secret, every org, then every key, then say that's all (047,
        section 5). Anything that fails ends it, since the proxies serve once it's complete."""
        started = time.perf_counter()
        await self._ask(self.provider.prepare(self.secret))
        orgs = await self.store.db.fetch("SELECT pk FROM orgs ORDER BY pk")
        for (org_pk,) in orgs:
            await self._put(org_pk)
        keys = await self._adopt_all()
        await self._confirm_data()
        self.filled.set()
        log.info(
            "the S3 service has all orgs",
            count=len(orgs),
            new_keys=keys,
            duration_ms=telemetry.since(started),
        )

    async def _confirm_data(self) -> None:
        """Say that the provider has everything as of now, once it has what the outbox holds:
        after a rollback or an outage, the revocations of its time."""
        waiting = await self.store.db.fetchval("SELECT max(pk) FROM s3_outbox")
        while await self.store.db.fetchval(
            "SELECT EXISTS (SELECT FROM s3_outbox WHERE pk <= $1 AND attempts = 0)", waiting
        ):
            if not await self.deliver():  # another delivery has them
                await asyncio.sleep(0.1)
        await self._ask(self.provider.ready())

    async def _adopt_all(self, pending: bool = True) -> int:
        """Send every live key, in batches; returns how many the provider didn't have. Without
        ``pending``, keys the outbox is about to deliver are left out."""
        skip = (
            ""
            if pending
            else "AND NOT EXISTS (SELECT FROM s3_outbox x WHERE x.access_key_id = k.access_key_id)"
        )
        added, last = 0, 0
        while True:
            records = await self.store.db.fetch(
                f"SELECT {KEY_COLUMNS}, k.pk FROM s3_keys k JOIN orgs o ON o.pk = k.org_pk "
                "WHERE k.pk > $1 AND o.deleted_at IS NULL "
                f"AND (k.expires_at IS NULL OR k.expires_at > now()) {skip} "
                "ORDER BY k.pk LIMIT $2",
                last,
                self.BATCH,
            )
            if not records:
                return added
            last = records[-1][-1]
            added += await self._adopt([tuple(record)[:-1] for record in records])

    async def compare(self) -> None:
        """Send every org again, with the list of its keys, and every key. That repairs any
        difference, which is logged: the outbox should have left none. Then it confirms the
        data, which proxies that start want to be recent."""
        complete = True
        for (org_pk,) in await self.store.db.fetch("SELECT pk FROM orgs ORDER BY pk"):
            try:
                await self._settle_org(org_pk)
                for _ in range(3):  # a newer state, sent meanwhile, had no keys to compare
                    applied, pending = await self._put(org_pk, keys=True)
                    if applied.applied:
                        break
                else:
                    complete = False
            except Refused as e:
                log.error("the S3 service refused the state of an org", org_pk=org_pk, error=e)
                complete = False
                continue
            changed = {kind: n for kind, n in applied.changed.items() if n}
            if changed and not pending:  # else a change just made may be all it is
                log.warning("the S3 service had drifted", org_pk=org_pk, changed=changed)
        if added := await self._adopt_all(pending=False):
            log.warning("the S3 service was missing keys", count=added)
        if complete:
            await self._confirm_data()

    async def _claim_compare(self) -> bool:
        """Whether this replica compares now: one does, every ``FULL_EVERY``."""
        return bool(
            await self.store.db.fetchval(
                "INSERT INTO meta (key, value) "
                "VALUES ('s3_compared_at', extract(epoch FROM now())::text) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value "
                "WHERE meta.value::float8 <= extract(epoch FROM now()) - $1 RETURNING true",
                self.FULL_EVERY,
            )
        )

    async def _full_loop(self) -> None:
        delay, longest = self.RETRY
        failing: type[Exception] | None = None  # what was logged
        rounds = metrics.Loop("compare with the S3 service", self.FULL_EVERY / 10)
        while not self.filled.is_set():
            with telemetry.job("fill the S3 service") as span:
                try:
                    await self.fill()
                    break
                except Exception as e:
                    telemetry.failed(span, e)
                    if type(e) is not failing:
                        failing = type(e)
                        log.warning(
                            "couldn't send everything to the S3 service, trying again",
                            exc_info=not isinstance(e, ProviderError),
                            error=e,
                        )
            await asyncio.sleep(delay)
            delay = min(delay * 2, longest)
        while True:
            await asyncio.sleep(self.FULL_EVERY / 10)
            try:
                if not await self._claim_compare():
                    rounds.done()
                    continue
            except Exception:
                log.exception("could not claim the comparison with the S3 service")
                continue
            with telemetry.job("compare with the S3 service") as span:
                started = time.perf_counter()
                try:
                    await self.compare()
                    rounds.done()
                    log.debug("compared with the S3 service", duration_ms=telemetry.since(started))
                except Unavailable as e:
                    telemetry.failed(span, e)
                    # Logged when it began. The next round is anyone's, not ten minutes away.
                    with contextlib.suppress(Exception):
                        await self.store.db.execute("DELETE FROM meta WHERE key = 's3_compared_at'")
                except Exception as e:
                    telemetry.failed(span, e)
                    log.exception("comparing with the S3 service failed")

    # ------------------------------------------------------------------ usage

    async def key_usage(self, access_key_ids: Sequence[str]) -> dict[str, float | None]:
        """When keys were last used; empty if that can't be read now."""
        if not access_key_ids:
            return {}
        try:
            async with asyncio.timeout(self.PROMPT):
                return await self._ask(self.provider.key_usage(access_key_ids))
        except (ProviderError, TimeoutError) as e:
            log.warning("couldn't read when S3 keys were last used", error=e)
            return {}

    async def upload_usage(self, org_pk: int, ulids: Sequence[str]) -> dict[str, float]:
        """When the uploads that were written to last were; raises ``ProviderError``."""
        usage = await self._ask(
            self.provider.grant_usage(tenant_id(org_pk), [upload_grant(u) for u in ulids])
        )
        used = ((ulid, usage.get(upload_grant(ulid))) for ulid in ulids)
        return {ulid: at for ulid, at in used if at is not None}
