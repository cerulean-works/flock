"""What `flock.hub`'s clients do when Flock or its S3 proxy fails for a while, against a small server that fails as they have."""

import datetime as dt
import json
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from flock.hub import s3
from flock.hub.s3 import client as s3_client
from flock.hub.s3.client import _Api, pause

CUT = 0  # an answer that promises 5 bytes and drops the connection after 2


class Server(ThreadingHTTPServer):
    """Flock's API and its S3 proxy in one. The next requests are answered `failures`, in order."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.failures: list[tuple[int, str]] = []
        self.known = ""  # the only key the store knows
        self.issues = True  # whether the API hands out keys
        self.issued = 0
        self.asked: list[str] = []
        self.lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server  # ty: ignore[invalid-mutable-override]

    def answer(self, status: int, body: bytes = b"", length: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_any(self) -> None:
        size = int(self.headers.get("Content-Length", 0))
        self.rfile.read(size)
        with self.server.lock:
            self.server.asked.append(f"{self.command} {self.path.split('?')[0]}")
            failure = self.server.failures.pop(0) if self.server.failures else None
            if size == 0 and "Expect" in self.headers:  # as the hub's gateway does
                failure = (502, "BadGateway")
            if failure is None and self.path == "/api/v1/s3/credentials":
                if self.server.issues:
                    self.server.issued += 1
                    self.server.known = f"KEY{self.server.issued}"
                else:
                    failure = (502, "")
        if failure is not None:
            status, code = failure
            if status == CUT:
                self.answer(200, b"by", length=5)
                self.close_connection = True
                return
            body = f"<Error><Code>{code}</Code><Message>no</Message></Error>".encode()
            if code == "json":
                body = b'{"error": "Lance could not read it"}'
            self.answer(status, body)
        elif self.path.startswith("/api/"):
            host, port = self.server.server_address[:2]
            place = {"endpoint": f"http://{host}:{port}", "region": "auto"}
            key = {
                **place,
                "s3": place,
                "org": "acme",
                "access_key_id": self.server.known,
                "secret_access_key": "secret",
                "expires_at": time.time() + 3600,
            }
            self.answer(200, json.dumps(key).encode())
        elif f"Credential={self.server.known}/" not in self.headers["Authorization"]:
            self.answer(403, b"<Error><Code>InvalidAccessKeyId</Code></Error>")
        else:
            self.answer(200, b"bytes" if self.command == "GET" else b"")

    do_GET = do_HEAD = do_PUT = do_POST = handle_any

    def log_message(self, format: str, *args: object) -> None:
        """Nothing: the test's output stays clean."""


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    server = Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("FLOCK_HOST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("FLOCK_TOKEN", "a-token")
    # The waits between tries, without the waiting.
    monkeypatch.setattr(s3_client.random, "uniform", lambda _low, _high: 0.0)
    yield server
    server.shutdown()
    server.server_close()


def test_a_client_outlasts_a_proxy_that_restarts(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.failures = [(502, "BadGateway")] * 4
    assert client.get_object(Bucket="data", Key="x")["Body"].read() == b"bytes"
    server.failures = [(503, "SlowDown")] * 4
    client.put_object(Bucket="data", Key="x", Body=b"")
    assert server.failures == []


def test_an_empty_object_is_put_at_the_first_try(server: Server, tmp_path: Path) -> None:
    client = s3.credentials(patience=0).boto3_client()
    server.asked.clear()
    (tmp_path / "empty").touch()
    client.upload_file(str(tmp_path / "empty"), "data", "x")
    client.put_object(Bucket="data", Key="x", Body=b"")
    client.put_object(Bucket="data", Key="x", Body=b"bytes")
    assert server.asked == ["PUT /data/x"] * 3


def test_a_batch_job_can_ask_for_more_patience(server: Server) -> None:
    impatient = s3.credentials().boto3_client()
    patient = s3.credentials(patience=900).boto3_client()
    server.failures = [(502, "BadGateway")] * 20
    with pytest.raises(ClientError, match="BadGateway"):
        impatient.get_object(Bucket="data", Key="x")
    assert len(server.failures) == 15
    patient.head_bucket(Bucket="data")


@pytest.mark.parametrize("operation", ["get_object", "head_object"])
def test_a_store_that_forgot_its_keys_gets_one_new_key(server: Server, operation: str) -> None:
    client = s3.credentials().boto3_client()
    server.known = "none"
    server.failures = [(502, "BadGateway")] * 3  # it forgets them by restarting
    threads = [
        threading.Thread(target=getattr(client, operation), kwargs={"Bucket": "data", "Key": "x"})
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert server.issued == 2
    getattr(client, operation)(Bucket="data", Key="x")


def test_requests_refused_together_share_a_renewal_that_fails(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.known, server.issues = "none", False
    server.asked.clear()
    with ThreadPoolExecutor(8) as pool:
        reads = [pool.submit(client.get_object, Bucket="data", Key="x") for _ in range(8)]
    assert all(isinstance(read.exception(), ClientError) for read in reads)  # the store's refusal
    assert server.asked.count("POST /api/v1/s3/credentials") == 5  # one patience, not eight


@pytest.mark.parametrize(("left", "tries"), [(200, 1), (10, 5)])
def test_a_key_that_still_works_outlasts_an_api_that_does_not(
    server: Server, left: int, tries: int
) -> None:
    credentials = s3.credentials()
    client = credentials.boto3_client()
    server.issues = False
    client._request_signer._credentials._expiry_time = dt.datetime.now(dt.UTC) + dt.timedelta(
        seconds=left
    )
    server.asked.clear()
    with ThreadPoolExecutor(8) as pool:
        reads = [pool.submit(client.get_object, Bucket="data", Key="x") for _ in range(8)]
    failures = [read.exception() for read in reads]
    if tries == 1:
        assert failures == [None] * 8
        return
    assert all(isinstance(failure, s3.S3Error) for failure in failures)
    assert server.asked == ["POST /api/v1/s3/credentials"] * tries


def test_current_keeps_a_key_with_time_left(server: Server) -> None:
    credentials = s3.credentials()
    held = credentials.current()
    server.issues = False
    credentials._issued_at -= 3600
    held["expires_at"] = time.time() + 200
    server.asked.clear()
    assert credentials.current() is held
    assert credentials.current() is held
    assert len(server.asked) == 1
    held["expires_at"] = time.time() + 10
    with pytest.raises(s3.S3Error, match="502"):
        credentials.current()


def test_a_head_refused_for_an_expired_key_gets_a_new_one(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.failures = [(400, "ExpiredToken")]
    client.head_object(Bucket="data", Key="x")
    assert server.issued == 2


def test_a_forbidden_head_costs_one_try_for_a_key(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.issues = False
    server.asked.clear()
    server.failures = [(403, "AccessDenied")]
    with pytest.raises(ClientError, match="403"):
        client.head_object(Bucket="data", Key="x")
    assert server.asked == ["HEAD /data/x", "POST /api/v1/s3/credentials"]
    client.get_object(Bucket="data", Key="x")  # the key it had still serves


def test_a_refusal_is_final(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.asked.clear()
    server.failures = [(403, "AccessDenied")]
    with pytest.raises(ClientError, match="AccessDenied"):
        client.get_object(Bucket="data", Key="x")
    server.failures = [(404, "NoSuchKey")]
    with pytest.raises(ClientError, match="NoSuchKey"):
        client.get_object(Bucket="data", Key="x")
    assert server.asked == ["GET /data/x"] * 2


def test_a_body_cut_short_is_read_again(server: Server) -> None:
    client = s3.credentials().boto3_client()
    server.failures = [(CUT, "")] * 2
    assert s3.read(client, "data", "x") == b"bytes"
    server.failures = [(CUT, "")]
    with pytest.raises(BotoCoreError):
        s3.read(client, "data", "x", patience=0)
    server.asked.clear()
    assert s3.read(client, "data", "x", (5, 5)) == b""
    assert server.asked == []


def test_lance_outlasts_more_failures_than_its_own_three_tries(server: Server) -> None:
    lance = pytest.importorskip("lance")
    options = s3.credentials().storage_options()
    server.asked.clear()
    server.failures = [(502, "BadGateway")] * 5
    with pytest.raises((OSError, ValueError)):  # the server holds no dataset
        lance.dataset("s3://data/x", version=1, storage_options=options)
    assert len(set(server.asked[:6])) == 1
    with mock.patch.dict(os.environ):
        assert (
            s3.get_process("acme")["OBJECT_STORE_CLIENT_MAX_RETRIES"]
            == options["client_max_retries"]
        )
        os.environ["OBJECT_STORE_CLIENT_MAX_RETRIES"] = "2"  # the caller's own choice stands
        assert s3.get_process("acme")["OBJECT_STORE_CLIENT_MAX_RETRIES"] == "2"


def test_the_api_is_asked_again_only_when_that_does_no_harm(server: Server) -> None:
    api = _Api(None, None)
    server.failures = [(502, "")] * 2
    assert api.call("GET", "me")["org"] == "acme"
    server.failures = [(502, "")]
    with pytest.raises(s3.S3Error, match="502"):
        api.call("POST", "orgs/acme/buckets", {"name": "more"})
    server.failures = [(502, "json")]
    with pytest.raises(s3.S3Error, match="Lance could not read it"):
        api.call("GET", "me")
    server.failures = [(502, "")]  # a key nobody received is one nobody uses
    s3.credentials()


def test_waits_double_and_add_up_to_the_patience() -> None:
    assert [pause(failures, 15) is None for failures in range(1, 6)] == [False] * 4 + [True]
    assert pause(1, 0) is None
    assert all(15 <= (pause(9, 900) or 0) <= 30 for _ in range(100))
