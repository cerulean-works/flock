"""The contract between Flock and whatever issues S3 keys and enforces them (047, D309)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol


class ProviderError(Exception):
    """The provider couldn't do what it was asked."""


class Unavailable(ProviderError):
    """It can't be reached, or failed: trying again later may work."""


class Refused(ProviderError):
    """It answered that the request is wrong: trying again won't help by itself."""


class UnknownTenant(Refused):
    """The tenant's state must be sent first."""


class ExpiryTooLong(Refused):
    """The key would outlive the tenant's maximum, as the provider last heard it."""


class NotPrepared(Refused):
    """``prepare`` must be called first."""


@dataclass(frozen=True)
class Limits:
    """What a provider's keys can do."""

    max_ttl: float | None = None  # seconds a key can live; None: any
    buckets_per_key: int | None = None  # None: a key covers all of its tenant's
    revocable: bool = True  # whether one key can be revoked


@dataclass(frozen=True)
class KeyRequest:
    """A key for ``principal`` of ``tenant``, living ``lifetime`` seconds (None: forever)."""

    tenant: str
    principal: str
    name: str
    read_only: bool
    lifetime: float | None


@dataclass(frozen=True)
class Credential:
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str
    created_at: float
    expires_at: float | None
    session_token: str | None = None
    buckets: tuple[str, ...] | None = None  # None: all the tenant's


@dataclass(frozen=True)
class ExistingKey:
    """A key made before the provider was, or by a release that made its own."""

    access_key_id: str
    tenant: str
    principal: str
    name: str
    read_only: bool
    created_at: float
    expires_at: float | None


@dataclass(frozen=True)
class Guard:
    """Closes the folder ``prefix`` of a bucket ("": all of it) to writes without a grant.
    ``{folder}`` in ``message`` is the prefix with the next segment of the key written to."""

    prefix: str
    allow_delete: bool
    message: str


@dataclass(frozen=True)
class TenantBucket:
    name: str
    upstream_name: str
    alias: str | None  # another name it answers to
    created_at: float
    guards: tuple[Guard, ...] = ()


@dataclass(frozen=True)
class Grant:
    """Lets ``principal`` (None: all of the tenant's) write to a folder below a guard."""

    id: str
    principal: str | None
    bucket: str
    prefix: str


@dataclass(frozen=True)
class TenantState:
    """Everything a tenant's keys may do. ``keys``, when given, is every key that should work."""

    tenant: str
    version: int
    deleted: bool = False
    key_max_ttl: int | None = None
    principals: tuple[str, ...] = ()
    buckets: tuple[TenantBucket, ...] = ()
    grants: tuple[Grant, ...] = ()
    keys: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Applied:
    """Whether a state was taken (one with an old version isn't), and how many things of each
    kind differed."""

    applied: bool
    changed: dict[str, int] = field(default_factory=dict)


class KeyProvider(Protocol):
    """Every call may raise ``ProviderError``, and all but ``issue`` can be repeated."""

    limits: Limits

    async def issue(self, request: KeyRequest) -> list[Credential]: ...

    async def revoke(self, access_key_ids: Sequence[str]) -> None: ...

    async def put_tenant(self, state: TenantState) -> Applied: ...

    async def key_usage(self, access_key_ids: Sequence[str]) -> dict[str, float | None]:
        """When each key was last used; None if never, or not known."""
        ...

    async def grant_usage(self, tenant: str, ids: Sequence[str]) -> dict[str, float | None]: ...

    async def check(self) -> None:
        """Raises ``Unavailable`` unless the provider can take changes now."""
        ...

    async def prepare(self, secret: str) -> None:
        """Hand over the secret that existing keys' own secrets are derived from."""
        ...

    async def adopt(self, keys: Sequence[ExistingKey]) -> int:
        """Take over existing keys, except those known or revoked; returns how many were new."""
        ...

    async def ready(self) -> None:
        """Every tenant and existing key has been sent: requests can be answered."""
        ...

    async def close(self) -> None: ...
