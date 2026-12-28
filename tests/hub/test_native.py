"""The Rust front for `flock` against the Python command, which is the reference: for the same
arguments and the same answers from Flock, both ask the same things and print the same text, or the
front hands the command over before it changes anything."""

import gzip
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

import pytest
from click.testing import CliRunner
from hypothesis import example, given, settings
from hypothesis import strategies as st

from flock.cli import credentials
from flock.cli.main import main

SOURCE = Path(__file__).resolve().parents[2] / "flock/cli/native"
HANDED_OVER = 97
DROPPED = "the connection"

# One worker builds the front and runs these.
pytestmark = pytest.mark.xdist_group("native")


def execute(command: list[str], timeout: float = 60, **options: Any) -> Any:
    """Runs `command`; one that loops or waits fails its test and doesn't hang the suite."""
    options = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, **options}
    return subprocess.run(command, text=True, check=False, timeout=timeout, **options)


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The front, built from this checkout."""
    if shutil.which("cargo") is None:
        if os.environ.get("CI"):
            pytest.fail("cargo isn't installed, so the Rust front can't be tested")
        pytest.skip("cargo isn't installed")
    target = os.environ.get("CARGO_TARGET_DIR") or str(tmp_path_factory.mktemp("target"))
    command = ["cargo", "build", "--locked", "--target-dir", target]
    built = execute(command, cwd=SOURCE, timeout=600)
    assert built.returncode == 0, built.stderr
    return f"{target}/debug/flock"


class FlockServer(ThreadingHTTPServer):
    """An API server that binds its port at once and listens when asked, so a test can be refused first."""

    def server_activate(self) -> None:
        pass

    def handle_error(self, request: Any, client_address: Any) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def listen(self, delay: float = 0.0) -> None:
        if delay == 0:
            self.socket.listen(self.request_queue_size)
            threading.Thread(target=self.serve_forever, daemon=True).start()
            return

        def later() -> None:
            time.sleep(delay)
            self.socket.listen(self.request_queue_size)
            self.serve_forever()

        threading.Thread(target=later, daemon=True).start()


class Flock:
    """An API that answers each route as `answers` says, `(status, body)`, and keeps the requests."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {}
        self.written: Any = None  # what a change is answered instead, as text, or DROPPED
        self.failures: list[Any] = []  # the next answers: (status, body) or a dict, or DROPPED
        self.requests: list[Any] = []
        flock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def answer(self) -> None:
                sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                url = urlsplit(self.path)
                query = dict(parse_qsl(url.query, keep_blank_values=True))
                route = url.path.removeprefix("/api/v1/")
                parts = [unquote(part) for part in route.split("/")]
                parsed = json.loads(sent) if sent else None
                flock.requests.append(
                    (self.command, parts, query, parsed, self.headers["Authorization"])
                )
                if self.command != "GET" and flock.written == DROPPED:
                    self.close_connection = True
                    return
                failure = flock.failures.pop(0) if flock.failures else None
                if failure == DROPPED:
                    self.close_connection = True
                    return
                headers: dict[str, str] = {}
                close = False
                trickle = 0.0
                if isinstance(failure, dict):
                    if failure.get("silent"):
                        time.sleep(failure["silent"])
                        self.close_connection = True
                        return
                    status, body = failure["status"], failure["body"]
                    headers, close = failure.get("headers", {}), failure.get("close", False)
                    trickle = failure.get("trickle", 0.0)
                elif failure is not None:
                    status, body = failure
                elif route == "me":
                    status, body = flock.answers["me"]
                else:
                    page = int(query.get("cursor") or query.get("before") or 0)
                    status, body = flock.answers["pages"][page]
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                data = b"" if status == 204 else data
                if self.command != "GET" and flock.written is not None:
                    status, data = 200 if status == 204 else status, flock.written.encode()
                headers = dict(headers)
                headers.setdefault("Content-Length", str(len(data)))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                if trickle:
                    third = len(data) // 3
                    for start, end in [(0, third), (third, 2 * third), (2 * third, len(data))]:
                        if start:
                            time.sleep(trickle)
                        self.wfile.write(data[start:end])
                        self.wfile.flush()
                else:
                    self.wfile.write(data)
                if close:
                    self.close_connection = True

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = answer

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = FlockServer(("127.0.0.1", 0), Handler)
        self.host = f"http://127.0.0.1:{self.server.server_port}"

    def listen(self, delay: float = 0.0) -> None:
        self.server.listen(delay)


