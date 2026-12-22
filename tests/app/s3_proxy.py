"""The S3 proxy for tests (047, D310): finding or building its binary, and running it, as the
proxy and as its admin API."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import functools
import hashlib
import os
import platform
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

import asyncpg
import httpx
import pytest

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from app.api.src.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "app/s3-proxy"
NAME = "flock-s3-proxy"
ADMIN_TOKEN = "test-admin-token"
KEPT = 5  # binaries of other sources that stay in the cache


# ---------------------------------------------------------------------- the binary


@functools.cache
def proxy_binary() -> str:
    """``FLOCK_TEST_S3_PROXY``, else one built from this checkout: by a local ``cargo``, else by
    Docker. Built once per state of the sources, whichever worker or checkout asks first."""
    given = os.environ.get("FLOCK_TEST_S3_PROXY")
    if given:
        if not os.access(given, os.X_OK) or Path(given).is_dir():
            pytest.fail(f"FLOCK_TEST_S3_PROXY={given} isn't an executable file", pytrace=False)
        return given
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "flock-tests"
    cache.mkdir(parents=True, exist_ok=True)
    binary = cache / f"{NAME}-{sources_hash()}"
    # Workers of one run share its id, and so what went wrong in a build one of them tried.
    failed = binary.with_name(f"{binary.name}.failed")
    run = os.environ.get("PYTEST_XDIST_TESTRUNUID", str(os.getpid()))
    with (cache / f"{NAME}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one builds, the others wait
        if not binary.exists():
            tried, _, error = failed.read_text().partition("\n") if failed.exists() else ("",) * 3
            if tried != run:
                error = build(binary)
            if error:
                failed.write_text(f"{run}\n{error}")
                pytest.fail(
                    "These tests run the S3 proxy, which couldn't be built. Install Rust or "
                    f"Docker, or set FLOCK_TEST_S3_PROXY to a binary of {SOURCE}.\n{error}",
                    pytrace=False,
                )
            failed.unlink(missing_ok=True)
        os.utime(binary)
        others = [p for p in cache.glob(f"{NAME}-*") if p != binary and ".failed" not in p.name]
        for old in sorted(others, key=lambda p: p.stat().st_mtime, reverse=True)[KEPT:]:
            old.unlink(missing_ok=True)
    return str(binary)


def sources_hash() -> str:
    """Of everything the binary is built from (see ``Dockerfile.dockerignore``)."""
    digest = hashlib.sha256(platform.machine().encode())
    files = [SOURCE / name for name in ("Cargo.toml", "Cargo.lock", "Dockerfile")]
    for folder in ("migrations", "src"):
        files += sorted(path for path in (SOURCE / folder).rglob("*") if path.is_file())
    for path in files:
        data = path.read_bytes()
        digest.update(f"{path.relative_to(SOURCE)} {len(data)}\n".encode() + data)
    return digest.hexdigest()[:16]


def build(binary: Path) -> str:
    """Build ``binary``; returns what went wrong, or ""."""
    errors = []
    with tempfile.TemporaryDirectory(prefix="flock-s3-proxy-") as made:
        cargo = ["cargo", "build", "--release", "--locked", "--bin", NAME]
        docker = ["docker", "build", "-f", str(SOURCE / "Dockerfile"), "-o", made, str(ROOT)]
        for command, cwd, out in (
            (cargo, SOURCE, Path(os.environ.get("CARGO_TARGET_DIR", "target")) / "release" / NAME),
            (docker, ROOT, Path(made) / "usr/local/bin" / NAME),
        ):
            if shutil.which(command[0]) is None:
                errors.append(f"{command[0]} isn't installed")
                continue
            env = {**os.environ, "DOCKER_BUILDKIT": "1"}
            done = subprocess.run(
                command, cwd=cwd, env=env, capture_output=True, text=True, check=False
            )
            if done.returncode:
                errors.append(f"{' '.join(command)} failed:\n{done.stderr[-4000:]}")
                continue
            # The one in the cache is whole or not there.
            partial = binary.with_name(f"partial-{binary.name}")
            shutil.copy(cwd / out, partial)
            partial.chmod(0o755)
            # A usage error, if it runs here at all.
            try:
                works = subprocess.run(
                    [partial, "healthcheck", "-"], capture_output=True, check=False
                )
            except OSError as e:
                errors.append(f"{command[0]} built a binary that doesn't run here: {e}")
                continue
            if works.returncode != 2:
                errors.append(f"{command[0]} built a binary that doesn't run here: {works.stderr}")
                continue
            partial.replace(binary)
            return ""
    return "\n".join(errors)


# ---------------------------------------------------------------------- its processes


def reserve_port() -> socket.socket:
    """A port no one else gets while the socket is open. The binary can still listen on it."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    return sock


