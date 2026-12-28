"""S3 access through Flock: keys for an org's buckets, renewed before they expire.

```python
from flock.hub import s3

creds = s3.credentials(org="acme")
client = creds.boto3_client()
client.upload_file("model.pt", "checkpoints", "run-1/model.pt")
```

The Flock credential comes from [`~cli.credentials.resolve`], so `flock login` or `FLOCK_TOKEN` is
all a job needs. httpx, boto3 and the rest are imported when first used, so importing this is quick.
"""

import datetime as dt
import functools
import itertools
import os
import random
import threading
import time
from collections.abc import Collection
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from flock.cli import credentials as flock_credentials

if TYPE_CHECKING:
    import httpx

RENEW_BEFORE = 300.0
"""Keys are renewed once fewer than this many seconds are left (or half their lifetime, for
keys shorter than 10 minutes)."""

PATIENCE = 15.0
"""Seconds of waiting between tries before a failure stands: five tries. A batch job that should outlast a restart of the hub asks for more."""

CONNECTIONS = 32
"""Connections a boto3 client keeps. botocore's 10 make more threads than that open a new one for most requests."""

LANCE_RETRIES = {"client_max_retries": "10", "client_retry_timeout": "900"}
"""How long Lance tries a request again, for about a minute. Its own 3 retries end within seconds, and a build that reads for hours then fails on a short run of 502s."""


def pause(failures: int, patience: float) -> float | None:
    """Seconds to wait after `failures` failures in a row, or None once `patience` is spent. Waits double from 1 to 30 seconds; each is cut at random by up to half, so that readers stopped together don't return together."""
    waits = [min(30, 2 ** min(n, 5)) for n in range(failures)]
    return random.uniform(0.5, 1) * waits[-1] if sum(waits) <= patience else None


class S3Error(RuntimeError):
    """
    Flock couldn't hand out S3 access: no sign-in, an older server without S3, or a refusal.

    Attributes:
        status (`int`, *optional*):
            The HTTP status Flock answered, when it answered.
        body (`Any`, *optional*):
            The answer's JSON, such as the paths a model commit refused.
    """

    def __init__(self, message: str, status: int | None = None, body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def _missing(package: str, extra: str = "") -> ImportError:
    return ImportError(f"{package} isn't installed: pip install {extra or package}")


@functools.lru_cache(maxsize=8)
def _client(pid: int, host: str, token: str) -> httpx.Client:
    """One client per process, server and token, so a command's calls share a connection. A forked
    process has another `pid`, so it never writes to its parent's connection."""
    import httpx

    return httpx.Client(
        base_url=host,
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
        # Idle connections go well before Flock's API, or a proxy in front of it, drops them, so a
        # call never goes out on one that is closing.
        limits=httpx.Limits(keepalive_expiry=2),
    )


def segment(name: str) -> str:
    """`name` as one segment of a route. Its `?`, `#` and `/` are escaped, and `.` and `..` are
    refused, since each would call another route: `tags/..` is the model itself."""
    if name in ("", ".", ".."):
        raise S3Error(f"{name!r} isn't a name.")
    return quote(name, safe="")


class _Api:
    """Flock's API as the resolved user, for the calls `flock.hub` makes."""

    Error: type[S3Error] = S3Error
    """What a refusal or a failed call raises."""

    def __init__(
        self, host: str | None = None, token: str | None = None, patience: float = PATIENCE
    ) -> None:
        try:
            found = flock_credentials.resolve(host, token)
        except ValueError as error:
            raise self.Error(str(error)) from None
        if found is None:
            where = f" to {flock_credentials.normalize_host(host)}" if host else ""
            raise self.Error(f"Not logged in{where}: run flock login, or set FLOCK_TOKEN.")
        self.host = found.host
        self.client = _client(os.getpid(), found.host, found.token)
        self.patience = patience

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        ok: int | Collection[int] = 200,
        params: dict[str, Any] | None = None,
        repeat: bool = False,
    ) -> Any:
        """The answer to one request. One that fails on the way, or behind the API's proxy, is sent again if it's a GET or `repeat` says that sending it twice does no harm."""
        import httpx

        for failures in itertools.count(1):
            wait = pause(failures, self.patience) if repeat or method == "GET" else None
            try:
                response = self.client.request(method, f"/api/v1/{path}", json=body, params=params)
            except httpx.HTTPError as error:
                if wait is None or not isinstance(error, httpx.TransportError):
                    raise self.Error(f"Couldn't reach {self.host}: {error}") from None
            else:
                try:
                    answer = response.json()
                except ValueError:
                    answer = None
                reason = answer.get("error") if isinstance(answer, dict) else None
                # With a reason it's Flock's own answer, which the same request meets again.
                if wait is None or reason or response.status_code not in (502, 503, 504):
                    break
            time.sleep(wait)
        if response.status_code not in ((ok,) if isinstance(ok, int) else ok):
            if response.status_code == 401:
                reason = f"{self.host} refused your credential ({reason}): run flock login"
            raise self.Error(
                reason or f"{self.host} answered {response.status_code}",
                response.status_code,
                answer,
            )
        return response.json() if response.content else None

    def default_org(self, org: str | None) -> str:
        if org is not None:
            return org
        found = self.call("GET", "me").get("default_org")
        if found is None:
            raise self.Error("You don't belong to any organization.")
        return found


