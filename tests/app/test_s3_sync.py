"""Keeping the S3 service in step with Flock (047, D305, D308, D309): what each change makes of
its copy, outages, replicas, and the calls that wait for it. The service here is
``FakeS3Admin``, spoken to over the same HTTP as the real one."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import asyncpg
import httpx
import pytest

from app.api.src.core.s3_sync import S3Sync
from tests.app.utils import cli_login

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests.app.conftest import Client, Flocks, FlockServer, User
    from tests.app.fake_s3_admin import FakeS3Admin

CREDENTIALS = "/api/v1/s3/credentials"
KEYS = "/api/v1/me/s3-keys"
BUCKETS = "/api/v1/orgs/flock/buckets"
MODELS = "/api/v1/orgs/flock/models"
DAY = 86400
# What an upload declares: the smallest model there is.
FILES = [
    {"path": "config.json", "size": 2},
    {"path": "flock.json", "size": 2},
    {"path": "model.safetensors", "size": 100},
]


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retries without the waits."""
    monkeypatch.setattr(S3Sync, "RETRY", (0.02, 0.1))
    monkeypatch.setattr(S3Sync, "REVOKE_WAIT", 0.5)


@pytest.fixture
def admin(flock: FlockServer) -> FakeS3Admin:
    return flock.s3_admin


@pytest.fixture
def alice(flock: FlockServer) -> User:
    return flock.add_user("alice@lab.test")


def web(flock: FlockServer, user: User) -> Client:
    return flock.client(token=user.signup["access_token"])


def fetchval(flock: FlockServer, query: str, *args: Any) -> Any:
    return flock.call(flock.store.db.fetchval(query, *args))


def execute(flock: FlockServer, query: str, *args: Any) -> None:
    flock.call(flock.store.db.execute(query, *args))


def new_key(client: Client, **body: Any) -> str:
    got = client.post(CREDENTIALS, body)
    assert got.status == 200, got.body
    return got.json()["access_key_id"]


def tenant(flock: FlockServer, org: str = "flock") -> str:
    return f"org:{flock.call(flock.store.org(org)).pk}"


@pytest.fixture
def settled(wait_for: Callable[..., Any]) -> Callable[[FlockServer], None]:
    """Waits until every change was delivered."""

    def wait(flock: FlockServer) -> None:
        wait_for(lambda: not fetchval(flock, "SELECT count(*) FROM s3_outbox"), interval=0.01)

    return wait


class Gate:
    """Holds calls to ``path`` that ``pick`` picks, until opened."""

    def __init__(
        self, admin: FakeS3Admin, path: str, pick: Callable[[Any], bool] = lambda _: True
    ) -> None:
        self.held = threading.Semaphore(0)
        self.open = threading.Event()

        def before(name: str, body: Any) -> None:
            if name == path and not self.open.is_set() and pick(body):
                self.held.release()
                assert self.open.wait(20)

        admin.before = before

    def wait(self) -> None:
        """Until a call is held."""
        assert self.held.acquire(timeout=10)


# ---------------------------------------------------------------------- what an org looks like


