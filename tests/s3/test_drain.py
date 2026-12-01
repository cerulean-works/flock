"""Draining the S3 proxy before it stops: a failing health check first, SIGTERM after."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import httpx

from app.api.src.s3_proxy import drain

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from tests.s3.conftest import S3Env

# Writes how long after starting it got SIGTERM, then exits.
CHILD = """
import signal, sys, time
start = time.monotonic()
def stop(sig, frame):
    print(f"{time.monotonic() - start:.2f}", flush=True)
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
print("ready", flush=True)
while True:
    time.sleep(0.05)
"""


def test_healthz_fails_while_draining(
    env: S3Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "draining"
    monkeypatch.setattr(drain, "MARKER", str(marker))
    assert httpx.get(f"{env.proxy_url}/healthz").status_code == 200
    marker.touch()
    draining = httpx.get(f"{env.proxy_url}/healthz")
    assert (draining.status_code, draining.text) == (503, "draining")
    marker.unlink()
    assert httpx.get(f"{env.proxy_url}/healthz").status_code == 200


def test_sigterm_reaches_the_server_after_the_drain(tmp_path: Path) -> None:
    marker = tmp_path / "draining"
    marker.touch()  # left over from an earlier run: removed at start
    wrapper = subprocess.Popen(
        [sys.executable, "-m", "app.api.src.s3_proxy.drain", "0.5", sys.executable, "-c", CHILD],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "FLOCK_DRAIN_MARKER": str(marker)},
    )
    assert wrapper.stdout is not None
    assert wrapper.stdout.readline().strip() == "ready"
    assert not marker.exists()

    sent = time.monotonic()
    wrapper.send_signal(signal.SIGTERM)
    deadline = sent + 0.4
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert marker.exists(), "the health check should fail as soon as the drain starts"
    assert wrapper.poll() is None, "the server keeps running through the drain"

    assert wrapper.wait(timeout=5) == 0
    assert time.monotonic() - sent >= 0.5
    assert wrapper.stdout.read().strip() != ""  # the server got SIGTERM and exited cleanly