class S3Credentials:
    """
    S3 access to one org's buckets, through Flock's proxy, renewed before it expires.

    Each accessor returns current values: a key is fetched when first needed, and again once
    fewer than 5 minutes are left. A pickled copy holds no key, so each DataLoader worker or
    subprocess fetches its own.

    Args:
        org (`str`, *optional*):
            The org whose buckets the keys cover. Defaults to your default org.
        host (`str`, *optional*):
            The Flock API. Defaults as [`~cli.credentials.resolve`] does.
        token (`str`, *optional*):
            A Flock CLI token to exchange. Defaults to your sign-in.
        ttl (`float`, *optional*):
            Seconds each key lives, at most the org's ephemeral key lifetime (the default).
        read_only (`bool`, *optional*, defaults to `False`):
            Ask for keys that can only read.
        patience (`float`, *optional*, defaults to 15):
            Seconds of waiting between tries before a failure to reach Flock or its S3 proxy
            stands, for the keys and for the clients made here. A batch job may ask for 900.
    """

    def __init__(
        self,
        org: str | None = None,
        host: str | None = None,
        token: str | None = None,
        ttl: float | None = None,
        read_only: bool = False,
        patience: float = PATIENCE,
    ) -> None:
        self.org = org
        self.host = host
        self.token = token
        self.ttl = ttl
        self.read_only = read_only
        self.patience = patience
        self._lock = threading.Lock()
        self._current: dict[str, Any] | None = None
        self._issued_at = 0.0
        self._failures: dict[bool, tuple[float, S3Error]] = {}

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        del state["_lock"]
        state["_current"], state["_failures"] = None, {}
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"S3Credentials(org={self.org!r}, read_only={self.read_only})"

    def _due(self, now: float) -> bool:
        current = self._current
        if current is None:
            return True
        expires_at = current["expires_at"]
        margin = min(RENEW_BEFORE, (expires_at - self._issued_at) / 2)
        return expires_at - now < margin

    def renew(self) -> dict[str, Any]:
        """Fetch a new key now, whatever is left of the current one. Returns it as
        `POST /api/v1/s3/credentials` answers."""
        return self._fetch(self.patience)

    def _fetch(self, patience: float) -> dict[str, Any]:
        body: dict[str, Any] = {"read_only": self.read_only}
        if self.org is not None:
            body["org"] = self.org
        if self.ttl is not None:
            body["ttl"] = self.ttl
        api = _Api(self.host, self.token, patience)
        current = api.call("POST", "s3/credentials", body, repeat=True)
        self.org = current["org"]
        self._current, self._issued_at = current, time.time()
        return current

    def _replace(self, needed: bool) -> dict[str, Any]:
        """A new key, for a caller that holds the lock. One that isn't `needed` yet gets a single try, and none for 10 seconds after that fails. Callers that waited on a needed one share its failure, or each would wait as long in turn."""
        until, failure = self._failures.get(needed, (0.0, None))
        if failure is not None and time.monotonic() < until:
            raise failure
        try:
            return self._fetch(self.patience if needed else 0)
        except S3Error as error:
            # A second is enough for those that waited, and not for a caller that tries again.
            self._failures[needed] = time.monotonic() + (1 if needed else 10), error
            raise

    def current(self) -> dict[str, Any]:
        """The key in use, renewed first if it's due: `endpoint`, `region`, `org`,
        `access_key_id`, `secret_access_key` and `expires_at` (seconds since the epoch). A key
        with more than a minute left stays in use when Flock can't be reached."""
        with self._lock:
            now = time.time()
            if self._due(now):
                needed = self._current is None or self._current["expires_at"] - now < 60
                try:
                    return self._replace(needed)
                except S3Error:
                    if needed:
                        raise
            assert self._current is not None
            return self._current

    @property
    def endpoint(self) -> str:
        return self.current()["endpoint"]

    @property
    def region(self) -> str:
        return self.current()["region"]

    @property
    def access_key_id(self) -> str:
        return self.current()["access_key_id"]

    @property
    def secret_access_key(self) -> str:
        return self.current()["secret_access_key"]

    @property
    def expires_at(self) -> float:
        return self.current()["expires_at"]

    def uri(self, bucket: str, *path: str) -> str:
        """An `s3://` URI in the org's `bucket`, as clients configured here resolve it."""
        parts = [bucket, *(p.strip("/") for p in path if p.strip("/"))]
        return "s3://" + "/".join(parts)

    def env(self) -> dict[str, str]:
        """Environment variables for the AWS CLI, boto3 and most S3 tools (path-style needs
        setting separately in tools that don't default to it)."""
        current = self.current()
        return {
            "AWS_ACCESS_KEY_ID": current["access_key_id"],
            "AWS_SECRET_ACCESS_KEY": current["secret_access_key"],
            "AWS_ENDPOINT_URL": current["endpoint"],
            "AWS_ENDPOINT_URL_S3": current["endpoint"],
            "AWS_REGION": current["region"],
            "AWS_DEFAULT_REGION": current["region"],
        }

    def storage_options(self) -> dict[str, str]:
        """Lance (object_store) `storage_options` with the current key. This is a snapshot.
        For native renewal, call [`get_process`] before opening the dataset and let
        Lance obtain credentials without passing these keys."""
        current = self.current()
        options = {
            "aws_endpoint": current["endpoint"],
            "aws_access_key_id": current["access_key_id"],
            "aws_secret_access_key": current["secret_access_key"],
            "aws_region": current["region"],
            "aws_virtual_hosted_style_request": "false",
            **LANCE_RETRIES,
        }
        if current["endpoint"].startswith("http://"):
            options["allow_http"] = "true"
        return options

    def fsspec_options(self) -> dict[str, Any]:
        """Keyword arguments for `s3fs.S3FileSystem(**…)`, with the current key."""
        current = self.current()
        return {
            "key": current["access_key_id"],
            "secret": current["secret_access_key"],
            "endpoint_url": current["endpoint"],
            "client_kwargs": {"region_name": current["region"]},
            "config_kwargs": {"s3": {"addressing_style": "path"}},
        }

    def credential_process(self) -> dict[str, Any]:
        """The current key as the AWS CLI's `credential_process` prints it."""
        current = self.current()
        return {
            "Version": 1,
            "AccessKeyId": current["access_key_id"],
            "SecretAccessKey": current["secret_access_key"],
            "Expiration": iso(current["expires_at"]),
        }

    def boto3_client(self, **kwargs: Any) -> Any:
        """A boto3 S3 client on the proxy, path-style, that renews its key by itself, sends a
        request again while the proxy is out of reach (for `patience` seconds, unless a `config`
        sets `retries`) and spreads its connections over all of the proxy's addresses. `kwargs`
        go to `Session.client`."""
        try:
            import boto3
            from botocore.config import Config
            from botocore.credentials import RefreshableCredentials
            from botocore.session import get_session
        except ImportError:
            raise _missing("boto3") from None

        def metadata() -> dict[str, Any]:
            return {
                "access_key": current["access_key_id"],
                "secret_key": current["secret_access_key"],
                "token": None,
                "expiry_time": iso(current["expires_at"]),
            }

        def refresh() -> dict[str, Any]:
            nonlocal current
            with self._lock:  # botocore asks only when it's due: always a new key
                # Until this margin botocore goes on with the old key if a new one can't be had.
                margin = refreshable._mandatory_refresh_timeout
                current = self._replace(needed=refreshable.refresh_needed(margin))
            return metadata()

        current = self.current()
        refreshable = RefreshableCredentials.create_from_metadata(
            metadata=metadata(), refresh_using=refresh, method="flock"
        )
        # botocore renews 15 minutes before expiry by default, and fails keys with less than
        # 10 left: fit both to keys that may be shorter.
        lifetime = current["expires_at"] - time.time()
        refreshable._advisory_refresh_timeout = min(RENEW_BEFORE, lifetime / 2)
        refreshable._mandatory_refresh_timeout = min(RENEW_BEFORE / 5, lifetime / 4)
        session = get_session()
        session._credentials = refreshable
        config = Config(s3={"addressing_style": "path"}, max_pool_connections=CONNECTIONS)
        if "config" in kwargs:
            config = config.merge(kwargs.pop("config"))
        ours = config.retries is None  # ty: ignore[unresolved-attribute]
        if ours:
            config = config.merge(Config(retries={"mode": "standard", "total_max_attempts": 1}))
        from flock.hub.s3._retry import retry
        from flock.hub.s3._spread import spread

        client = boto3.Session(botocore_session=session).client(
            "s3",
            endpoint_url=current["endpoint"],
            region_name=current["region"],
            config=config,
            **kwargs,
        )
        if ours:
            retry(client, refreshable, self.patience)
        client.meta.events.register_last("before-call.s3", _send_empty_bodies_at_once)
        return spread(client)


