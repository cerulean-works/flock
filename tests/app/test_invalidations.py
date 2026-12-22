"""The caches of credentials are dropped for changes, and only for changes (046, D303)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import asyncpg

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tests.app.conftest import FlockServer

CHANNELS = ("s3_invalidate", "flock_auth")


async def notifications(
    flock: FlockServer, change: Callable[[], Awaitable[object]]
) -> list[tuple[str, str]]:
    """What the database sends on ``CHANNELS`` while ``change`` runs."""
    sent: list[tuple[str, str]] = []
    done = asyncio.Event()

    def received(_conn: object, _pid: int, channel: str, payload: object) -> None:
        if payload == "test-done":
            done.set()
        else:
            sent.append((channel, str(payload)))

    conn = await asyncpg.connect(flock.store.db.dsn)
    try:
        for channel in CHANNELS:
            await conn.add_listener(channel, received)
        await change()
        # Notifications arrive in commit order, so everything before this one is in ``sent``.
        await flock.store.db.execute("SELECT pg_notify($1, 'test-done')", CHANNELS[0])
        await asyncio.wait_for(done.wait(), 10)
    finally:
        await conn.close()
    return sent


def test_background_work_with_nothing_to_do_drops_no_cache(flock: FlockServer) -> None:
    store = flock.store
    flock.call(store.flush())

    async def rounds() -> None:
        for _ in range(3):
            await store.work()

    assert flock.call(notifications(flock, rounds)) == []


def test_a_change_drops_the_caches_once_per_transaction(flock: FlockServer) -> None:
    db = flock.store.db
    user = flock.call(db.fetchval("SELECT min(pk) FROM users"))

    async def add_sessions() -> None:
        await db.execute(
            "INSERT INTO sessions (user_pk, refresh_hash, created_at, expires_at) "
            "SELECT $1, decode(md5(n::text), 'hex'), now(), now() + interval '1 day' "
            "FROM generate_series(1, 5) n",
            user,
        )

    async def expire_sessions() -> None:
        await db.execute("DELETE FROM sessions WHERE user_pk = $1", user)

    async def change_role() -> None:
        await db.execute("UPDATE users SET is_superadmin = is_superadmin WHERE pk = $1", user)

    assert flock.call(notifications(flock, add_sessions)) == [("flock_auth", "sessions")]
    assert flock.call(notifications(flock, expire_sessions)) == [("flock_auth", "sessions")]
    assert sorted(flock.call(notifications(flock, change_role))) == [
        ("flock_auth", "users"),
        ("s3_invalidate", "users"),
    ]


def test_deleting_an_org_drops_the_caches_for_what_cascades(flock: FlockServer) -> None:
    db = flock.store.db

    async def make() -> int:
        org = await db.fetchval(
            "INSERT INTO orgs (name, display_name, created_at, updated_at) "
            "VALUES ('gone', 'Gone', now(), now()) RETURNING pk"
        )
        await db.execute(
            "INSERT INTO memberships (user_pk, org_pk, role, created_at) "
            "SELECT min(pk), $1, 'member', now() FROM users",
            org,
        )
        await db.execute(
            "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at) "
            "SELECT 'FLKTEST' || n, (SELECT min(pk) FROM users), $1, 'k', false, now() "
            "FROM generate_series(1, 3) n",
            org,
        )
        return org

    org = flock.call(make())
    sent = flock.call(
        notifications(flock, lambda: db.execute("DELETE FROM orgs WHERE pk = $1", org))
    )
    assert sorted(sent) == [
        ("flock_auth", "memberships"),
        ("flock_auth", "orgs"),
        ("s3_invalidate", "memberships"),
        ("s3_invalidate", "orgs"),
        ("s3_invalidate", "s3_keys"),
    ]