class Process:
    """The binary, listening on ``sock``'s port of 127.0.0.1."""

    ARGS: tuple[str, ...] = ()
    PORT = "FLOCK_S3_PORT"

    def __init__(
        self, env: dict[str, str], sock: socket.socket | None = None, wait: bool = True
    ) -> None:
        self._sock = sock or reserve_port()
        self.port = self._sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        values = {
            "FLOCK_S3_HOST": "127.0.0.1",
            "FLOCK_LOG_LEVEL": "warning",
            self.PORT: str(self.port),
            **env,
        }
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("FLOCK_")}
        self._env = inherited | values
        self.start(wait)

    def binary(self) -> str:
        return proxy_binary()

    def start(self, wait: bool = True) -> None:
        """Again, after ``kill``, too."""
        self.process = subprocess.Popen([self.binary(), *self.ARGS], env=self._env)
        if wait:
            self.wait_until_healthy()

    def kill(self) -> None:
        """As a node that dies would. The port stays its own."""
        self.process.kill()
        self.process.wait()

    def healthy(self) -> bool:
        try:
            return httpx.get(f"{self.url}/healthz", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def wait_until_healthy(self, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while not self.healthy():
            if time.monotonic() > deadline or self.process.poll() is not None:
                self.stop()
                raise RuntimeError(f"{NAME} {' '.join(self.ARGS)} failed to start")
            time.sleep(0.01)

    def stop(self) -> None:
        self._sock.close()
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()


class AdminServer(Process):
    """The admin API (047, D306) of the proxy database at ``database_url``."""

    ARGS = ("admin",)
    PORT = "FLOCK_S3_ADMIN_PORT"

    def __init__(self, database_url: str, sock: socket.socket | None = None) -> None:
        self.database_url = database_url
        env = {"FLOCK_S3_DATABASE_URL": database_url, "FLOCK_S3_ADMIN_TOKEN": ADMIN_TOKEN}
        super().__init__(env, sock)


class ProxyServer(Process):
    """The proxy in front of ``settings``' S3 server, with the database at ``database_url``. Its
    test hooks say which notifications it has handled, and write what it has yet to write."""

    def __init__(
        self,
        database_url: str,
        settings: Settings,
        sock: socket.socket | None = None,
        environ: dict[str, str] | None = None,
        wait: bool = True,
    ) -> None:
        self.database_url = database_url
        self._dir = tempfile.TemporaryDirectory(prefix="flock-s3-proxy-")
        self.drain_marker = Path(self._dir.name) / "draining"
        values = {
            "FLOCK_S3_DATABASE_URL": database_url,
            "FLOCK_WEB_URL": settings.web_url,
            "FLOCK_S3_UPSTREAM_ENDPOINT": settings.s3_upstream_endpoint,
            "FLOCK_S3_UPSTREAM_REGION": settings.s3_upstream_region,
            "FLOCK_S3_UPSTREAM_ACCESS_KEY_ID": settings.s3_upstream_access_key_id,
            "FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY": settings.s3_upstream_secret_access_key,
            "FLOCK_S3_PUBLIC_URL": settings.s3_public_url,
            "FLOCK_S3_POOL_SIZE": "8",
            "FLOCK_S3_WORKERS": "2",
            "FLOCK_S3_STATS_SECONDS": "0",
            "FLOCK_S3_TEST_HOOKS": "1",
            "FLOCK_DRAIN_MARKER": str(self.drain_marker),
            **(environ or {}),
        }
        super().__init__({k: v for k, v in values.items() if v}, sock, wait)

    def catch_up(self, timeout: float = 10) -> None:
        """Return once the proxy has handled every notification its database has sent so far:
        PostgreSQL delivers in commit order, so once one of ours arrives, the others have."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            # Another each second: none reach a proxy that has yet to connect again.
            marker = f"marker-{os.urandom(8).hex()}"
            asyncio.run(execute(self.database_url, "SELECT pg_notify('flock_s3', $1)", marker))
            again = time.monotonic() + 1
            while time.monotonic() < again:
                if ["flock_s3", marker] in self.notifications():
                    return
                time.sleep(0.005)
        raise AssertionError("the proxy hears no notifications")

    def notifications(self) -> list[list[str]]:
        return httpx.get(f"{self.url}/_flock/notifications", timeout=5).json()

    def flush(self) -> None:
        """Have it write when keys and grants were last used now, not within the minute."""
        assert httpx.get(f"{self.url}/_flock/flush", timeout=30).status_code == 200

    def stop(self) -> None:
        super().stop()
        self._dir.cleanup()


async def execute(url: str, query: str, *args: object) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(url)
    try:
        return await conn.fetch(query, *args)
    finally:
        await conn.close()


class Relay:
    """A TCP relay to the PostgreSQL server of ``database_url``, whose ``url`` leads through it:
    ``cut`` it, and that server is gone for whoever uses it, and only for them."""

    def __init__(self, database_url: str) -> None:
        login, _, rest = database_url.rpartition("@")
        address, _, name = rest.partition("/")
        host, _, port = address.partition(":")
        self._target = (host, int(port))
        self._reserved = reserve_port()
        self._port = self._reserved.getsockname()[1]
        self.url = f"{login}@127.0.0.1:{self._port}/{name}"
        self._writers: set[asyncio.StreamWriter] = set()
        self._server: asyncio.Server | None = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self.mend()

    def _call(self, coro: Coroutine[Any, Any, None]) -> None:
        asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=10)

    async def _pump(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        with contextlib.suppress(OSError):
            while data := await reader.read(1 << 16):
                writer.write(data)
                await writer.drain()
        self._writers.discard(writer)
        writer.close()

    async def _connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        there, back = await asyncio.open_connection(*self._target)
        await asyncio.gather(self._pump(reader, back), self._pump(there, writer))

    def cut(self) -> None:
        async def cut() -> None:
            assert self._server is not None
            self._server.close()
            for writer in list(self._writers):
                writer.transport.abort()

        self._call(cut())

    def mend(self) -> None:
        async def mend() -> None:
            self._server = await asyncio.start_server(
                self._connected, "127.0.0.1", self._port, reuse_address=True
            )

        self._call(mend())

    def stop(self) -> None:
        self.cut()
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=10)
        self._reserved.close()
