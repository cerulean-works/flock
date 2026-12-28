"""What a change in Flock does on every proxy, and what is left when something is down (047,
sections 4 and 7): Flock's API, the admin API and two proxies, as they are deployed."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from botocore.exceptions import ClientError

from tests.app.conftest import S3Flock, User
from tests.app.s3_proxy import ProxyServer, Relay
from tests.app.test_models import MODELS, single
from tests.app.test_s3_sync import (
    KEYS,
    change_password,
    delete_the_org,
    delete_the_user,
    end_the_session,
    leave_the_org,
    log_out,
    reset_password,
    revoke_key,
    web,
)
from tests.app.utils import cli_login
from tests.s3.conftest import client_for, code

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests.app.conftest import Flocks
    from tests.conftest import S3Server

# The proxies take back what they know this soon after Flock answered (D307).
AT_ONCE = 1.0
UNKNOWN = "InvalidAccessKeyId"


@pytest.fixture
def flock(make_flock: Flocks, s3_server: S3Server) -> S3Flock:
    flock = make_flock.s3(s3_server)
    flock.add_proxy()
    return flock


@pytest.fixture
def alice(flock: S3Flock) -> User:
    return flock.add_user("alice@flock.test")


@pytest.fixture
def relay(flock: S3Flock) -> Iterator[Relay]:
    relay = Relay(flock.s3_database_url)
    yield relay
    relay.stop()


def answer(proxy: ProxyServer, key: dict, operation: str = "list_buckets", **params: Any) -> str:
    """What ``proxy`` says to a request with ``key``: "ok" or the error's code."""
    try:
        getattr(client_for(proxy.url, key["access_key_id"], key["secret_access_key"]), operation)(
            **params
        )
    except ClientError as e:
        return code(e)
    return "ok"


def answers(flock: S3Flock, key: dict, operation: str = "list_buckets", **params: Any) -> list[str]:
    return [answer(proxy, key, operation, **params) for proxy in flock.proxies]


def refused_at_once(flock: S3Flock, key: dict, expected: set[str]) -> None:
    """Every proxy refuses ``key``, which each took until now, within ``AT_ONCE``."""
    deadline = time.monotonic() + AT_ONCE
    while "ok" in (now := answers(flock, key)):
        assert time.monotonic() < deadline, f"still taken: {now}"
        time.sleep(0.01)
    assert set(now) <= expected


# ---------------------------------------------------------------------- revoking


@pytest.mark.parametrize(
    ("end", "expected"),
    [
        (revoke_key, {UNKNOWN}),
        (log_out, {UNKNOWN}),
        (end_the_session, {UNKNOWN}),
        (change_password, {UNKNOWN}),
        (reset_password, {UNKNOWN}),
        # The org's state and its keys are two changes, and either may arrive first.
        (leave_the_org, {UNKNOWN, "AccessDenied"}),
        (delete_the_user, {UNKNOWN, "AccessDenied"}),
        (delete_the_org, {UNKNOWN}),
    ],
)
def test_a_key_that_ends_is_refused_everywhere_at_once(
    flock: S3Flock, alice: User, end: Callable[[Any, User, str], None], expected: set[str]
) -> None:
    token = cli_login(flock, web(flock, alice), "laptop")
    key = flock.credentials(flock.client(token=token))
    assert answers(flock, key) == ["ok", "ok"]
    end(flock, alice, token)
    refused_at_once(flock, key, expected)


# ---------------------------------------------------------------------- what is new


def test_what_is_new_works_on_the_first_request(flock: S3Flock, alice: User) -> None:
    key = flock.credentials(alice.api)
    assert answers(flock, key) == ["ok", "ok"]  # so both hold the org as it was
    for i in range(4):
        made = alice.api.post("/api/v1/orgs/flock/buckets", {"name": f"new-{i}"})
        assert made.status == 201, made.body
        put = {"Key": "x", "Body": b"x"}
        assert answers(flock, key, "put_object", Bucket=f"new-{i}", **put) == ["ok", "ok"]

        made = alice.api.post("/api/v1/projects", {"entity": "flock", "name": f"p{i}"})
        assert made.status == 201, made.body
        project = flock.call(flock.store.project("flock", f"p{i}"))
        put["Key"] = f"-projects/{project.pk}/x"
        assert answers(flock, key, "put_object", Bucket="flock-datasets", **put) == ["ok", "ok"]

        files = [{"path": path, "size": len(data)} for path, data in single().items()]
        upload = alice.api.post(f"{MODELS}/m/uploads", {"files": files})
        assert upload.status == 201, upload.body
        put["Key"] = upload.json()["prefix"] + "x"
        assert answers(flock, key, "put_object", Bucket="flock-models", **put) == ["ok", "ok"]

        # And a key itself.
        assert answers(flock, flock.credentials(alice.api)) == ["ok", "ok"]