@pytest.fixture(scope="module")
def flock(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Flock]:
    folder = tmp_path_factory.mktemp("native")
    python = folder / "python-flock"
    python.write_text(f"#!/bin/sh\n# flock.cli.main\nexit {HANDED_OVER}\n")
    python.chmod(0o755)
    flock = Flock()
    flock.listen()
    with pytest.MonkeyPatch.context() as patch:
        for name in list(os.environ):
            if name.startswith(("FLOCK_", "SSL_CERT_")) or name.lower().endswith("_proxy"):
                patch.delenv(name)
        patch.setenv("FLOCK_CONFIG_DIR", str(folder / "config"))
        patch.setenv("FLOCK_PYTHON", str(python))
        patch.setenv("FLOCK_HOST", flock.host)  # so nothing here reaches the real one
        patch.setenv("TZ", "Asia/Taipei")
        time.tzset()
        credentials.save(flock.host, "secret", {})
        yield flock
    time.tzset()
    flock.server.shutdown()


def compare(binary: str, flock: Flock, command: list[str]) -> bool:
    """Runs `command` both ways. False when the front handed it over."""
    flock.requests = []
    failures = list(flock.failures)
    front = execute([binary, *command])
    asked = flock.requests
    if front.returncode == HANDED_OVER:
        assert front.stdout == front.stderr == ""
        assert all(method == "GET" for method, *_ in asked)
        flock.failures = failures
        return False
    flock.requests = []
    flock.failures = list(failures)
    python = CliRunner().invoke(main, command)
    assert (front.returncode, front.stdout) == (python.exit_code, python.stdout)
    assert front.stderr == python.stderr
    assert asked == flock.requests
    return True


# ---------------------------------------------------------------------- what Flock answers

words = st.text(st.sampled_from("ab1-_.é &'\"<\\\n"), max_size=6)
names = st.from_regex(r"[a-z0-9][a-z0-9._-]{0,5}", fullmatch=True)
numbers = st.integers(0, 10**7)
times = st.floats(0, 4e9) | st.integers(0, 4 * 10**9)
sizes = st.none() | st.integers(0, 10**16)


def record(**fields: st.SearchStrategy[Any]) -> st.SearchStrategy[dict[str, Any]]:
    return st.fixed_dictionaries(fields)


orgs = record(name=names, display_name=words, role=st.sampled_from(["admin", "member"]))
profiles = record(
    name=words,
    email=words,
    default_org=st.none() | st.just("acme"),
    orgs=st.lists(orgs, max_size=3),
)
keys = record(
    org=names,
    endpoint=st.just("https://s3.test"),
    region=st.just("auto"),
    access_key_id=words,
    secret_access_key=words,
    expires_at=st.floats(3e9, 4e9) | st.integers(3 * 10**9, 4 * 10**9),
)
buckets = record(
    name=names,
    created_at=times,
    managed=st.sampled_from([None, False, "datasets"]),
    created_by=st.none() | record(email=words),
)
folders = record(path=names, name=names, models=st.integers(0, 3))
listed_datasets = record(path=names, version=st.none() | numbers)
listed_models = record(
    model=names, latest=st.none() | numbers, primary=st.none() | numbers, size=sizes
)
versions = record(
    model=st.just("acme/m"),
    org=st.sampled_from([None, "acme"]),
    name=st.sampled_from([None, "eval/m"]),
    project=st.sampled_from([None, "p"]),
    number=numbers,
    digest=st.just("d"),
    tags=st.lists(names, max_size=3),
    primary=st.booleans(),
    step=st.none() | numbers,
    total_bytes=st.integers(0, 10**16),
    created_at=st.none() | times,
)
moved = record(path=names, to=names, moved=st.booleans(), error=words)
refusals = st.tuples(
    st.sampled_from([206, 400, 401, 403, 404, 409, 500]),
    st.fixed_dictionaries({}, optional={"error": words, "command": words}),
)


def paged(*fields: tuple[str, st.SearchStrategy[Any]]) -> st.SearchStrategy[list[Any]]:
    """One to three pages of a folder, each naming the next."""
    page = st.fixed_dictionaries({key: st.lists(items, max_size=3) for key, items in fields})

    def linked(pages: list[dict[str, Any]]) -> list[Any]:
        cursors = [str(n) for n in range(1, len(pages))]
        joined = zip(pages, [*cursors, None], strict=True)
        return [(200, {"kind": "folder", "files": [], **p, "cursor": c}) for p, c in joined]

    return st.lists(page, min_size=1, max_size=3).map(linked)


