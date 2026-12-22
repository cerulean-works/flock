"""Signing requests to the S3 server and presigning URLs, against AWS's examples and botocore. The
S3 proxy checks signatures itself (``app/s3-proxy/src/sigv4.rs``)."""

from __future__ import annotations

import datetime as dt
import hashlib
from urllib.parse import parse_qsl, urlsplit

import pytest
from botocore.auth import S3SigV4Auth, S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from app.api.src.s3_proxy import sigv4

# The examples in S3's "Signature Calculations for the Authorization Header" and "Query
# Parameters" documentation.
AKID = "AKIAIOSFODNN7EXAMPLE"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
HOST = "examplebucket.s3.amazonaws.com"
WHEN = dt.datetime(2013, 5, 24, tzinfo=dt.UTC).timestamp()

AWS_EXAMPLES = {
    "get-object": (
        "GET", "/test.txt", [], {"Range": "bytes=0-9"}, b"",
        "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
    ),
    "put-object": (
        "PUT", "/test%24file.text", [],
        {"Date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-storage-class": "REDUCED_REDUNDANCY"},
        b"Welcome to Amazon S3.",
        "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
    ),
    "get-bucket-lifecycle": (
        "GET", "/", [("lifecycle", "")], {}, b"",
        "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543",
    ),
    "list-objects": (
        "GET", "/", [("max-keys", "2"), ("prefix", "J")], {}, b"",
        "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7",
    ),
}  # fmt: skip


@pytest.mark.parametrize("example", AWS_EXAMPLES)
def test_aws_header_examples(example: str) -> None:
    method, path, params, headers, body, signature = AWS_EXAMPLES[example]
    payload = hashlib.sha256(body).hexdigest()
    out = sigv4.sign(method, HOST, path, params, headers, payload, AKID, SECRET, "us-east-1", WHEN)
    assert out["authorization"].endswith(f"Signature={signature}")


def test_aws_presigned_example() -> None:
    query = sigv4.presign("GET", HOST, "/test.txt", [], AKID, SECRET, "us-east-1", WHEN, 86400)
    signature = "aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
    assert dict(parse_qsl(query))["X-Amz-Signature"] == signature


def at(date: str) -> float:
    return dt.datetime.strptime(date, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC).timestamp()


@pytest.mark.parametrize("presigned", [False, True])
@pytest.mark.parametrize("path", ["/datasets/run-1/x", "/datasets/a b/c+d=e$f/%/ü~x", "/"])
def test_the_same_as_botocore(path: str, presigned: bool) -> None:
    """botocore's signature, an independent implementation's, on what we sign."""
    host, encoded = "127.0.0.1:9000", sigv4.uri_encode(path)
    params = [("list-type", "2"), ("prefix", "a/b c"), ("continuation-token", "x==")]
    query = sigv4.canonical_query(params)
    request = AWSRequest(method="GET", url=f"http://{host}{encoded}?{query}")
    credentials = Credentials("AKID", "s3cr3t")
    if presigned:
        S3SigV4QueryAuth(credentials, "s3", "eu-west-9", expires=60).add_auth(request)
        theirs = dict(parse_qsl(urlsplit(str(request.url)).query))
        made = sigv4.presign(
            "GET",
            host,
            encoded,
            params,
            "AKID",
            "s3cr3t",
            "eu-west-9",
            at(theirs["X-Amz-Date"]),
            60,
        )
        assert dict(parse_qsl(made)) == theirs
    else:
        request.headers["x-amz-content-sha256"] = sigv4.EMPTY_SHA256
        S3SigV4Auth(credentials, "s3", "eu-west-9").add_auth(request)
        out = sigv4.sign(
            "GET", host, encoded, params, {}, sigv4.EMPTY_SHA256, "AKID", "s3cr3t", "eu-west-9",
            at(request.headers["X-Amz-Date"]),
        )  # fmt: skip
        assert out["authorization"] == request.headers["Authorization"]
