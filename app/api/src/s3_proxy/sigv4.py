"""AWS Signature Version 4 for S3: signing requests to the S3 server, and presigned URLs.

Only what S3 uses: S3's URI encoding (paths are encoded once and never normalized), and the
payload hash sent as ``x-amz-content-sha256`` rather than computed. The S3 proxy checks clients'
signatures (``app/s3-proxy/src/sigv4.rs``).
"""

import datetime as dt
import hashlib
import hmac
from collections.abc import Iterable, Mapping, Sequence
from urllib.parse import quote

ALGORITHM = "AWS4-HMAC-SHA256"
UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def uri_encode(text: str, slash: bool = True) -> str:
    """S3's encoding: every byte but ``A-Za-z0-9-._~`` (and ``/`` if ``slash``) as %XX."""
    return quote(text, safe="/~" if slash else "~")


def canonical_query(params: Iterable[tuple[str, str]]) -> str:
    encoded = sorted((uri_encode(k, slash=False), uri_encode(v, slash=False)) for k, v in params)
    return "&".join(f"{k}={v}" for k, v in encoded)


def canonical_headers(headers: Sequence[tuple[str, str]], signed: Sequence[str]) -> str:
    """``name:value`` lines for the ``signed`` header names (lowercase, sorted)."""
    values: dict[str, list[str]] = {}
    for name, value in headers:
        values.setdefault(name.lower(), []).append(" ".join(value.split()))
    return "".join(f"{name}:{','.join(values[name])}\n" for name in signed)


def canonical_request(
    method: str,
    canonical_uri: str,
    params: Iterable[tuple[str, str]],
    headers: Sequence[tuple[str, str]],
    signed: Sequence[str],
    payload_hash: str,
) -> str:
    return "\n".join(
        [
            method,
            canonical_uri or "/",
            canonical_query(params),
            canonical_headers(headers, signed),
            ";".join(signed),
            payload_hash,
        ]
    )


def string_to_sign(amz_date: str, scope: str, request: str) -> str:
    digest = hashlib.sha256(request.encode()).hexdigest()
    return f"{ALGORITHM}\n{amz_date}\n{scope}\n{digest}"


def signing_key(secret_access_key: str, date: str, region: str, service: str) -> bytes:
    key = f"AWS4{secret_access_key}".encode()
    for part in (date, region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), "sha256").digest()
    return key


def amz_date(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def sign(
    method: str,
    host: str,
    path: str,
    params: Iterable[tuple[str, str]],
    headers: Mapping[str, str],
    payload_hash: str,
    access_key_id: str,
    secret_access_key: str,
    region: str,
    now: float,
) -> dict[str, str]:
    """``headers`` plus ``Host``, ``x-amz-date``, ``x-amz-content-sha256`` and
    ``Authorization``, signing every header; ``path`` must already be URI-encoded."""
    date = amz_date(now)
    out = {name.lower(): value for name, value in headers.items()}
    out.update({"host": host, "x-amz-date": date, "x-amz-content-sha256": payload_hash})
    signed = sorted(out)
    scope = f"{date[:8]}/{region}/s3/aws4_request"
    request = canonical_request(method, path, params, list(out.items()), signed, payload_hash)
    signature = hmac.new(
        signing_key(secret_access_key, date[:8], region, "s3"),
        string_to_sign(date, scope, request).encode(),
        "sha256",
    ).hexdigest()
    out["authorization"] = (
        f"{ALGORITHM} Credential={access_key_id}/{scope}, "
        f"SignedHeaders={';'.join(signed)}, Signature={signature}"
    )
    return out


def presign(
    method: str,
    host: str,
    path: str,
    params: Iterable[tuple[str, str]],
    access_key_id: str,
    secret_access_key: str,
    region: str,
    now: float,
    expires: int,
) -> str:
    """The query string of a presigned URL valid for ``expires`` seconds, signing only the host
    and leaving the body unsigned; ``path`` must already be URI-encoded."""
    date = amz_date(now)
    scope = f"{date[:8]}/{region}/s3/aws4_request"
    query = [
        *params,
        ("X-Amz-Algorithm", ALGORITHM),
        ("X-Amz-Credential", f"{access_key_id}/{scope}"),
        ("X-Amz-Date", date),
        ("X-Amz-Expires", str(expires)),
        ("X-Amz-SignedHeaders", "host"),
    ]
    request = canonical_request(method, path, query, [("host", host)], ["host"], UNSIGNED_PAYLOAD)
    signature = hmac.new(
        signing_key(secret_access_key, date[:8], region, "s3"),
        string_to_sign(date, scope, request).encode(),
        "sha256",
    ).hexdigest()
    return canonical_query([*query, ("X-Amz-Signature", signature)])