def one(body: st.SearchStrategy[Any], status: int = 200) -> st.SearchStrategy[list[Any]]:
    return body.map(lambda found: [(status, found)])


# ---------------------------------------------------------------------- commands

refs = st.sampled_from(["acme/m", "acme/eval/m", "p:m", "p x:eval/m", "p&q:m"])
paths = st.sampled_from(["a", "a/b", "/a/", "a b?c#d%41", "é"])
tags = names | st.sampled_from(["v1?x", "v1#x", "a/b", "..", "%41", "é"])


def options(**values: st.SearchStrategy[str]) -> st.SearchStrategy[list[str]]:
    """Some of the options, each once, as `--name value` or `--name=value`."""
    pairs = [
        st.just([])
        | value.map(lambda v, n=name: [f"--{n.replace('_', '-')}", v])
        | value.map(lambda v, n=name: [f"--{n.replace('_', '-')}={v}"])
        for name, value in values.items()
    ]
    return st.tuples(*pairs).map(lambda found: [part for pair in found for part in pair])


def flags(*names: str) -> st.SearchStrategy[list[str]]:
    return st.lists(st.sampled_from(names), unique=True)


def line(*parts: Any) -> st.SearchStrategy[list[str]]:
    """A command's words and arguments: text, or strategies of one word or of several."""
    drawn = st.tuples(*(st.just(part) if isinstance(part, str) else part for part in parts))
    return drawn.map(
        lambda found: [w for part in found for w in ([part] if isinstance(part, str) else part)]
    )


org = options(org=st.just("acme"))
scope = options(project=st.sampled_from(["p", "acme/p", "p x", "a/b/c"]), org=st.just("acme"))
some_paths = st.lists(paths, min_size=1, max_size=3, unique=True)
key_options = options(
    ttl=st.sampled_from(["90s", "8h", "7d", "15"]),
    format=st.sampled_from(["env", "json", "process"]),
    org=st.just("acme"),
)
model_pages = paged(("models", listed_models), ("folders", folders))
dataset_pages = paged(("datasets", listed_datasets), ("folders", folders))
to_scope = options(to_project=st.just("q")) | flags("--to-global")

COMMANDS: dict[str, tuple[st.SearchStrategy[list[str]], st.SearchStrategy[list[Any]]]] = {
    "token": (line("token"), one(st.none())),
    "whoami": (line("whoami", flags("--json")), one(st.none())),
    "credentials": (line("s3", "credentials", key_options, flags("--read-only")), one(keys)),
    "buckets": (
        line("s3", "buckets", "list", org, flags("--json")),
        one(record(buckets=st.lists(buckets, max_size=3))),
    ),
    "create": (line("s3", "buckets", "create", some_paths, org), one(record(name=names), 201)),
    "delete": (line("s3", "buckets", "delete", "--yes", some_paths, org), one(st.none(), 204)),
    "datasets": (
        line("datasets", "list", st.just([]) | paths, scope),
        dataset_pages | one(record(kind=st.just("dataset"), path=names, version=numbers)),
    ),
    "fork": (
        line("datasets", "fork", paths, paths, options(version=names, org=st.just("acme"))),
        one(record(path=names, source=record(version=numbers)), 201),
    ),
    "move datasets": (
        line("datasets", "move", some_paths, paths, scope, to_scope),
        one(record(results=st.lists(moved, max_size=3))),
    ),
    "models": (
        line("models", "list", scope)
        | line("models", "list", st.sampled_from(["acme", "acme/eval", "p:", "p:eval"]), org),
        model_pages | one(record(kind=st.just("model"), name=names)),
    ),
    "versions": (line("models", "versions", refs, org), paged(("versions", versions))),
    "primary": (line("models", "primary", refs.map("{}@3".format), org), one(versions)),
    "tag": (line("models", "tag", refs, tags, org, flags("--move")), one(versions)),
    "untag": (line("models", "untag", refs, tags, org), one(st.none(), 204)),
    "move": (
        line("models", "move", refs, st.sampled_from(["b", "eval/b"]), org, to_scope),
        one(record(model=words)),
    ),
}


