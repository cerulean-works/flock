"""Spreads a boto3 client's connections over every address its endpoint resolves to.

urllib3 connects to the first address DNS returns, and a node's resolver cache keeps that order
for the whole TTL, so every connection from one node lands on the same proxy. Here each new
connection tries the addresses in a random order instead, as Lance's object_store does.
"""

import random
import socket
from typing import Any

from botocore.awsrequest import (
    AWSHTTPConnection,
    AWSHTTPConnectionPool,
    AWSHTTPSConnection,
    AWSHTTPSConnectionPool,
)
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError


class _Shuffled:
    """Connects to a random address of the host, falling back to the others."""

    _dns_host: str
    port: int

    def _new_conn(self) -> socket.socket:
        host = self._dns_host
        try:
            found = socket.getaddrinfo(host, self.port, type=socket.SOCK_STREAM)
        except OSError:
            found = []
        addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
        if len(addresses) < 2:
            return super()._new_conn()  # ty: ignore[unresolved-attribute]
        random.shuffle(addresses)
        error: Exception | None = None
        try:
            for address in addresses:
                # Only the socket uses this. TLS runs after it is restored, so the certificate
                # is still checked against the host's name.
                self._dns_host = address
                try:
                    return super()._new_conn()  # ty: ignore[unresolved-attribute]
                except (NewConnectionError, ConnectTimeoutError) as e:
                    error = e
        finally:
            self._dns_host = host
        raise error  # ty: ignore[invalid-raise]


# botocore's connections already combine their bases' `send` this way.
class _HTTPConnection(_Shuffled, AWSHTTPConnection):  # ty: ignore[invalid-method-override]
    pass


class _HTTPSConnection(_Shuffled, AWSHTTPSConnection):  # ty: ignore[invalid-method-override]
    pass


class _HTTPPool(AWSHTTPConnectionPool):
    ConnectionCls = _HTTPConnection  # ty: ignore[invalid-assignment]


class _HTTPSPool(AWSHTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection  # ty: ignore[invalid-assignment]


def spread(client: Any) -> Any:
    """Makes `client`'s new connections pick a random address of its endpoint. Returns it."""
    session = client._endpoint.http_session
    # The pool managers, including proxy ones, share this mapping.
    pools = getattr(session, "_pool_classes_by_scheme", None)
    if isinstance(pools, dict):
        pools.update({"http": _HTTPPool, "https": _HTTPSPool})
    return client
