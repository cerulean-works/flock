"""Logs where the event loop is stuck when something blocks it.

The API serves every request, its health check included, from one event loop: CPU work or a
blocking call on it stalls them all, and a stall of about 30 seconds fails the health check
three times, so Swarm restarts the task. The loop can't report on itself while it's blocked,
so a thread watches a heartbeat the loop keeps and logs the loop thread's stack.
"""

import asyncio
import sys
import threading
import time
import traceback
from collections.abc import Callable

from app.api.src import metrics, telemetry

log = telemetry.logger(__name__)


def watch_stalls(threshold: float = 1.0, again: float = 10.0) -> Callable[[], None]:
    """Watch the running loop: once it has been blocked for ``threshold`` seconds, log the
    stack it is blocked in, again every ``again`` seconds while it stays blocked, and how long
    the stall lasted once it ends. Returns a function that stops watching."""
    loop = asyncio.get_running_loop()
    loop_thread = threading.get_ident()
    last = time.monotonic()
    stop = threading.Event()
    every = threshold / 10

    async def beat() -> None:
        nonlocal last
        while True:
            now = time.monotonic()
            metrics.LOOP_DELAY.record(max(0.0, now - last - every))
            if now - last > threshold:
                log.warning("the event loop was blocked", duration_ms=round((now - last) * 1000))
            last = now
            await asyncio.sleep(every)

    def watch() -> None:
        reported = 0.0  # how far into the current stall its stack was last logged
        while not stop.wait(threshold / 4):
            if not loop.is_running():  # stopped without closing the watch (a killed server)
                return
            blocked = time.monotonic() - last
            if blocked < threshold:
                reported = 0.0
            elif not reported or blocked - reported >= again:
                frame = sys._current_frames().get(loop_thread)
                stack = "".join(traceback.format_stack(frame)) if frame is not None else "?\n"
                log.warning(
                    "the event loop is blocked", duration_ms=round(blocked * 1000), stack=stack
                )
                reported = blocked

    task = asyncio.create_task(beat())
    threading.Thread(target=watch, name="stall-watch", daemon=True).start()

    def close() -> None:
        stop.set()
        task.cancel()

    return close