ACME = {"default_org": "acme"}
KEY = {
    "org": "acme",
    "endpoint": "https://s3.test",
    "region": "auto",
    "access_key_id": "id",
    "secret_access_key": "key",
}
EMPTY = {"kind": "folder", "datasets": [], "folders": [], "files": [], "cursor": None}

# Where the two once differed: a command, the answers and the profile, tried every time.
KNOWN: dict[str, list[Any]] = {
    "credentials": [
        (["s3", "credentials", "--format", "process"], [(200, {**KEY, "expires_at": end})], ACME)
        for end in (3e9 + 0.9999995, 3e9 + 0.999999)
    ],
    "buckets": [(["s3", "buckets", "list"], [(401, {"error": ""})], ACME)],
    "datasets": [
        (["datasets", "list"], [(200, {**EMPTY, "cursor": "1"}), (200, EMPTY)], ACME),
    ],
    "move datasets": [
        (["datasets", "move", "a", "b", "--project", "a/b/c"], [(200, {"results": []})], ACME),
    ],
}


@pytest.mark.parametrize("name", COMMANDS)
def test_the_front_does_what_python_does(binary: str, flock: Flock, name: str) -> None:
    commands, answers = COMMANDS[name]
    handled = 0

    @settings(max_examples=60)
    @given(commands, answers | refusals.map(lambda refusal: [refusal]), profiles)
    def check(command: list[str], pages: list[Any], profile: dict[str, Any]) -> None:
        nonlocal handled
        flock.answers = {"me": (200, profile), "pages": pages}
        same = compare(binary, flock, command)
        handled += same and (
            name == "token"
            or any(parts != ["me"] or name == "whoami" for _, parts, *_ in flock.requests)
        )

    for known in KNOWN.get(name, []):
        check = example(*known)(check)
    check()
    assert handled > 10  # with a request sent, except for those that send none but `me`


@pytest.mark.parametrize(
    "command",
    [
        ["s3", "buckets", "create", "a"],
        ["s3", "buckets", "delete", "--yes", "a"],
        ["datasets", "fork", "a", "b"],
        ["datasets", "move", "a", "b"],
        ["models", "primary", "acme/m@3"],
        ["models", "tag", "acme/m", "v"],
        ["models", "untag", "acme/m", "v"],
        ["models", "move", "acme/m", "b"],
    ],
    ids=" ".join,
)
@pytest.mark.parametrize("answer", ["", "null", "{}", "[]", "<html>", '{"results": [{}]}', DROPPED])
def test_a_change_is_never_sent_twice(
    binary: str, flock: Flock, command: list[str], answer: str
) -> None:
    """Whatever Flock answers to it, Python isn't asked to do it again."""
    version = {"model": "acme/m", "number": 3, "org": "acme", "name": "m", "project": None}
    flock.answers = {"me": (200, {"default_org": "acme"}), "pages": [(200, version)]}
    flock.requests, flock.written = [], answer
    try:
        run = execute([binary, *command])
    finally:
        flock.written = None
    assert run.returncode in (0, 1) and "panicked" not in run.stderr
    assert run.returncode or answer != "<html>"
    assert sum(method != "GET" for method, *_ in flock.requests) == 1


@pytest.mark.parametrize("status", [200, 202, 204])
def test_an_unexpected_status_is_a_failure(binary: str, flock: Flock, status: int) -> None:
    for command, right in [("create", 201), ("delete", 204)]:
        if status != right:
            flock.answers = {"me": (200, {"default_org": "acme"}), "pages": [(status, {})]}
            words = ["s3", "buckets", command, "a", *(["--yes"] if command == "delete" else [])]
            assert compare(binary, flock, words)
            assert execute([binary, *words]).returncode


PROFILE = {"default_org": "acme", "name": "A", "email": "a@b", "orgs": []}


