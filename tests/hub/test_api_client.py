"""The connection `flock.hub`'s API calls share, against a small server that counts connections."""

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from flock.hub import datasets, models
from flock.hub.datasets._forks import _Session
from flock.hub.s3.client import _Api

PAGES = {
    None: {"kind": "folder", "datasets": [{"path": "a", "version": 1}], "cursor": "2"},
    "2": {"kind": "folder", "datasets": [{"path": "b", "version": 1}], "cursor": None},
}


class Server(ThreadingHTTPServer):
    """Answers the routes these tests call, and remembers each connection opened."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.opened = 0


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 3  # the server drops a connection idle for this long

    def setup(self) -> None:
        super().setup()
        assert isinstance(self.server, Server)
        self.server.opened += 1

    def do_GET(self) -> None:
        if self.path == "/api/v1/me":
            body = b'{"default_org": "acme"}'
        elif "/datasets/at" in self.path:
            page = PAGES["2" if "cursor=2" in self.path else None]
            body = json.dumps({"folders": [], "files": [], **page}).encode()
        else:
            body = b'{"kind": "folder", "models": [], "folders": [], "cursor": null}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Nothing: the test's output stays clean."""


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    server = Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("FLOCK_HOST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("FLOCK_TOKEN", "a-token")
    yield server
    server.shutdown()
    server.server_close()


def test_a_command_s_calls_share_one_connection(server: Server) -> None:
    found = datasets.list_datasets()
    assert [d["path"] for d in found["datasets"]] == ["a", "b"]
    models.list_models()
    assert server.opened == 1


def test_the_client_works_after_a_session_ends(server: Server) -> None:
    assert _Session(None).org == "acme"
    assert _Api(None, None).default_org(None) == "acme"


def test_a_session_keeps_the_sign_in_it_began_with(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _Session(None)
    monkeypatch.setenv("FLOCK_HOST", "http://127.0.0.1:1")  # signed in elsewhere meanwhile
    assert session.call("GET", "at")["kind"] == "folder"


def test_a_name_that_isnt_an_org_s_is_a_dataset_error(server: Server) -> None:
    for call in (lambda: datasets.list_datasets(org=".."), lambda: datasets.fork("a", "b", org="")):
        with pytest.raises(datasets.DatasetError, match="isn't a name"):
            call()


def test_an_idle_connection_goes_before_the_server_drops_it(server: Server) -> None:
    api = _Api(None, None)
    api.call("GET", "me")
    time.sleep(2.2)  # past the client's limit, before the server's
    api.call("GET", "me")
    assert server.opened == 2


def test_another_token_has_its_own_client(server: Server) -> None:
    assert _Api(None, "one").client is not _Api(None, "two").client