def test_an_org_s_state(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    api = flock.client()
    assert alice.api.post("/api/v1/projects", {"entity": "flock", "name": "p"}).status == 201
    assert api.post(BUCKETS, {"name": "data"}).status == 201
    upload = alice.api.post(f"{MODELS}/m/uploads", {"files": FILES}).json()
    settled(flock)
    name = tenant(flock)
    org = int(name.partition(":")[2])
    held = admin.tenants[name]
    assert not held.deleted and held.key_max_ttl == 30 * DAY
    root = fetchval(flock, "SELECT pk FROM users WHERE is_superadmin")
    assert held.principals == {f"{name}/user:{alice.id}", f"{name}/user:{root}"}

    def upstream(bucket: str) -> str:
        return f"{flock.bucket_prefix}{org:05d}-{bucket}"

    assert sorted(held.buckets) == ["data", "flock-datasets", "flock-models", "flock-runs"]
    datasets, models, data = (held.buckets[b] for b in ("flock-datasets", "flock-models", "data"))
    assert data["upstream_name"] == upstream("data")
    assert data["alias"] is None and data["guards"] == []
    # Forks name their sources by the upstream name (D172).
    assert datasets["alias"] == datasets["upstream_name"] == upstream("flock-datasets")
    assert datasets["guards"] == [
        {
            "prefix": "-projects/",
            "allow_delete": True,
            "message": "{folder}/ isn't a project of this org",
        }
    ]
    assert models["alias"] is None
    assert models["guards"] == [
        {
            "prefix": "",
            "allow_delete": False,
            "message": "flock-models is written through flock models push",
        }
    ]
    project = fetchval(flock, "SELECT pk FROM projects")
    assert held.grants == {
        f"project:{project}": {
            "id": f"project:{project}",
            "principal": None,
            "bucket": "flock-datasets",
            "prefix": f"-projects/{project}/",
        },
        f"upload:{upload['ulid']}": {
            "id": f"upload:{upload['ulid']}",
            "principal": f"{name}/user:{alice.id}",
            "bucket": "flock-models",
            "prefix": upload["prefix"],
        },
    }

    # Each of them goes when it ends.
    assert alice.api.delete(f"{MODELS}/m/uploads/{upload['ulid']}").status in (200, 204)
    assert f"upload:{upload['ulid']}" not in admin.tenants[name].grants
    assert api.delete("/api/v1/projects/flock/p").status == 204
    assert api.delete(f"{BUCKETS}/data").status in (200, 202, 204)
    settled(flock)
    assert admin.tenants[name].grants == {}
    assert sorted(admin.tenants[name].buckets) == ["flock-datasets", "flock-models", "flock-runs"]
    assert api.patch("/api/v1/orgs/flock", {"s3_key_max_ttl": None}).status == 200
    settled(flock)
    assert admin.tenants[name].key_max_ttl is None


def test_an_upload_without_a_user_is_nobody_s(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    """Not everybody's, which a grant without a principal would be."""
    assert alice.api.post(f"{MODELS}/m/uploads", {"files": FILES}).status == 201
    assert admin.tenants[tenant(flock)].grants
    assert flock.client().delete(f"/api/v1/users/{alice.id}").status == 204
    settled(flock)
    assert fetchval(flock, "SELECT state FROM model_uploads WHERE user_pk IS NULL") == "open"
    assert admin.tenants[tenant(flock)].grants == {}


def test_super_admins_count_where_they_have_a_key(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    api = flock.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    settled(flock)
    lab = tenant(flock, "lab")
    principal = f"{lab}/user:{alice.id}"
    assert principal not in admin.tenants[lab].principals
    assert api.patch(f"/api/v1/users/{alice.id}", {"is_superadmin": True}).status == 200
    key = new_key(alice.api, org="lab")
    settled(flock)
    assert principal in admin.tenants[lab].principals and admin.works(key)
    assert api.patch(f"/api/v1/users/{alice.id}", {"is_superadmin": False}).status == 200
    settled(flock)
    assert principal not in admin.tenants[lab].principals and not admin.works(key)


# ---------------------------------------------------------------------- every way a key ends


def revoke_key(flock: FlockServer, alice: User, _: str) -> None:
    (key,) = alice.api.get(KEYS).json()["keys"]
    assert alice.api.delete(f"{KEYS}/{key['id']}").status == 204


def log_out(flock: FlockServer, _: User, token: str) -> None:
    assert flock.client(token=token).post("/api/v1/auth/logout", None).status == 204


def end_the_session(flock: FlockServer, alice: User, _: str) -> None:
    sessions = web(flock, alice).get("/api/v1/me/cli-sessions").json()["sessions"]
    laptop = next(s for s in sessions if s["name"] == "laptop")
    assert web(flock, alice).delete(f"/api/v1/me/cli-sessions/{laptop['id']}").status == 204


def change_password(flock: FlockServer, alice: User, _: str) -> None:
    body = {"current": alice.password, "new": "password2"}
    assert web(flock, alice).post("/api/v1/me/password", body).status == 204


def reset_password(flock: FlockServer, alice: User, _: str) -> None:
    reset = flock.client().post(f"/api/v1/users/{alice.id}/password-reset", {}).json()
    path = f"/api/v1/password-resets/{reset['url'].rpartition('/')[2]}"
    assert flock.anonymous().post(path, {"password": "pass9999"}).status == 200


def leave_the_org(flock: FlockServer, alice: User, _: str) -> None:
    assert flock.client().delete(f"/api/v1/orgs/flock/members/{alice.id}").status == 204


def delete_the_user(flock: FlockServer, alice: User, _: str) -> None:
    assert flock.client().delete(f"/api/v1/users/{alice.id}").status == 204


def delete_the_org(flock: FlockServer, _: User, __: str) -> None:
    flock.call(flock.store.delete_org(flock.call(flock.store.org("flock")), force=True))


def expire(flock: FlockServer, _: User, __: str) -> None:
    execute(flock, "UPDATE s3_keys SET expires_at = now()")
    assert flock.call(flock.store.s3.sweep()) == 2


def earlier_release(flock: FlockServer, _: User, __: str) -> None:
    execute(flock, "DELETE FROM s3_keys")


@pytest.mark.parametrize(
    "end",
    [
        revoke_key, log_out, end_the_session, change_password, reset_password, leave_the_org,
        delete_the_user, delete_the_org, expire, earlier_release,
    ],
)  # fmt: skip
def test_a_key_that_ends_stops_working(
    flock: FlockServer,
    admin: FakeS3Admin,
    alice: User,
    settled: Callable[..., None],
    end: Callable[[FlockServer, User, str], None],
) -> None:
    token = cli_login(flock, web(flock, alice), "laptop")
    key = new_key(flock.client(token=token))
    other = new_key(flock.client())
    assert admin.works(key)
    end(flock, alice, token)
    if end is revoke_key:  # which waits
        assert not admin.works(key)
    settled(flock)
    assert not admin.works(key)
    if end not in (delete_the_org, expire, earlier_release):
        assert admin.works(other)


def test_a_wandb_key_s_keys_end_with_it(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    ci = alice.api.post("/api/v1/me/wandb-keys", {"name": "ci"}).json()
    user = flock.call(flock.store.accounts.user(alice.id))
    org = flock.call(flock.store.org("flock"))
    key, _ = flock.call(flock.store.s3.issue_ephemeral(user, org, "ci", api_key=ci["id"]))
    assert admin.works(key.access_key_id)
    assert alice.api.delete(f"/api/v1/me/wandb-keys/{ci['id']}").status == 204
    settled(flock)
    assert not admin.works(key.access_key_id)


def test_a_purged_org_is_gone(
    flock: FlockServer,
    admin: FakeS3Admin,
    settled: Callable[..., None],
    wait_for: Callable[..., Any],
) -> None:
    api = flock.client()
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    lab = tenant(flock, "lab")
    key = new_key(api, org="lab")
    assert api.delete("/api/v1/orgs/lab").status == 204
    settled(flock)
    assert admin.tenants[lab].deleted and not admin.works(key)
    wait_for(lambda: not fetchval(flock, "SELECT count(*) FROM orgs WHERE name = 'lab'"))
    settled(flock)
    assert admin.tenants[lab].deleted and admin.keys[key]["revoked"]


# ---------------------------------------------------------------------- the release before


def test_keys_the_release_before_issues_are_adopted(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    akid = "FLK" + "A" * 17
    settled(flock)
    execute(
        flock,
        "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at, "
        "expires_at) SELECT $1, $2, pk, 'old', true, now(), now() + interval '1 day' FROM orgs",
        akid,
        alice.id,
    )
    settled(flock)
    assert admin.works(akid)
    key = admin.keys[akid]
    assert key["name"] == "old" and key["read_only"] is True
    assert key["principal"] == f"{tenant(flock)}/user:{alice.id}"
    assert abs(key["expires_at"] - time.time() - DAY) < 10
    execute(flock, "DELETE FROM s3_keys WHERE access_key_id = $1", akid)
    settled(flock)
    assert not admin.works(akid)


def test_a_refused_key_does_not_hold_up_the_others(
    flock: FlockServer, admin: FakeS3Admin, alice: User, wait_for: Callable[..., Any]
) -> None:
    good, odd = new_key(alice.api), "x" * 2000
    execute(
        flock,
        "WITH gone AS (DELETE FROM s3_keys WHERE access_key_id = $1) "
        "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at) "
        "SELECT $3, $2, pk, 'odd', false, now() FROM orgs",
        good,
        alice.id,
        odd,
    )
    wait_for(lambda: not admin.works(good))
    # Tried again later, and later still.
    left = "SELECT array_agg(access_key_id) FROM s3_outbox WHERE attempts > 0"
    wait_for(lambda: fetchval(flock, left) == [odd])
    assert fetchval(flock, "SELECT due_at > now() FROM s3_outbox WHERE attempts > 0")
    later = new_key(alice.api)
    assert admin.works(later)
    execute(flock, "DELETE FROM s3_keys WHERE access_key_id = $1", later)
    wait_for(lambda: not admin.works(later))


# ---------------------------------------------------------------------- outages


def test_changes_made_in_an_outage_arrive_after_it(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    api = flock.client()
    bob = flock.add_user("bob@lab.test")
    keys = [new_key(alice.api) for _ in range(5)]
    kept = new_key(bob.api)
    settled(flock)
    admin.down = True
    ids = [k["id"] for k in alice.api.get(KEYS).json()["keys"]]
    for pk in ids[:3]:
        assert alice.api.delete(f"{KEYS}/{pk}").status == 204  # it doesn't fail
    assert api.delete(f"/api/v1/orgs/flock/members/{alice.id}").status == 204
    assert api.post("/api/v1/projects", {"entity": "flock", "name": "made-offline"}).status == 201
    assert api.patch("/api/v1/orgs/flock", {"s3_key_max_ttl": 40 * DAY}).status == 200
    assert all(admin.works(key) for key in keys)
    assert fetchval(flock, "SELECT count(*) FROM s3_outbox") > 0

    admin.down = False
    settled(flock)
    assert not any(admin.works(key) for key in keys) and admin.works(kept)
    held = admin.tenants[tenant(flock)]
    assert held.key_max_ttl == 40 * DAY and len(held.grants) == 1


def test_flock_starts_without_the_service_and_fills_it_later(
    make_flock: Flocks, caplog: pytest.LogCaptureFixture, wait_for: Callable[..., Any]
) -> None:
    first = make_flock()
    alice = first.add_user("alice@lab.test")
    keys = [new_key(alice.api) for _ in range(3)]
    fetchval(first, "SELECT 1")
    before = first.s3_admin.snapshot()
    first.stop()
    # A new, empty service, which isn't there yet either.
    from tests.app.fake_s3_admin import FakeS3Admin

    empty = FakeS3Admin()
    empty.down = True
    flock = make_flock(reuse=first, s3_admin=empty)
    assert flock.client().get(KEYS).status == 200
    assert not empty.ready
    empty.down = False
    wait_for(lambda: empty.ready)
    assert all(empty.works(key) for key in keys)
    after = empty.snapshot()
    assert after["tenants"] == before["tenants"]
    assert empty.secret == fetchval(flock, "SELECT value FROM meta WHERE key = 's3_key_secret'")
    order = [name for name, _ in empty.calls if not name.startswith("GET")]
    assert order[0] == "PUT /v1/key-secret"
    assert order.index("PUT /v1/tenant") < order.index("POST /v1/keys/import")
    assert order.index("POST /v1/keys/import") < order.index("POST /v1/ready")


async def idle(_: S3Sync) -> None:
    await asyncio.Event().wait()


def test_revocations_that_waited_arrive_before_the_fill_is_confirmed(
    make_flock: Flocks, wait_for: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a rollback, the service still has keys that were revoked during it (047, section 5)."""
    first = make_flock()
    alice = first.add_user("alice@lab.test")
    kept, revoked = new_key(alice.api), new_key(alice.api)
    first.stop()
    admin = first.s3_admin
    admin.calls.clear()

    async def revoke() -> None:  # as the release before does, which knows no outbox
        conn = await asyncpg.connect(first.database_url)
        await conn.execute("DELETE FROM s3_keys WHERE access_key_id = $1", revoked)
        await conn.close()

    asyncio.run(revoke())
    monkeypatch.setattr(S3Sync, "_deliver_loop", idle)  # else it may be sooner than the fill
    works = []
    admin.before = lambda name, _: (
        works.append((admin.works(kept), admin.works(revoked)))
        if name == "POST /v1/ready"
        else None
    )
    make_flock(reuse=first, s3_admin=admin)
    wait_for(lambda: works)
    assert works[0] == (True, False)


def test_the_first_fill_sends_keys_in_batches(
    flock: FlockServer,
    admin: FakeS3Admin,
    alice: User,
    settled: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys = {new_key(alice.api) for _ in range(7)}
    execute(
        flock,
        "UPDATE s3_keys SET expires_at = now() WHERE access_key_id = $1",
        gone := min(keys),
    )
    settled(flock)
    monkeypatch.setattr(S3Sync, "BATCH", 3)
    admin.keys.clear()
    admin.calls.clear()
    flock.call(flock.store.s3.sync.fill())
    batches = [
        [k["access_key_id"] for k in body["keys"]] for body in admin.called("POST /v1/keys/import")
    ]
    assert [len(batch) for batch in batches] == [3, 3]
    assert {akid for batch in batches for akid in batch} == keys - {gone}


# ---------------------------------------------------------------------- order, and replicas


def test_an_old_state_arriving_late_changes_nothing(
    make_flock: Flocks, settled: Callable[..., None], wait_for: Callable[..., Any]
) -> None:
    flocks = make_flock.replicas(2)
    one, admin = flocks[0], flocks[0].s3_admin
    api = one.client()
    settled(one)
    name = tenant(one)
    gate = Gate(admin, "PUT /v1/tenant", lambda body: body["key_max_ttl"] == 50 * DAY)
    slow = one.call(one.store.org("flock"))
    # Stands for a replica that reads the state, then is held up.
    execute(one, "UPDATE orgs SET s3_key_max_ttl = $1 WHERE pk = $2", 50 * DAY, slow.pk)
    gate.wait()
    assert api.patch("/api/v1/orgs/flock", {"s3_key_max_ttl": 60 * DAY}).status == 200
    for flock in flocks:
        with ThreadPoolExecutor(1) as other:
            other.submit(flock.call, flock.store.s3.sync._put(slow.pk)).result(10)
    assert admin.tenants[name].key_max_ttl == 60 * DAY
    version = admin.tenants[name].version
    gate.open.set()
    settled(one)
    assert admin.tenants[name].key_max_ttl == 60 * DAY
    assert admin.tenants[name].version >= version


def test_the_state_is_read_after_its_version_is_taken(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None]
) -> None:
    """Else a state could carry a higher version than one that holds later changes."""
    settled(flock)
    db, sync = flock.store.db, flock.store.s3.sync
    org = flock.call(flock.store.org("flock")).pk
    real = db.fetchval

    async def fetchval_then_change(query: str, *args: Any) -> Any:
        value = await real(query, *args)
        if "nextval" in query:
            await db.execute("UPDATE orgs SET s3_key_max_ttl = $1 WHERE pk = $2", 77 * DAY, org)
        return value

    async def put() -> None:
        db.fetchval = fetchval_then_change  # ty: ignore[invalid-assignment]
        try:
            await sync._put(org)
        finally:
            del db.fetchval

    admin.calls.clear()
    flock.call(put())
    assert admin.called("PUT /v1/tenant")[0]["key_max_ttl"] == 77 * DAY


def test_a_change_made_while_another_is_sent_is_not_lost(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None]
) -> None:
    settled(flock)
    gate = Gate(admin, "PUT /v1/tenant", lambda body: body["key_max_ttl"] == 50 * DAY)
    execute(flock, "UPDATE orgs SET s3_key_max_ttl = $1", 50 * DAY)
    gate.wait()
    execute(flock, "UPDATE orgs SET s3_key_max_ttl = $1", 60 * DAY)
    gate.open.set()
    settled(flock)
    assert admin.tenants[tenant(flock)].key_max_ttl == 60 * DAY


def test_a_late_import_does_not_bring_a_revoked_key_back(
    make_flock: Flocks, settled: Callable[..., None]
) -> None:
    flocks = make_flock.replicas(2)
    one, admin = flocks[0], flocks[0].s3_admin
    settled(one)
    akid = "FLK" + "B" * 17
    gate = Gate(admin, "POST /v1/keys/import")
    execute(
        one,
        "INSERT INTO s3_keys (access_key_id, user_pk, org_pk, name, read_only, created_at) "
        "SELECT $1, (SELECT min(pk) FROM users), pk, 'old', false, now() FROM orgs",
        akid,
    )
    gate.wait()  # one of them read the key and is about to send it
    execute(one, "DELETE FROM s3_keys WHERE access_key_id = $1", akid)
    for flock in flocks:
        flock.call(flock.store.s3.sync.revoked(akid))
    assert admin.keys[akid]["revoked"]
    gate.open.set()
    settled(one)
    assert not admin.works(akid)


def test_replicas_deliver_together(make_flock: Flocks, settled: Callable[..., None]) -> None:
    flocks = make_flock.replicas(3)
    one, admin = flocks[0], flocks[0].s3_admin
    alice = one.add_user("alice@lab.test")

    def lane(lane: int) -> list[list[str]]:
        """One client of each replica, since a client is one connection."""
        root = [flock.client() for flock in flocks]
        mine = [web(flock, alice) for flock in flocks]
        made = []
        for n in range(lane, 24, 4):
            body = {"entity": "flock", "name": f"p{n}"}
            assert root[n % 3].post("/api/v1/projects", body).status == 201
            keys = [new_key(mine[(n + i) % 3]) for i in range(3)]
            listed = mine[n % 3].get(KEYS).json()["keys"]
            pk = next(k["id"] for k in listed if k["access_key_id"] == keys[0])
            assert mine[(n + 1) % 3].delete(f"{KEYS}/{pk}").status == 204
            made.append(keys)
        return made

    with ThreadPoolExecutor(4) as pool:
        made = [keys for lane_ in pool.map(lane, range(4)) for keys in lane_]
    settled(one)
    for gone, *kept in made:
        assert not admin.works(gone)
        assert all(admin.works(key) for key in kept)
    held = admin.tenants[tenant(one)]
    assert len(held.grants) == 24
    # Nothing differs from what a full comparison sends.
    before = admin.snapshot()
    one.call(one.store.s3.sync.compare())
    assert admin.snapshot() == before


def test_rows_a_dead_replica_took_are_taken_over(
    flock: FlockServer,
    admin: FakeS3Admin,
    alice: User,
    monkeypatch: pytest.MonkeyPatch,
    settled: Callable[..., None],
) -> None:
    monkeypatch.setattr(S3Sync, "POLL", 0.1)
    key = new_key(alice.api)
    settled(flock)
    # As a replica that took the row and died leaves it, but for a shorter while.
    execute(
        flock,
        "DELETE FROM s3_keys; UPDATE s3_outbox SET due_at = now() + interval '700 milliseconds'",
    )
    time.sleep(0.3)
    assert admin.works(key)
    settled(flock)
    assert not admin.works(key)


def test_no_transaction_waits_for_the_service(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    """045: a connection held while something else answers is one nobody can use."""
    held: list[str] = []
    query = (
        "SELECT pid || ' ' || xact_start || ' ' || query FROM pg_stat_activity "
        "WHERE datname = current_database() AND state LIKE 'idle in transaction%' "
        "AND state_change < now() - interval '50 milliseconds'"
    )

    def before(name: str, _: Any) -> None:
        time.sleep(0.06)  # a transaction of something else is between two statements by then
        rows = flock.call(flock.store.db.fetch(query))
        held.extend(f"{name}: {what}" for (what,) in rows)

    admin.before = before
    api = flock.client()
    new_key(alice.api)
    pk = alice.api.get(KEYS).json()["keys"][0]["id"]
    assert alice.api.delete(f"{KEYS}/{pk}").status == 204
    assert api.post(BUCKETS, {"name": "data"}).status == 201
    assert api.post("/api/v1/projects", {"entity": "flock", "name": "p"}).status == 201
    upload = alice.api.post(f"{MODELS}/m/uploads", {"files": FILES}).json()
    assert alice.api.delete(f"{MODELS}/m/uploads/{upload['ulid']}").status in (200, 204)
    assert api.post("/api/v1/orgs", {"name": "lab"}).status == 201
    assert api.delete("/api/v1/orgs/lab").status == 204
    flock.call(flock.store.s3.sync.compare())
    settled(flock)
    assert held == []


# ---------------------------------------------------------------------- calls that wait


def test_changes_that_need_the_service_are_refused_without_it(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None]
) -> None:
    api = flock.client()
    upload = api.post(f"{MODELS}/m/uploads", {"files": FILES}).json()
    settled(flock)
    admin.down = True
    refused = api.post(BUCKETS, {"name": "data"})
    assert refused.status == 502 and "nothing was changed" in refused.json()["error"]
    assert "data" not in [b["name"] for b in api.get(BUCKETS).json()["buckets"]]
    assert api.post(f"{MODELS}/other/uploads", {"files": FILES}).status == 502
    assert fetchval(flock, "SELECT count(*) FROM models") == 1
    commit = {"files": [{"path": f["path"], "sha256": "0" * 64} for f in FILES]}
    assert api.post(f"{MODELS}/m/uploads/{upload['ulid']}/commit", commit).status == 502
    assert fetchval(flock, "SELECT state FROM model_uploads") == "open"
    assert api.post(CREDENTIALS, {}).status == 502
    assert fetchval(flock, "SELECT count(*) FROM s3_keys") == 0
    # These don't need it.
    assert api.post("/api/v1/projects", {"entity": "flock", "name": "p"}).status == 201
    assert api.get(KEYS).status == 200
    admin.down = False
    assert api.post(BUCKETS, {"name": "data"}).status == 201


def test_a_bucket_works_once_it_is_made(flock: FlockServer, admin: FakeS3Admin) -> None:
    api = flock.client()
    for n in range(5):
        assert api.post(BUCKETS, {"name": f"data{n}"}).status == 201
        assert f"data{n}" in admin.tenants[tenant(flock)].buckets


def test_the_service_going_away_half_way(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None]
) -> None:
    """After the check and before the change is delivered."""
    settled(flock)
    api = flock.client()

    def before(name: str, _: Any) -> None:
        if name != "GET /v1/status":
            raise httpx.ConnectError("refused")

    admin.before = before
    made = api.post(BUCKETS, {"name": "data"})
    assert made.status == 502 and "data was created" in made.json()["error"]
    # Nobody learns the id of the upload, so it doesn't stay open.
    assert api.post(f"{MODELS}/m/uploads", {"files": FILES}).status == 502
    assert fetchval(flock, "SELECT state FROM model_uploads") == "aborted"
    admin.before = None
    settled(flock)
    held = admin.tenants[tenant(flock)]
    assert "data" in held.buckets and held.grants == {}


def test_revoking_waits_a_little_for_a_slow_service(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    key = new_key(alice.api)
    pk = alice.api.get(KEYS).json()["keys"][0]["id"]
    settled(flock)
    gate = Gate(admin, "POST /v1/keys/revoke")
    start = time.monotonic()
    assert alice.api.delete(f"{KEYS}/{pk}").status == 204
    assert 0.4 < time.monotonic() - start < 5
    assert admin.works(key)
    gate.open.set()
    settled(flock)
    assert not admin.works(key)


# ---------------------------------------------------------------------- issuing


def test_issuing_catches_the_service_up(
    flock: FlockServer, admin: FakeS3Admin, alice: User, settled: Callable[..., None]
) -> None:
    """A database started over, say, while Flock runs."""
    settled(flock)
    admin.tenants.clear()
    admin.secret = None
    assert admin.works(new_key(alice.api))
    # A maximum raised a moment ago.
    admin.tenants[tenant(flock)].key_max_ttl = 60
    assert admin.works(new_key(alice.api))


def test_a_key_that_is_not_recorded_is_revoked(
    flock: FlockServer, admin: FakeS3Admin, alice: User
) -> None:
    user = flock.call(flock.store.accounts.user(alice.id))
    org = flock.call(flock.store.org("flock"))
    # The session it's for ended meanwhile.
    with pytest.raises(Exception, match="s3_keys_session_pk_fkey"):
        flock.call(flock.store.s3.issue_ephemeral(user, org, "gone", session=10**6))
    ((akid, key),) = admin.keys.items()
    assert key["revoked"] and not admin.works(akid)


@pytest.mark.parametrize("how", ["removed", "demoted", "removed, and signed out"])
def test_a_key_issued_while_its_user_leaves_does_not_let_them_back_in(
    flock: FlockServer,
    admin: FakeS3Admin,
    alice: User,
    settled: Callable[..., None],
    how: str,
) -> None:
    org = flock.call(flock.store.org("flock"))
    member = "DELETE FROM memberships WHERE user_pk = $1"
    if how == "demoted":
        execute(flock, "UPDATE users SET is_superadmin = true WHERE pk = $1", alice.id)
        execute(flock, member, alice.id)
    user = flock.call(flock.store.accounts.user(alice.id))
    key = new_key(alice.api, org="flock")
    settled(flock)
    assert admin.works(key)
    gate = Gate(admin, "POST /v1/keys")
    session = 10**6 if how == "removed, and signed out" else None  # one that's gone
    with ThreadPoolExecutor(1) as other:
        late = other.submit(
            flock.call, flock.store.s3.issue_ephemeral(user, org, "late", session=session)
        )
        gate.wait()
        if how == "demoted":
            execute(flock, "UPDATE users SET is_superadmin = false WHERE pk = $1", alice.id)
        else:
            execute(flock, member, alice.id)
        settled(flock)
        assert not admin.works(key)
        gate.open.set()
        assert (late.exception(20) is None) == (session is None)
    settled(flock)
    assert not any(admin.works(akid) for akid in admin.keys)


def test_the_browser_key_is_only_in_memory(
    make_flock: Flocks, settled: Callable[..., None]
) -> None:
    flock = make_flock()
    alice = flock.add_user("alice@lab.test")
    assert flock.client().post(BUCKETS, {"name": "data"}).status == 201
    session = web(flock, alice)

    def akid(client: Client) -> str:
        got = client.post(f"{BUCKETS}/data/presign", {"method": "get", "key": "a"})
        assert got.status == 200, got.body
        return got.json()["url"].partition("X-Amz-Credential=")[2].partition("%2F")[0]

    key = akid(session)
    assert akid(session) == key  # reused
    held = flock.store.s3._browser_keys
    assert [made.access_key_id for made in held.values()] == [key]
    # Many at once share one too.
    execute(flock, "DELETE FROM s3_keys")
    lanes = [web(flock, alice) for _ in range(6)]
    with ThreadPoolExecutor(6) as pool:
        (second,) = set(pool.map(akid, lanes))
    assert second != key and flock.s3_admin.works(second)
    # Another process doesn't know the secret, so it gets its own.
    again = make_flock(reuse=flock)
    third = akid(web(again, alice))
    assert third not in (key, second) and again.s3_admin.works(third)
    # Signing out ends it, and the sweep forgets it.
    assert web(again, alice).post("/api/v1/auth/logout", None).status == 204
    settled(again)
    assert not again.s3_admin.works(third)
    again.call(again.store.s3._forget_browser_keys())
    assert not again.store.s3._browser_keys


def test_browser_keys_in_memory_are_bounded(
    flock: FlockServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(type(flock.store.s3), "BROWSER_KEYS", 2)
    assert flock.client().post(BUCKETS, {"name": "data"}).status == 201
    for n in range(3):
        user = flock.add_user(f"u{n}@lab.test")
        body = {"method": "get", "key": "a"}
        assert web(flock, user).post(f"{BUCKETS}/data/presign", body).status == 200
    assert len(flock.store.s3._browser_keys) == 2


@pytest.mark.parametrize("still_good", [True, False])
def test_a_browser_key_pushed_out_while_it_is_checked(
    flock: FlockServer, alice: User, monkeypatch: pytest.MonkeyPatch, still_good: bool
) -> None:
    s3 = flock.store.s3
    user = flock.call(flock.store.accounts.user(alice.id))
    org = flock.call(flock.store.org("flock"))
    web(flock, alice)
    session = fetchval(flock, "SELECT max(pk) FROM sessions WHERE user_pk = $1", alice.id)
    first, _ = flock.call(s3.browser_key(user, org, 60, session))
    expires_at = s3.expires_at

    async def meanwhile(key: Any) -> float | None:
        s3._browser_keys.clear()
        return await expires_at(key) if still_good else 0

    monkeypatch.setattr(s3, "expires_at", meanwhile)
    again, _ = flock.call(s3.browser_key(user, org, 60, session))
    assert (again.access_key_id == first.access_key_id) == still_good


# ---------------------------------------------------------------------- usage


def test_when_keys_were_last_used(flock: FlockServer, admin: FakeS3Admin, alice: User) -> None:
    key, unused = new_key(alice.api), new_key(alice.api)

    def listed() -> dict[str, float | None]:
        keys = alice.api.get(KEYS).json()["keys"]
        return {k["access_key_id"]: k["last_used_at"] for k in keys}

    assert listed() == {key: None, unused: None}
    # What the release before noted counts until the service knows better.
    old, new = time.time() - 5000, time.time() - 50
    execute(
        flock,
        "UPDATE s3_keys SET last_used_at = to_timestamp($1) WHERE access_key_id = $2",
        old,
        key,
    )
    assert listed()[key] == pytest.approx(old, abs=1)
    admin.key_used[key] = new
    assert listed() == {key: pytest.approx(new, abs=1), unused: None}
    admin.down = True
    assert listed()[key] == pytest.approx(old, abs=1)


def test_uploads_expire_only_when_their_activity_is_known(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None]
) -> None:
    api = flock.client()
    idle, busy = (
        api.post(f"{MODELS}/{name}/uploads", {"files": FILES}).json()["ulid"]
        for name in ("idle", "busy")
    )
    execute(flock, "UPDATE model_uploads SET last_activity_at = now() - interval '8 days'")
    settled(flock)
    models = flock.store.models

    def states() -> set[tuple[str, str]]:
        rows = flock.call(flock.store.db.fetch("SELECT ulid, state FROM model_uploads"))
        return {tuple(row) for row in rows}

    admin.down = True
    assert flock.call(models._expire()) == 0
    assert states() == {(idle, "open"), (busy, "open")}
    admin.down = False
    admin.grant_used[tenant(flock), f"upload:{busy}"] = time.time() - DAY
    assert flock.call(models._expire()) == 1
    assert states() == {(idle, "expired"), (busy, "open")}
    settled(flock)
    assert list(admin.tenants[tenant(flock)].grants) == [f"upload:{busy}"]


# ---------------------------------------------------------------------- the comparison


@pytest.fixture
def warnings(caplog: pytest.LogCaptureFixture) -> Iterator[Callable[[], list[str]]]:
    def found() -> list[str]:
        return [
            caplog.handler.format(r)
            for r in caplog.records
            if r.name.endswith("s3_sync") and r.levelname in ("WARNING", "ERROR")
        ]

    yield found


def test_the_comparison_repairs_and_reports_what_differs(
    flock: FlockServer,
    admin: FakeS3Admin,
    alice: User,
    settled: Callable[..., None],
    warnings: Callable[[], list[str]],
) -> None:
    kept, lost = new_key(alice.api), new_key(alice.api)
    settled(flock)
    before = admin.snapshot()
    sync = flock.store.s3.sync
    flock.call(sync.compare())
    assert admin.calls[-1][0] == "POST /v1/ready"  # which confirms the data
    assert warnings() == [] and admin.snapshot() == before

    held = admin.tenants[tenant(flock)]
    held.principals.clear()
    held.buckets.pop("flock-models")
    del admin.keys[lost]
    stray = "FLK" + "C" * 17
    admin.keys[stray] = {**admin.keys[kept], "created_at": time.time() - 3600}
    recent = "FLK" + "D" * 17  # may be a key whose row is about to be written
    admin.keys[recent] = {**admin.keys[kept]}
    flock.call(sync.compare())
    assert admin.works(kept) and admin.works(lost)
    assert not admin.works(stray) and admin.works(recent)
    drifted, missing = warnings()
    assert "had drifted" in drifted
    assert "'principals': 2" in drifted and "'buckets': 1" in drifted and "'keys': 1" in drifted
    assert "missing keys count=1" in missing


@pytest.mark.parametrize("trouble", ["refused", "overtaken once", "always overtaken"])
def test_the_comparison_confirms_only_what_was_compared(
    flock: FlockServer, admin: FakeS3Admin, settled: Callable[..., None], trouble: str
) -> None:
    settled(flock)
    name, puts = tenant(flock), []

    def before(call: str, body: Any) -> None:
        if call != "PUT /v1/tenant" or "keys" not in body:
            return
        puts.append(body)
        if trouble == "refused":
            body["grants"] = [{"prefix": "no slash"}]
        elif trouble == "always overtaken" or len(puts) == 1:
            admin.tenants[name].version = body["version"]

    admin.before = before
    admin.calls.clear()
    flock.call(flock.store.s3.sync.compare())
    assert len(puts) == {"refused": 1, "overtaken once": 2, "always overtaken": 3}[trouble]
    assert bool(admin.called("POST /v1/ready")) == (trouble == "overtaken once")


def test_the_comparison_delivers_what_waits_before_it_confirms(
    make_flock: Flocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    flock = make_flock()
    alice, admin = flock.add_user("alice@lab.test"), flock.s3_admin
    key = new_key(alice.api)  # too young for the list of keys to end it
    flock.stop()
    monkeypatch.setattr(S3Sync, "_deliver_loop", idle)
    flock = make_flock(reuse=flock, s3_admin=admin)
    flock.call(asyncio.wait_for(flock.store.s3.sync.filled.wait(), 30))
    execute(flock, "DELETE FROM s3_keys WHERE access_key_id = $1", key)
    works = []
    admin.before = lambda name, _: (
        works.append(admin.works(key)) if name == "POST /v1/ready" else None
    )
    flock.call(flock.store.s3.sync.compare())
    assert works == [False]


def test_one_replica_compares(make_flock: Flocks) -> None:
    flocks = make_flock.replicas(2)
    claims = [flock.call(flock.store.s3.sync._claim_compare()) for flock in flocks]
    assert claims == [True, False]
    long_ago = "UPDATE meta SET value = (value::float8 - 601)::text WHERE key = 's3_compared_at'"
    execute(flocks[0], long_ago)
    assert flocks[1].call(flocks[1].store.s3.sync._claim_compare())
