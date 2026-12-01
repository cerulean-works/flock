"""Runs a server and drains it before it stops.

On SIGTERM, the health check starts failing while the server keeps serving, so a load balancer
that polls it stops sending new requests. Only then does the server get SIGTERM and close.

    python -m app.api.src.s3_proxy.drain SECONDS COMMAND...
"""

import os
import signal
import subprocess
import sys
import time

# Present while the process drains. Each container has its own /tmp.
MARKER = os.environ.get("FLOCK_DRAIN_MARKER", "/tmp/flock-draining")


def draining() -> bool:
    return os.path.exists(MARKER)


def main() -> int:
    seconds, command = float(sys.argv[1]), sys.argv[2:]
    if os.path.exists(MARKER):
        os.unlink(MARKER)
    child = subprocess.Popen(command)

    def drain(sig: int, frame: object) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        open(MARKER, "w").close()
        time.sleep(seconds)
        child.send_signal(signal.SIGTERM)

    signal.signal(signal.SIGTERM, drain)
    signal.signal(signal.SIGINT, lambda sig, frame: child.send_signal(signal.SIGINT))
    return child.wait()


if __name__ == "__main__":
    sys.exit(main())