def test_a_proxy_isn_t_healthy_before_the_first_fill(
    make_flock: Flocks, s3_server: S3Server, flock: S3Flock
) -> None:
    url = make_flock.postgres.create_s3()
    with ProxyServer(url, flock.store.settings, wait=False) as proxy:
        deadline = time.monotonic() + 20
        while True:
            try:
                health = httpx.get(f"{proxy.url}/healthz")
                break
            except httpx.TransportError:
                assert time.monotonic() < deadline
        assert health.status_code == 503
        key = {"access_key_id": "FLKAAAAAAAAAAAAAAAAA", "secret_access_key": "x"}
        assert answer(proxy, key) == "ServiceUnavailable"
        assert not proxy.healthy()
        filled = make_flock.s3(s3_server, s3_database_url=url)
        proxy.wait_until_healthy(5)
        assert answer(proxy, filled.credentials()) == "ok"
        assert answer(proxy, key) == UNKNOWN


# ---------------------------------------------------------------------- what is down


def test_a_revocation_waits_for_the_admin_api(flock: S3Flock, alice: User) -> None:
    key, kept = flock.credentials(alice.api), flock.credentials()
    assert answers(flock, key) == answers(flock, kept) == ["ok", "ok"]
    flock.admin_api.kill()
    ids = {k["access_key_id"]: k["id"] for k in alice.api.get("/api/v1/me/s3-keys").json()["keys"]}
    # The row goes at once, and what that means for the proxy waits in the outbox.
    assert alice.api.delete(f"/api/v1/me/s3-keys/{ids[key['access_key_id']]}").status == 204
    assert answers(flock, key) == answers(flock, kept) == ["ok", "ok"]
    # What needs the admin API says so, and changes nothing.
    assert alice.api.post("/api/v1/s3/credentials", {}).status == 502
    assert alice.api.post("/api/v1/orgs/flock/buckets", {"name": "later"}).status == 502
    flock.admin_api.start()
    flock.settle_s3()
    assert answers(flock, key) == [UNKNOWN, UNKNOWN]
    assert answers(flock, kept) == ["ok", "ok"]
    assert alice.api.post("/api/v1/orgs/flock/buckets", {"name": "later"}).status == 201


def test_a_proxy_without_its_database(flock: S3Flock, alice: User, relay: Relay) -> None:
    """Keys it knows work, and others get an error that clients retry."""
    proxy = flock.add_proxy(database_url=relay.url)
    known, unknown = flock.credentials(alice.api), flock.credentials(alice.api)
    revoked = flock.credentials()
    assert answer(proxy, known) == answer(proxy, revoked) == "ok"
    relay.cut()
    put = {"Bucket": "flock-datasets", "Key": "x", "Body": b"x"}
    assert answer(proxy, known, "put_object", **put) == "ok"
    assert answer(proxy, known) == "ok"
    assert answer(proxy, unknown) == "ServiceUnavailable"
    assert proxy.healthy()  # else its node would answer nothing at all
    ids = {k["access_key_id"]: k["id"] for k in flock.client().get(KEYS).json()["keys"]}
    assert flock.client().delete(f"{KEYS}/{ids[revoked['access_key_id']]}").status == 204
    assert answers(flock, revoked) == [UNKNOWN, UNKNOWN, "ok"]  # it can't know yet
    relay.mend()
    flock.settle_s3()
    assert answers(flock, revoked) == [UNKNOWN] * 3
    assert answers(flock, unknown) == answers(flock, known) == ["ok"] * 3
