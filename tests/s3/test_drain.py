"""Draining the S3 proxy before it stops: a failing health check first, then no new connections."""

from __future__ import annotations

import signal
import time
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from tests.s3.conftest import S3Env


def test_healthz_fails_while_draining(env: S3Env) -> None:
    assert httpx.get(f"{env.proxy_url}/healthz").status_code == 200
    env.flock.proxy.drain_marker.touch()
    draining = httpx.get(f"{env.proxy_url}/healthz")
    assert (draining.status_code, draining.text) == (503, "draining")
    env.flock.proxy.drain_marker.unlink()
    assert httpx.get(f"{env.proxy_url}/healthz").status_code == 200


def test_the_proxy_drains_on_sigterm(env: S3Env) -> None:
    """Its health check fails at once while it keeps serving (FLOCK_S3_DRAIN_SECONDS), then it
    stops taking connections and exits."""
    proxy = env.flock.add_proxy(environ={"FLOCK_S3_DRAIN_SECONDS": "1"})
    try:
        sent = time.monotonic()
        proxy.process.send_signal(signal.SIGTERM)
        deadline = sent + 0.5
        while httpx.get(f"{proxy.url}/healthz").status_code != 503:
            assert time.monotonic() < deadline, "the health check should fail as soon as it drains"
            time.sleep(0.01)
        assert proxy.process.poll() is None, "it keeps serving through the drain"
        # A signed request is still answered (refused: this one isn't signed).
        assert httpx.get(f"{proxy.url}/b/k").status_code == 403
        assert proxy.process.wait(timeout=10) == 0
        assert time.monotonic() - sent >= 1.0
    finally:
        env.flock.proxies.remove(proxy)
        proxy.stop()
