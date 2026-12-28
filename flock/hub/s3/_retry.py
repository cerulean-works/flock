"""When a request to the S3 proxy is sent again, for every boto3 client Flock hands out.

botocore's own retries stop after a fixed number of tries, or sooner once its quota is spent on an outage, and they take a refused key as final. A proxy that restarts can answer 502 for longer than that, and a store that lost its keys still accepts a new one.
"""

import threading
import time
from typing import Any

from botocore.credentials import RefreshableCredentials
from botocore.exceptions import ConnectionError as ConnectError
from botocore.exceptions import HTTPClientError

from flock.hub.s3.client import S3Error, pause

UNKNOWN_KEY = ("InvalidAccessKeyId", "SignatureDoesNotMatch", "ExpiredToken", "InvalidToken")


def retry(client: Any, credentials: RefreshableCredentials, patience: float) -> None:
    """Has `client` send a request again while the store is out of reach, up to `patience` seconds of waiting, and once more with a new key when the store doesn't know the one it was signed with."""
    renewing = threading.Lock()
    renewed_at = float("-inf")

    def renew() -> None:
        nonlocal renewed_at
        with renewing:  # requests in flight together are refused together: one new key serves all
            if time.monotonic() - renewed_at > 10:
                with credentials._refresh_lock:
                    # Expired, so that the new key is one the client can't do without.
                    expiry = credentials._expiry_time
                    credentials._expiry_time = credentials._time_fetcher()
                    try:
                        credentials._protected_refresh(is_mandatory=True)
                    except S3Error:
                        credentials._expiry_time = expiry
                        raise
                renewed_at = time.monotonic()

    def wait(
        response: tuple[Any, dict[str, Any]] | None,
        caught_exception: Exception | None,
        attempts: int,
        request_dict: dict[str, Any],
        **_: Any,
    ) -> float | None:
        """Seconds until the request goes out again, or None to let its failure stand."""
        if response is None:
            lost = isinstance(caught_exception, (ConnectError, HTTPClientError))
            return pause(attempts, patience) if lost else None
        code = response[1].get("Error", {}).get("Code")
        # A HEAD's refusal has no body, so it says 403 whatever the reason.
        refused = code in UNKNOWN_KEY or code == "403"
        # botocore keeps a request's context over its tries.
        if refused and not request_dict["context"].get("flock_key_renewed"):
            request_dict["context"]["flock_key_renewed"] = True
            try:
                renew()
            except S3Error:
                return None
            return 0
        status = response[1].get("ResponseMetadata", {}).get("HTTPStatusCode", 200)
        busy = status in (408, 429, 500, 502, 503, 504) or code in ("SlowDown", "RequestTimeout")
        return pause(attempts, patience) if busy else None

    client.meta.events.register("needs-retry.s3", wait)
