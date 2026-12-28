"""What Flock sends to the S3 proxy's admin API, and makes of its answers (047, D306)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from app.api.src.core.key_provider import (
    Applied,
    ExistingKey,
    ExpiryTooLong,
    Grant,
    Guard,
    KeyRequest,
    NotPrepared,
    Refused,
    TenantBucket,
    TenantState,
    Unavailable,
    UnknownTenant,
)
from app.api.src.core.proxy_keys import ProxyKeys
from app.api.src.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

SETTINGS = Settings(
    s3_admin_url="http://admin.test:8091", s3_admin_token="tok", s3_public_url="https://s3.test"
)


def call(
    answer: httpx.Response | Exception, ask: Callable[[ProxyKeys], Awaitable[Any]]
) -> tuple[Any, httpx.Request]:
    """Run ``ask`` with the API answering ``answer``; returns the result and the request."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def run() -> Any:
        provider = ProxyKeys(SETTINGS, httpx.MockTransport(handle))
        try:
            return await ask(provider)
        finally:
            await provider.close()

    result = asyncio.run(run())
    (request,) = requests
    return result, request


def sent(request: httpx.Request) -> tuple[str, str, Any]:
    assert request.headers["authorization"] == "Bearer tok"
    body = json.loads(request.content) if request.content else None
    return request.method, str(request.url).removeprefix("http://admin.test:8091"), body


def test_issuing() -> None:
    made = {
        "access_key_id": "FLK", "secret_access_key": "s", "created_at": 1.5, "expires_at": 2.5,
    }  # fmt: skip
    request = KeyRequest("org:1", "org:1/user:2", "laptop", True, 60)
    (key,), asked = call(httpx.Response(201, json=made), lambda p: p.issue(request))
    assert (key.endpoint, key.region) == ("https://s3.test", "us-east-1")
    assert (key.access_key_id, key.secret_access_key) == ("FLK", "s")
    assert (key.created_at, key.expires_at) == (1.5, 2.5)
    method, path, body = sent(asked)
    assert (method, path) == ("POST", "/v1/keys")
    assert abs(body.pop("expires_at") - time.time() - 60) < 5
    assert body == {
        "tenant": "org:1", "principal": "org:1/user:2", "name": "laptop", "read_only": True,
    }  # fmt: skip
    forever = KeyRequest("org:1", "org:1/user:2", "laptop", True, None)
    _, asked = call(httpx.Response(201, json=made), lambda p: p.issue(forever))
    assert sent(asked)[2]["expires_at"] is None


def test_a_tenant_s_state() -> None:
    guard = Guard("-projects/", True, "{folder}/ isn't a project of this org")
    state = TenantState(
        "org:1", 7, key_max_ttl=3600, principals=("org:1/user:2",),
        buckets=(TenantBucket("d", "00001-d", "00001-d", 1.5, (guard,)),),
        grants=(Grant("project:3", None, "d", "-projects/3/"),),
    )  # fmt: skip
    answer = httpx.Response(200, json={"applied": True, "changed": {"grants": 1}})
    applied, asked = call(answer, lambda p: p.put_tenant(state))
    assert applied == Applied(True, {"grants": 1})
    expected = {
        "tenant": "org:1", "version": 7, "deleted": False, "key_max_ttl": 3600,
        "principals": ["org:1/user:2"],
        "buckets": [{
            "name": "d", "upstream_name": "00001-d", "alias": "00001-d", "created_at": 1.5,
            "guards": [{
                "prefix": "-projects/", "allow_delete": True,
                "message": "{folder}/ isn't a project of this org",
            }],
        }],
        "grants": [
            {"id": "project:3", "principal": None, "bucket": "d", "prefix": "-projects/3/"}
        ],
    }  # fmt: skip
    # No "keys", rather than null: it would mean that none should work.
    assert sent(asked) == ("PUT", "/v1/tenant", expected)
    answer = httpx.Response(200, json={"applied": False, "changed": {}})
    listed = TenantState("org:1", 8, keys=())
    applied, asked = call(answer, lambda p: p.put_tenant(listed))
    assert applied == Applied(False, {}) and sent(asked)[2]["keys"] == []


def test_the_other_calls() -> None:
    def check(answer: Any, ask: Callable[[ProxyKeys], Awaitable[Any]], *expected: Any) -> Any:
        result, asked = call(httpx.Response(200, json=answer), ask)
        assert sent(asked) == expected
        return result

    check({"ready": True}, lambda p: p.check(), "GET", "/v1/status", None)
    check({}, lambda p: p.prepare("x"), "PUT", "/v1/key-secret", {"secret": "x"})
    check({"ready": True}, lambda p: p.ready(), "POST", "/v1/ready", None)
    key: dict[str, Any] = {
        "access_key_id": "A", "tenant": "org:1", "principal": "org:1/user:2", "name": "k",
        "read_only": False, "created_at": 1.0, "expires_at": None,
    }  # fmt: skip
    adopt = lambda p: p.adopt([ExistingKey(**key)])
    assert check({"added": 1}, adopt, "POST", "/v1/keys/import", {"keys": [key]}) == 1
    ids = {"access_key_ids": ["A"]}
    check({"revoked": 1}, lambda p: p.revoke(["A"]), "POST", "/v1/keys/revoke", ids)
    usage = {"usage": {"A": 2.5}}
    used = check(usage, lambda p: p.key_usage(["A"]), "POST", "/v1/keys/usage", ids)
    assert used == {"A": 2.5}
    grants = {"tenant": "org:1", "ids": ["A"]}
    ask = lambda p: p.grant_usage("org:1", ["A"])
    assert check(usage, ask, "POST", "/v1/grants/usage", grants) == {"A": 2.5}


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (404, "unknown_tenant", UnknownTenant),
        (422, "expiry_too_long", ExpiryTooLong),
        (409, "no_key_secret", NotPrepared),
        (503, "no_key_secret", NotPrepared),
        (409, "secret_differs", Refused),
        (422, "invalid", Refused),
        (401, "unauthorized", Unavailable),  # until the token is put right
        (500, "internal", Unavailable),
    ],
)
def test_refusals(status: int, code: str, error: type[Exception]) -> None:
    answer = httpx.Response(status, json={"error": code, "message": "because"})
    with pytest.raises(error, match="because") as raised:
        call(answer, lambda p: p.ready())
    assert raised.type is error


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(502, text="<html>bad gateway"), Unavailable),
        (httpx.Response(404, text="nothing here"), Refused),
        (httpx.Response(400, json=["odd"]), Refused),
        (httpx.ConnectError("refused"), Unavailable),
        (httpx.ReadTimeout(""), Unavailable),
    ],
)
def test_answers_that_are_not_the_api_s(
    answer: httpx.Response | Exception, error: type[Exception]
) -> None:
    with pytest.raises(error) as raised:
        call(answer, lambda p: p.ready())
    assert raised.type is error
    assert "tok" not in str(raised.value).split()