def cut_gzip(status: int, answer: Any, *, drop: bool = False) -> dict[str, Any]:
    """An answer gzipped and cut short partway, as when a connection drops while it arrives."""
    full = gzip.compress(json.dumps(answer).encode())
    headers = {"Content-Encoding": "gzip"}
    if drop:
        headers["Content-Length"] = str(len(full))
    return {"status": status, "body": full[: len(full) // 2], "headers": headers, "close": drop}


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_failed_read_is_asked_again(binary: str, flock: Flock, status: int) -> None:
    flock.failures = [(status, b"")]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


def test_a_failed_read_with_bad_bytes_is_asked_again(binary: str, flock: Flock) -> None:
    flock.failures = [(502, b'{"error": "\xff"}')]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


def test_a_refusal_with_a_byte_order_mark_is_final(binary: str, flock: Flock) -> None:
    flock.failures = [(502, b'\xef\xbb\xbf{"error": "no"}')]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_large_response_header_is_read(binary: str, flock: Flock) -> None:
    flock.failures = [{"status": 200, "body": {"buckets": []}, "headers": {"X-Large": "a" * 70000}}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_huge_response_header_is_asked_again(binary: str, flock: Flock) -> None:
    flock.failures = [{"status": 502, "body": {}, "headers": {"X-Large": "a" * 150000}}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


@pytest.mark.parametrize("drop", [False, True], ids=["complete", "dropped"])
def test_a_gzip_answer_cut_short_is_asked_again(binary: str, flock: Flock, drop: bool) -> None:
    flock.failures = [cut_gzip(502, {"buckets": []}, drop=drop)]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


def test_a_cut_gzip_refusal_is_final(binary: str, flock: Flock) -> None:
    flock.failures = [cut_gzip(500, {"buckets": []})]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_truncated_key_answer_is_not_sent_again(binary: str, flock: Flock) -> None:
    key = {**KEY, "expires_at": 3.5e9}
    flock.requests = []
    flock.failures = [cut_gzip(200, key)]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, key)]}
    run = execute([binary, "s3", "credentials", "--format", "json"])
    assert run.returncode == 1
    assert [method for method, *_ in flock.requests] == ["POST"]


def test_a_lost_gzip_answer_is_asked_again(binary: str, flock: Flock) -> None:
    flock.failures = [cut_gzip(200, {"buckets": []}, drop=True)]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


def test_a_lost_key_gzip_answer_is_asked_again(binary: str, flock: Flock) -> None:
    key = {**KEY, "expires_at": 3.5e9}
    flock.failures = [cut_gzip(200, key, drop=True)]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, key)]}
    assert compare(binary, flock, ["s3", "credentials", "--format", "json"])
    assert [method for method, *_ in flock.requests] == ["POST", "POST"]