def _send_empty_bodies_at_once(params: dict[str, Any], **_: Any) -> None:
    """Asks for no `100 Continue` when no body follows: the hub's gateway answers most such puts with a 502."""
    from botocore.utils import determine_content_length

    if "Expect" in params["headers"] and determine_content_length(params["body"]) == 0:
        del params["headers"]["Expect"]


def read(
    client: Any,
    bucket: str,
    key: str,
    span: tuple[int, int] | None = None,
    patience: float = PATIENCE,
) -> bytes:
    """An object's bytes, or those from `span`'s first offset up to its second. A connection that drops while they arrive costs a new request, for up to `patience` seconds of waiting, which a client's own retries don't make. Each request also has the client's own patience."""
    from botocore.exceptions import BotoCoreError
    from urllib3.exceptions import HTTPError  # botocore lets a TLS failure through as it is

    if span is not None and span[0] >= span[1]:
        return b""  # no Range says this, and S3 answers a wrong one with the whole object
    ranged = {} if span is None else {"Range": f"bytes={span[0]}-{span[1] - 1}"}
    for failures in itertools.count(1):
        body = client.get_object(Bucket=bucket, Key=key, **ranged)["Body"]
        try:
            return body.read()
        except BotoCoreError, HTTPError:
            wait = pause(failures, patience)
            if wait is None:
                raise
        time.sleep(wait)
    raise AssertionError


