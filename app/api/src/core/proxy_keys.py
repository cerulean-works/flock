"""The ``KeyProvider`` of Flock's own S3 proxy: its private admin API (047, D306)."""

import dataclasses
import time
from collections.abc import Sequence
from typing import Any

import httpx
import orjson

from app.api.src import telemetry
from app.api.src.core.key_provider import (
    Applied,
    Credential,
    ExistingKey,
    ExpiryTooLong,
    KeyRequest,
    Limits,
    NotPrepared,
    Refused,
    TenantState,
    Unavailable,
    UnknownTenant,
)
from app.api.src.settings import Settings

REFUSALS: dict[str, type[Refused]] = {
    "unknown_tenant": UnknownTenant,
    "expiry_too_long": ExpiryTooLong,
    "no_key_secret": NotPrepared,
}


class ProxyKeys:
    """Calls ``FLOCK_S3_ADMIN_URL`` with ``FLOCK_S3_ADMIN_TOKEN``."""

    TIMEOUT = httpx.Timeout(5.0, connect=2.0)

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.limits = Limits()
        self.endpoint = settings.s3_public_url or ""
        self.region = settings.s3_upstream_region
        self._client = telemetry.TracedClient(
            "s3-admin",
            propagate=True,
            base_url=settings.s3_admin_url or "",
            headers={"authorization": f"Bearer {settings.s3_admin_token}"},
            timeout=self.TIMEOUT,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        content = orjson.dumps(body) if body is not None else None
        headers = {"content-type": "application/json"} if content is not None else None
        try:
            response = await self._client.request(method, path, content=content, headers=headers)
        except httpx.HTTPError as e:
            # Some of httpx's errors have no message of their own.
            raise Unavailable(
                f"the S3 admin API couldn't be reached: {e or type(e).__name__}"
            ) from e
        if response.is_success:
            return orjson.loads(response.content) if response.content else {}
        try:
            error = orjson.loads(response.content)
            code, message = str(error["error"]), str(error["message"])
        except orjson.JSONDecodeError, KeyError, TypeError:
            code, message = "", f"HTTP {response.status_code}"
        said = f"the S3 admin API refused {method} {path}: {message}"
        if code in REFUSALS:
            raise REFUSALS[code](said)
        # A wrong token is a setting to fix, after which the same request works.
        if response.status_code >= 500 or response.status_code in (401, 403, 408, 429):
            raise Unavailable(said)
        raise Refused(said)

    async def check(self) -> None:
        # Not /healthz: this needs the token too, so a wrong one is found before any change.
        await self._call("GET", "/v1/status")

    async def prepare(self, secret: str) -> None:
        await self._call("PUT", "/v1/key-secret", {"secret": secret})

    async def ready(self) -> None:
        await self._call("POST", "/v1/ready")

    async def issue(self, request: KeyRequest) -> list[Credential]:
        expires_at = None if request.lifetime is None else time.time() + request.lifetime
        made = await self._call(
            "POST",
            "/v1/keys",
            {
                "tenant": request.tenant,
                "principal": request.principal,
                "name": request.name,
                "read_only": request.read_only,
                "expires_at": expires_at,
            },
        )
        return [
            Credential(
                self.endpoint,
                self.region,
                made["access_key_id"],
                made["secret_access_key"],
                made["created_at"],
                made["expires_at"],
            )
        ]

    async def adopt(self, keys: Sequence[ExistingKey]) -> int:
        body = {"keys": [dataclasses.asdict(key) for key in keys]}
        return (await self._call("POST", "/v1/keys/import", body))["added"]

    async def revoke(self, access_key_ids: Sequence[str]) -> None:
        await self._call("POST", "/v1/keys/revoke", {"access_key_ids": list(access_key_ids)})

    async def put_tenant(self, state: TenantState) -> Applied:
        body = dataclasses.asdict(state)
        if state.keys is None:
            del body["keys"]
        answer = await self._call("PUT", "/v1/tenant", body)
        return Applied(answer["applied"], answer.get("changed") or {})

    async def key_usage(self, access_key_ids: Sequence[str]) -> dict[str, float | None]:
        body = {"access_key_ids": list(access_key_ids)}
        return (await self._call("POST", "/v1/keys/usage", body))["usage"]

    async def grant_usage(self, tenant: str, ids: Sequence[str]) -> dict[str, float | None]:
        body = {"tenant": tenant, "ids": list(ids)}
        return (await self._call("POST", "/v1/grants/usage", body))["usage"]
