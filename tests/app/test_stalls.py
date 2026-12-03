from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest

from app.api.src.core.stalls import watch_stalls


def block_the_loop(seconds: float) -> None:
    time.sleep(seconds)


def test_a_blocked_loop_is_logged_with_its_stack(caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        stop = watch_stalls(threshold=0.2)
        try:
            await asyncio.sleep(0.1)
            block_the_loop(0.6)
            await asyncio.sleep(0.1)  # the heartbeat runs, and logs how long the stall was
        finally:
            stop()

    with caplog.at_level(logging.WARNING, logger="app.api.src.core.stalls"):
        asyncio.run(main())
    messages = [record.getMessage() for record in caplog.records]
    assert any("is blocked" in m and "block_the_loop" in m for m in messages), messages
    assert any("was blocked for" in m for m in messages), messages


def test_an_idle_loop_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        stop = watch_stalls(threshold=0.2)
        try:
            await asyncio.sleep(0.6)
        finally:
            stop()

    with caplog.at_level(logging.WARNING, logger="app.api.src.core.stalls"):
        asyncio.run(main())
    assert not caplog.records


def test_a_stopped_loop_ends_the_watch(caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        watch_stalls(threshold=0.1)  # never closed, like a server killed mid-run

    with caplog.at_level(logging.WARNING, logger="app.api.src.core.stalls"):
        asyncio.run(main())
        time.sleep(0.5)
    assert not caplog.records
    assert not any(t.name == "stall-watch" for t in threading.enumerate())
