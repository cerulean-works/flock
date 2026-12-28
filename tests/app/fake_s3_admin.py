"""The S3 proxy's admin API (047, D306) in memory, for flocks that don't run the real one."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import math
import secrets
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
import orjson

from app.api.src.core.proxy_keys import ProxyKeys

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.api.src.settings import Settings

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
GRACE = 600.0  # keys younger than this survive a list they aren't in
SKEW = 60.0
URL, TOKEN = "http://flock-s3-admin.test:8091", "test-admin-token"


@dataclass
class Tenant:
    version: int
    deleted: bool = True
    key_max_ttl: int | None = None
    principals: set[str] = field(default_factory=set)
    buckets: dict[str, dict] = field(default_factory=dict)
    grants: dict[str, dict] = field(default_factory=dict)


class Refusal(Exception):
    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.status, self.code = status, code


class FakeS3Admin:
    """Answers as ``flock-s3-proxy admin`` does: versions, revoked keys that stay revoked, and
    what each call may leave out. Replicas share one, from their own threads."""

    def __init__(self) -> None:
        self.secret: str | None = None
        self.ready = False
        self.tenants: dict[str, Tenant] = {}
        self.keys: dict[str, dict[str, Any]] = {}  # with a "revoked" flag
        self.key_used: dict[str, float] = {}
        self.grant_used: dict[tuple[str, str], float] = {}
        # What tests look at and steer.
        self.calls: list[tuple[str, Any]] = []  # (method and path, body) of each one answered
        self.down = False  # as if nothing listened
        # Called before a request is answered, outside the lock: to wait, or to raise.
        self.before: Callable[[str, Any], None] | None = None
        self._lock = threading.Lock()

    def provider(self, settings: Settings) -> ProxyKeys:
        return ProxyKeys(settings, httpx.MockTransport(self.handle))

    # ------------------------------------------------------------------ for tests

    def called(self, path: str) -> list[Any]:
        """The bodies of the calls to ``path`` (``"PUT /v1/tenant"``), in order."""
        with self._lock:
            return [body for name, body in self.calls if name == path]

    def works(self, access_key_id: str) -> bool:
        """Whether the proxy would take a request signed with the key."""
        with self._lock:
            key = self.keys.get(access_key_id)
            if key is None or key["revoked"]:
                return False
            tenant = self.tenants.get(key["tenant"])
            if tenant is None or tenant.deleted or key["principal"] not in tenant.principals:
                return False
            longest = math.inf if tenant.key_max_ttl is None else tenant.key_max_ttl
            ends = math.inf if key["expires_at"] is None else key["expires_at"]
            return min(ends, key["created_at"] + longest) > time.time()

    def snapshot(self) -> dict[str, Any]:
        """Everything it holds but the versions, to compare."""
        with self._lock:
            return {
                "tenants": {
                    name: (t.deleted, t.key_max_ttl, sorted(t.principals), t.buckets, t.grants)
                    for name, t in sorted(self.tenants.items())
                },
                "keys": {akid: key["revoked"] for akid, key in sorted(self.keys.items())},
            }

    # ------------------------------------------------------------------ the API

    async def handle(self, request: httpx.Request) -> httpx.Response:
        name = f"{request.method} {request.url.path}"
        body = orjson.loads(request.content) if request.content else None
        if self.before is not None:
            await asyncio.to_thread(self.before, name, body)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        with self._lock:
            try:
                if name == "GET /healthz":
                    return httpx.Response(200, json={"ok": True})
                if request.headers.get("authorization") != f"Bearer {TOKEN}":
                    raise Refusal(401, "unauthorized")
                route = self.ROUTES.get(name)
                if route is None:
                    raise Refusal(404, "not_found")
                status, answer = route(self, body)
            except Refusal as e:
                return httpx.Response(e.status, json={"error": e.code, "message": str(e)})
            except (KeyError, TypeError) as e:
                return httpx.Response(422, json={"error": "invalid", "message": repr(e)})
            self.calls.append((name, body))
            return httpx.Response(status, json=answer)

    @staticmethod
    def _lives(key: dict[str, Any]) -> bool:
        return key["expires_at"] is None or key["expires_at"] > time.time()

    def _status(self, _: None) -> tuple[int, Any]:
        live = [k for k in self.keys.values() if not k["revoked"] and self._lives(k)]
        return 200, {
            "ready": self.ready,
            "has_key_secret": self.secret is not None,
            "tenants": sum(not t.deleted for t in self.tenants.values()),
            "keys": len(live),
        }

    def _key_secret(self, body: dict) -> tuple[int, Any]:
        if self.secret not in (None, body["secret"]):
            raise Refusal(409, "secret_differs")
        self.secret = body["secret"]
        return 200, {}

    def _ready(self, _: None) -> tuple[int, Any]:
        if self.secret is None:
            raise Refusal(409, "no_key_secret")
        self.ready = True
        return 200, {"ready": True}

    def _tenant(self, body: dict) -> tuple[int, Any]:
        for grant in body["grants"]:
            if not grant["prefix"].endswith("/") or "principal" not in grant:
                raise Refusal(422, "invalid", f"bad grant {grant}")
        new = body["tenant"] not in self.tenants
        tenant = self.tenants.setdefault(body["tenant"], Tenant(0))
        if body["version"] <= tenant.version:
            return 200, {"applied": False, "changed": {}}
        changed: Counter[str] = Counter()
        tenant.version = body["version"]
        if new or (tenant.deleted, tenant.key_max_ttl) != (body["deleted"], body["key_max_ttl"]):
            changed["tenant"] = 1
        tenant.deleted, tenant.key_max_ttl = body["deleted"], body["key_max_ttl"]
        principals = set(body["principals"])
        changed["principals"] = len(tenant.principals ^ principals)
        tenant.principals = principals
        for kind, by in (("buckets", "name"), ("grants", "id")):
            old = getattr(tenant, kind)
            now = {item[by]: item for item in body[kind]}
            assert len(now) == len(body[kind]), f"{kind} given twice"
            changed[kind] = sum(old.get(k) != now.get(k) for k in old.keys() | now.keys())
            setattr(tenant, kind, now)
        for grant in [g for g in self.grant_used if g[0] == body["tenant"]]:
            if grant[1] not in tenant.grants:
                del self.grant_used[grant]
        if "keys" in body:
            listed = set(body["keys"])
            for akid, key in self.keys.items():
                old_enough = key["created_at"] < time.time() - GRACE
                works = not key["revoked"] and self._lives(key)
                if key["tenant"] == body["tenant"] and akid not in listed and old_enough and works:
                    changed["keys"] += 1
                    key["revoked"] = True
        return 200, {"applied": True, "changed": {k: n for k, n in changed.items() if n}}

    def _issue(self, body: dict) -> tuple[int, Any]:
        tenant = self.tenants.get(body["tenant"])
        if tenant is None or tenant.deleted:
            raise Refusal(404, "unknown_tenant")
        if self.secret is None:
            raise Refusal(409, "no_key_secret")
        now, ends = time.time(), body["expires_at"]
        longest = tenant.key_max_ttl
        if longest is not None and (ends is None or ends > now + longest + SKEW):
            raise Refusal(422, "expiry_too_long", f"keys live at most {longest} seconds")
        tenant.principals.add(body["principal"])
        akid = "FLK" + "".join(secrets.choice(ALPHABET) for _ in range(17))
        self.keys[akid] = {**body, "created_at": now, "revoked": False}
        mac = hmac.new(self.secret.encode(), akid.encode(), hashlib.sha256).digest()
        return 201, {
            "access_key_id": akid,
            "secret_access_key": base64.urlsafe_b64encode(mac).rstrip(b"=").decode(),
            "created_at": now,
            "expires_at": ends,
        }

    def _import(self, body: dict) -> tuple[int, Any]:
        self._check_ids(key["access_key_id"] for key in body["keys"])
        new = [key for key in body["keys"] if key["access_key_id"] not in self.keys]
        for key in new:
            fields = {k: v for k, v in key.items() if k != "access_key_id"}
            self.keys[key["access_key_id"]] = {**fields, "revoked": False}
        return 200, {"added": len(new)}

    def _revoke(self, body: dict) -> tuple[int, Any]:
        self._check_ids(body["access_key_ids"])
        revoked = 0
        for akid in body["access_key_ids"]:
            key = self.keys.setdefault(akid, {"tenant": None, "revoked": False})
            revoked += not key["revoked"]
            key["revoked"] = True
        return 200, {"revoked": revoked}

    @staticmethod
    def _check_ids(ids: Any) -> None:
        for akid in ids:
            if not 1 <= len(akid) <= 1024:
                raise Refusal(422, "invalid", "an access key id has 1 to 1,024 characters")

    def _key_usage(self, body: dict) -> tuple[int, Any]:
        return 200, {"usage": {akid: self.key_used.get(akid) for akid in body["access_key_ids"]}}

    def _grant_usage(self, body: dict) -> tuple[int, Any]:
        return 200, {"usage": {i: self.grant_used.get((body["tenant"], i)) for i in body["ids"]}}

    ROUTES: ClassVar[dict[str, Callable[..., tuple[int, Any]]]] = {
        "GET /v1/status": _status,
        "PUT /v1/key-secret": _key_secret,
        "PUT /v1/tenant": _tenant,
        "POST /v1/ready": _ready,
        "POST /v1/keys": _issue,
        "POST /v1/keys/import": _import,
        "POST /v1/keys/revoke": _revoke,
        "POST /v1/keys/usage": _key_usage,
        "POST /v1/grants/usage": _grant_usage,
    }