def iso(timestamp: float) -> str:
    """A time in ISO 8601, as the AWS tools write expirations."""
    return dt.datetime.fromtimestamp(timestamp, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_process(
    org: str | None = None,
    *,
    host: str | None = None,
    token: str | None = None,
    ttl: float | None = None,
    read_only: bool = False,
) -> dict[str, str]:
    """
    Configures native AWS credential-process renewal in the current Python process.

    Call before opening Lance datasets or other AWS clients. Sets the AWS profile,
    config paths, endpoint, region and HTTP settings, and removes conflicting AWS
    credentials. Spawned workers inherit this environment; no shell setup is needed.
    Existing clients keep their own configuration.

    The profile uses this Python interpreter and a private temporary settings file
    holding the resolved Flock sign-in. Files stay available until this interpreter
    exits. Your existing AWS config is not modified.

    Args:
        org (`str`, *optional*):
            The organization whose buckets to access. Defaults to your default org.
        host (`str`, *optional*):
            The Flock API. Defaults as [`~cli.credentials.resolve`] does.
        token (`str`, *optional*):
            A Flock CLI token. Defaults to your sign-in.
        ttl (`float`, *optional*):
            Seconds each issued S3 key lives, at most the org's ephemeral lifetime.
        read_only (`bool`, *optional*, defaults to `False`):
            Request keys that can only read.

    Returns:
        `dict[str, str]`: The environment variables applied to `os.environ`.

    Raises:
        `S3Error`: without a sign-in, on an older server without S3, or when the API refuses.
        `ValueError`: if `ttl` is not positive and finite.

    Example:

    ```python
    from flock.hub import s3
    import lance

    s3.get_process(org="cerulean-labs")
    dataset = lance.dataset("s3://flock-datasets/text")
    ```
    """
    from ._process import configure_process

    return configure_process(org, host=host, token=token, ttl=ttl, read_only=read_only)


def credentials(
    org: str | None = None,
    *,
    host: str | None = None,
    token: str | None = None,
    ttl: float | None = None,
    read_only: bool = False,
    patience: float = PATIENCE,
) -> S3Credentials:
    """
    S3 access to `org`'s buckets, renewed before it expires. A key is fetched now, so a
    missing sign-in or an older server without S3 raises at once.

    Args:
        org (`str`, *optional*):
            The org whose buckets the keys cover. Defaults to your default org.
        host (`str`, *optional*):
            The Flock API. Defaults as [`~cli.credentials.resolve`] does.
        token (`str`, *optional*):
            A Flock CLI token to exchange. Defaults to your sign-in.
        ttl (`float`, *optional*):
            Seconds each key lives, at most the org's ephemeral key lifetime (the default).
        read_only (`bool`, *optional*, defaults to `False`):
            Ask for keys that can only read.
        patience (`float`, *optional*, defaults to 15):
            Seconds of waiting between tries before a failure to reach Flock or its S3 proxy
            stands. A batch job that should outlast a restart may ask for 900.

    Raises:
        `S3Error`: without a sign-in, on an older server without S3, or when it refuses.
    """
    creds = S3Credentials(org, host, token, ttl, read_only, patience)
    creds.current()
    return creds


def endpoint(
    org: str | None = None, *, host: str | None = None, token: str | None = None
) -> dict[str, str]:
    """Where the server's S3 proxy is, without fetching a key: `{endpoint, region, org}`, with
    `org` defaulting to yours.

    Raises:
        `S3Error`: without a sign-in, or on an older server without S3.
    """
    api = _Api(host, token)
    config = api.call("GET", "auth/config").get("s3")
    if config is None:
        raise S3Error(f"S3 isn't enabled on {api.host}")
    return {**config, "org": api.default_org(org)}


def list_buckets(
    org: str | None = None, *, host: str | None = None, token: str | None = None
) -> list[dict[str, Any]]:
    """The buckets of `org` (default: yours), as `GET /api/v1/orgs/{org}/buckets` lists them."""
    api = _Api(host, token)
    return api.call("GET", f"orgs/{segment(api.default_org(org))}/buckets")["buckets"]


def create_bucket(
    name: str, org: str | None = None, *, host: str | None = None, token: str | None = None
) -> dict[str, Any]:
    """Create the bucket `name` in `org` (default: yours). Any member can."""
    api = _Api(host, token)
    route = f"orgs/{segment(api.default_org(org))}/buckets"
    return api.call("POST", route, {"name": name}, ok=201)


def delete_bucket(
    name: str, org: str | None = None, *, host: str | None = None, token: str | None = None
) -> None:
    """Delete the bucket `name` of `org` (default: yours) and everything in it. Only admins
    can. It's emptied and removed in the background; the name is free again after that."""
    api = _Api(host, token)
    route = f"orgs/{segment(api.default_org(org))}/buckets/{segment(name)}"
    api.call("DELETE", route, ok=204)