def test_a_gzip_answer_missing_its_trailer_still_reads(binary: str, flock: Flock) -> None:
    full = gzip.compress(json.dumps({"buckets": []}).encode())
    flock.failures = [{"status": 200, "body": full[:-2], "headers": {"Content-Encoding": "gzip"}}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_slow_answer_is_not_cut_at_thirty_seconds(binary: str, flock: Flock) -> None:
    flock.failures = [{"status": 200, "body": {"buckets": []}, "trickle": 16.0}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    started = time.monotonic()
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert time.monotonic() - started >= 32.0


def test_a_silent_server_times_out_and_is_asked_again(binary: str, flock: Flock) -> None:
    flock.requests = []
    flock.failures = [{"status": 200, "body": {}, "silent": 60.0}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    started = time.monotonic()
    run = execute([binary, "s3", "buckets", "list", "--org", "acme"], timeout=45)
    elapsed = time.monotonic() - started
    assert run.returncode == 0
    assert 29.0 <= elapsed < 40.0
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


@pytest.mark.parametrize("body", [b"\x1f", b"\x1f\x8b"], ids=["one-byte", "magic-only"])
def test_a_gzip_answer_cut_to_its_magic_is_asked_again(
    binary: str, flock: Flock, body: bytes
) -> None:
    flock.failures = [{"status": 502, "body": body, "headers": {"Content-Encoding": "gzip"}}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


@pytest.mark.parametrize(
    "extra",
    [{"suffix": b"junk"}, {"suffix": gzip.compress(b"{}")}],
    ids=["trailing", "two-members"],
)
def test_only_the_first_gzip_member_is_read(
    binary: str, flock: Flock, extra: dict[str, Any]
) -> None:
    full = gzip.compress(json.dumps({"buckets": []}).encode())
    flock.failures = [
        {"status": 200, "body": full + extra["suffix"], "headers": {"Content-Encoding": "gzip"}}
    ]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


@pytest.mark.parametrize("encoding", ["GZIP", "identity, gzip"])
def test_a_gzip_answer_is_read_whatever_its_header_says(
    binary: str, flock: Flock, encoding: str
) -> None:
    full = gzip.compress(json.dumps({"buckets": []}).encode())
    flock.failures = [{"status": 200, "body": full, "headers": {"Content-Encoding": encoding}}]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


@pytest.mark.parametrize(
    "failure",
    [
        {
            "status": 200,
            "body": b"not gzip, just some text",
            "headers": {"Content-Encoding": "gzip"},
        },
        {"status": 502, "body": b"not gzip", "headers": {"Content-Encoding": "gzip"}},
        {"status": 500, "body": b"not gzip", "headers": {"Content-Encoding": "gzip"}},
    ],
    ids=["corrupt", "502-short", "500-short"],
)
def test_a_corrupt_gzip_answer_is_final(binary: str, flock: Flock, failure: dict[str, Any]) -> None:
    flock.requests = []
    flock.failures = [failure]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    run = execute([binary, "s3", "buckets", "list", "--org", "acme"])
    assert run.returncode == 1
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_corrupt_gzip_answer_that_is_cut_is_final(binary: str, flock: Flock) -> None:
    flock.requests = []
    flock.failures = [
        {
            "status": 502,
            "body": b"not gzip, just some text",
            "headers": {"Content-Encoding": "gzip", "Content-Length": "100"},
            "close": True,
        }
    ]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    run = execute([binary, "s3", "buckets", "list", "--org", "acme"])
    assert run.returncode == 1
    assert [method for method, *_ in flock.requests] == ["GET"]


@pytest.mark.parametrize("failure", [(502, b""), DROPPED], ids=["502", "lost"])
def test_a_failed_key_request_is_asked_again(binary: str, flock: Flock, failure: Any) -> None:
    flock.failures = [failure]
    key = {**KEY, "expires_at": 3.5e9}
    flock.answers = {"me": (200, PROFILE), "pages": [(200, key)]}
    assert compare(binary, flock, ["s3", "credentials", "--format", "json"])
    assert [method for method, *_ in flock.requests] == ["POST", "POST"]


def test_a_key_request_with_an_error_is_final(binary: str, flock: Flock) -> None:
    flock.failures = [(502, {"error": "no"})]
    key = {**KEY, "expires_at": 3.5e9}
    flock.answers = {"me": (200, PROFILE), "pages": [(200, key)]}
    assert compare(binary, flock, ["s3", "credentials", "--format", "json"])
    assert [method for method, *_ in flock.requests] == ["POST"]


def test_a_lost_connection_is_asked_again(binary: str, flock: Flock) -> None:
    flock.failures = [DROPPED]
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET", "GET"]


def test_a_refused_connection_is_asked_again(
    binary: str, flock: Flock, monkeypatch: pytest.MonkeyPatch
) -> None:
    late = Flock()
    late.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    late.listen(delay=1.0)
    monkeypatch.setenv("FLOCK_HOST", late.host)
    monkeypatch.setenv("FLOCK_TOKEN", "secret")
    started = time.monotonic()
    try:
        assert compare(binary, late, ["s3", "buckets", "list", "--org", "acme"])
        assert time.monotonic() - started >= 1.0
    finally:
        late.server.shutdown()
        late.server.server_close()


def test_a_read_gives_up_after_five_tries(binary: str, flock: Flock) -> None:
    flock.requests, flock.failures = [], [(502, b"")] * 5
    flock.answers = {"me": (200, PROFILE), "pages": [(200, {"buckets": []})]}
    run = execute([binary, "s3", "buckets", "list", "--org", "acme"])
    assert run.returncode == 1 and "502" in run.stderr
    assert [method for method, *_ in flock.requests] == ["GET"] * 5


@pytest.mark.parametrize("status", [502, 503, 504])
def test_a_failed_whoami_is_handed_over(binary: str, flock: Flock, status: int) -> None:
    flock.failures = [(status, b"")]
    flock.answers = {"me": (200, PROFILE), "pages": []}
    assert not compare(binary, flock, ["whoami"])
    assert [method for method, *_ in flock.requests] == ["GET"]


def test_a_lost_whoami_asks_once(binary: str, flock: Flock) -> None:
    flock.requests, flock.failures = [], [DROPPED]
    flock.answers = {"me": (200, PROFILE), "pages": []}
    run = execute([binary, "whoami"])
    assert run.returncode == 1
    assert [method for method, *_ in flock.requests] == ["GET"]


@pytest.mark.parametrize(
    "answer",
    [(500, b""), (500, b"\xff"), (500, b'{"error": "\xff"}'), (502, {"error": "no"})],
    ids=["500", "not-utf8", "bad-utf8", "error"],
)
def test_a_refusal_is_final(binary: str, flock: Flock, answer: tuple[int, Any]) -> None:
    flock.answers = {"me": (200, PROFILE), "pages": [answer]}
    assert compare(binary, flock, ["s3", "buckets", "list", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["GET"]


@pytest.mark.parametrize(
    "failure",
    [(502, b""), (503, b""), (504, b""), (502, {"error": "no"})],
    ids=["502", "503", "504", "error"],
)
def test_a_change_is_not_sent_again_after_a_failure(
    binary: str, flock: Flock, failure: tuple[int, Any]
) -> None:
    flock.failures = [failure]
    flock.answers = {"me": (200, PROFILE), "pages": [(201, {"name": "a"})]}
    assert compare(binary, flock, ["s3", "buckets", "create", "a", "--org", "acme"])
    assert [method for method, *_ in flock.requests] == ["POST"]


@pytest.mark.parametrize("answer", ["", "null", "{}", "[]", "<html>", '{"results": [{}]}'])
def test_a_malformed_key_answer_is_not_sent_again(binary: str, flock: Flock, answer: str) -> None:
    flock.answers = {"me": (200, PROFILE), "pages": [(200, KEY)]}
    flock.requests, flock.written = [], answer
    try:
        run = execute([binary, "s3", "credentials", "--format", "json"])
    finally:
        flock.written = None
    assert run.returncode == 1 and "panicked" not in run.stderr
    assert [method for method, *_ in flock.requests] == ["POST"]


@pytest.mark.parametrize("answer", [b"<html>", []])
@pytest.mark.parametrize(
    "command", [["whoami"], ["models", "list"], ["s3", "buckets", "create", "a"]]
)
def test_a_profile_that_cant_be_read_is_handed_over(
    binary: str, flock: Flock, command: list[str], answer: Any
) -> None:
    flock.answers = {"me": (200, answer), "pages": []}
    assert not compare(binary, flock, command)


def test_a_reader_that_stops_early_ends_it_quietly(binary: str, flock: Flock) -> None:
    flock.answers = {"me": (403, {}), "pages": []}
    read, write = os.pipe()
    os.close(read)
    with os.fdopen(write, "wb") as closed:
        run = execute([binary, "token"], stdout=closed)
        refused = execute([binary, "models", "list"], stderr=closed)
    assert (run.returncode, run.stderr) == (1, "")
    assert (refused.returncode, refused.stdout) == (1, "")


@given(refusals)
@example((401, {"error": "wandb keys only work with the SDK"}))
def test_a_refused_whoami(binary: str, flock: Flock, refusal: tuple[int, Any]) -> None:
    flock.answers = {"me": refusal, "pages": []}
    compare(binary, flock, ["whoami"])


@pytest.mark.parametrize(
    "command",
    [
        ["s3", "buckets", "create", "a"],
        ["datasets", "list"],
        ["datasets", "fork", "a", "b"],
        ["datasets", "move", "a", "b"],
        ["models", "list"],
        ["models", "untag", "p:m", "v"],
    ],
    ids=" ".join,
)
@settings(max_examples=20)
@given(refusal=refusals)
@example(refusal=(403, {"error": "no", "command": "aws s3 mv"}))
def test_a_refused_profile_ends_a_command(
    binary: str, flock: Flock, command: list[str], refusal: tuple[int, Any]
) -> None:
    flock.answers = {"me": refusal, "pages": []}
    assert compare(binary, flock, command)
    assert [method for method, *_ in flock.requests] == ["GET"]


HANDED = [
    [],
    ["--help"],
    ["whoami", "--help"],
    ["eval", "run"],
    ["login"],
    ["models", "push", "a", "acme/m"],
    ["models", "versions", "m"],  # not a reference
    ["models", "untag", "acme/m", ".."],
    ["models", "move", "acme/m", "a//b"],
    ["models", "primary", "acme/m"],
    ["s3", "buckets", "delete", "a"],  # it asks first
    ["s3", "credentials", "--ttl", "soon"],
    ["datasets", "list", "--project", "other/p", "--org", "acme"],
    ["whoami", "--host", "https://elsewhere.test"],  # no sign-in for it
]


@pytest.mark.parametrize("command", HANDED, ids=" ".join)
def test_what_python_should_explain_is_handed_over(
    binary: str, flock: Flock, command: list[str]
) -> None:
    flock.answers = {"me": (200, {"default_org": "acme"}), "pages": []}
    assert not compare(binary, flock, command)
    assert flock.requests == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FLOCK_TOKEN", "secret\n"),
        ("HTTPS_PROXY", "http://proxy"),
        ("SSL_CERT_FILE", "/certificates.pem"),
        ("FLOCK_NATIVE", "0"),
    ],
)
def test_an_environment_python_should_read_is_handed_over(
    binary: str, flock: Flock, monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    assert not compare(binary, flock, ["s3", "buckets", "list"])


def test_util_linux_s_flock_isnt_taken_for_python_s(
    binary: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Many machines have another `flock`, which locks files."""
    for name in ("FLOCK_PYTHON", "VIRTUAL_ENV"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "flock").write_text("#!/bin/sh\necho locked\n")
    (tmp_path / "flock").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    run = execute([binary, "login"], cwd="/")
    assert run.returncode == 1 and "needs Flock's Python package" in run.stderr


@pytest.mark.skipif(not Path("/usr/bin/flock").exists(), reason="no flock that locks files")
def test_arguments_for_the_flock_that_locks_files_go_to_it(binary: str, tmp_path: Path) -> None:
    command = [binary, "-n", str(tmp_path / "lock"), "echo", "locked"]
    run = execute(command)
    assert (run.returncode, run.stdout) == (0, "locked\n")


@pytest.mark.skipif(not Path("/usr/bin/flock").exists(), reason="no flock that locks files")
def test_a_lock_file_here_is_for_that_flock_too(binary: str, tmp_path: Path) -> None:
    (tmp_path / "queue.lock").touch()
    run = execute([binary, "queue.lock", "echo", "locked"], cwd=tmp_path)
    assert (run.returncode, run.stdout) == (0, "locked\n")


def test_a_mistyped_command_that_names_a_folder_is_for_python(
    binary: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "dataset").mkdir()
    monkeypatch.setenv("FLOCK_PYTHON", str(python_flock(tmp_path / "chosen", "python")))
    run = execute([binary, "dataset", "echo", "locked"], cwd=tmp_path)
    assert (run.returncode, run.stdout) == (0, "python\n")


def python_flock(folder: Path, says: str) -> Path:
    script = folder / "bin/flock"
    script.parent.mkdir(parents=True)
    script.write_text(f"#!/bin/sh\n# flock.cli.main\necho {says}\n")
    script.chmod(0o755)
    return script


def test_only_a_chosen_python_is_run(
    binary: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The folder it's run from may be shared, so no `flock` is run for being in it."""
    planted = tmp_path / "work"
    for folder in (planted, planted / ".venv", tmp_path / ".venv"):
        python_flock(folder, "planted")
    shutil.copy(planted / "bin/flock", planted / "flock")
    chosen = python_flock(tmp_path / "chosen", "$PATH")

    def run(**env: str) -> tuple[int, str]:
        for name in ("FLOCK_PYTHON", "VIRTUAL_ENV"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("PATH", "/nowhere")
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        done = execute([binary, "login"], cwd=planted)
        return done.returncode, done.stdout

    for env in (
        {},
        {"VIRTUAL_ENV": ""},
        {"VIRTUAL_ENV": ".venv"},
        {"FLOCK_PYTHON": "flock"},
        {"FLOCK_PYTHON": "./flock"},
        {"PATH": ""},
        {"PATH": ":/nowhere:."},
    ):
        assert run(**env) == (1, ""), env
    first = f"{chosen.parent}:"
    assert run(FLOCK_PYTHON=str(chosen)) == (0, f"{first}/nowhere\n")
    assert run(VIRTUAL_ENV=str(tmp_path / "chosen")) == (0, f"{first}/nowhere\n")
    assert run(PATH=str(chosen.parent)) == (0, f"{first}{chosen.parent}\n")


def test_a_python_that_is_the_front_itself_is_refused(
    binary: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLOCK_PYTHON", binary)
    run = execute([binary, "login"])
    assert run.returncode == 1 and "FLOCK_PYTHON" in run.stderr
