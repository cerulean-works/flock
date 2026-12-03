"""Benchmark the Python and Rust S3 proxies against the same upstream (after ``setup.py up``).

Each proxy runs pinned to the same cores (``--proxy-cpus``, 4 by default as in production), the
load generator (``flock-s3-bench``) on the others. For every scenario it records the client's
throughput and latencies, and the proxy's CPU time (all its processes and threads) and peak RSS.

    uv run --no-sync python app/s3-proxy/bench/run.py --out results.json [--targets python,rust]
"""

import argparse
import json
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
TARGET = ROOT / "app/s3-proxy/target/release"
STATE = Path(os.environ.get("FLOCK_BENCH_STATE", "/tmp/flock-s3-bench.json"))
PORT = 18090
TICK = os.sysconf("SC_CLK_TCK")

# name, bench arguments
SCENARIOS = [
    ("get 256 MiB x32", ["--mode", "get", "--prefix", "big/", "--objects", "16",
                         "--size", str(256 << 20), "--concurrency", "32"]),
    ("range 1 MiB x64", ["--mode", "range", "--prefix", "big/", "--objects", "16",
                         "--size", str(256 << 20), "--range", str(1 << 20), "--concurrency", "64"]),
    ("put 64 MiB x16", ["--mode", "put", "--prefix", "put/", "--objects", "32",
                        "--size", str(64 << 20), "--concurrency", "16"]),
    ("put 64 MiB aws-chunked x16", ["--mode", "put", "--chunked", "--prefix", "putc/",
                                    "--objects", "32", "--size", str(64 << 20),
                                    "--concurrency", "16"]),
    ("get 64 KiB x128", ["--mode", "get", "--prefix", "small/", "--objects", "2000",
                         "--size", "65536", "--concurrency", "128"]),
    ("head x128", ["--mode", "head", "--prefix", "small/", "--objects", "2000",
                   "--concurrency", "128"]),
]  # fmt: skip


def tree(pid: int) -> list[int]:
    """``pid`` and its descendants."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            children.setdefault(int(fields[1]), []).append(int(entry.name))
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(children.get(p, []))
    return out


def cpu_seconds(pids: list[int]) -> float:
    total = 0
    for pid in pids:
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        total += int(fields[11]) + int(fields[12])  # utime, stime
    return total / TICK


def rss_mib(pids: list[int]) -> float:
    total = 0
    for pid in pids:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            continue
    return total / 1024


def start(target: str, state: dict, cpus: str, threads: int, log: Path) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLOCK_S3_W")}
    env.update(
        FLOCK_DATABASE_URL=state["database_url"],
        FLOCK_S3_PORT=str(PORT),
        FLOCK_S3_HOST="127.0.0.1",
        FLOCK_S3_WORKERS=str(threads),
    )
    if target == "python":
        command = ["uvicorn", "app.api.src.s3_proxy.app:app", "--host", "127.0.0.1",
                   "--port", str(PORT), "--workers", str(threads)]  # fmt: skip
    else:
        command = [str(TARGET / "flock-s3-proxy")]
    process = subprocess.Popen(
        ["taskset", "-c", cpus, *command],
        env=env,
        cwd=ROOT,
        stdout=log.open("w"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.monotonic() + 60
    while True:
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/healthz", timeout=1).status_code == 200:
                # Every worker up: uvicorn answers once the first one is.
                time.sleep(3)
                return process
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline or process.poll() is not None:
            raise RuntimeError(f"{target} didn't start; see {log}")
        time.sleep(0.1)


def stop(process: subprocess.Popen) -> None:
    os.killpg(process.pid, signal.SIGINT)
    try:
        process.wait(30)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def bench(
    endpoint: str,
    creds: dict,
    bucket: str,
    args: list[str],
    cpus: str,
    duration: float,
    at_deadline: Callable[[], None],
) -> dict:
    """Run the load generator, calling ``at_deadline`` when its window ends."""
    env = {**os.environ, "AWS_ACCESS_KEY_ID": creds["id"], "AWS_SECRET_ACCESS_KEY": creds["secret"]}
    command = ["taskset", "-c", cpus, str(TARGET / "flock-s3-bench"), "--endpoint", endpoint,
               "--bucket", bucket, "--duration", str(duration), *args]  # fmt: skip
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, text=True)
    time.sleep(duration)
    at_deadline()
    out, _ = process.communicate()
    if process.returncode:
        raise RuntimeError(f"the load generator failed: {process.returncode}")
    return json.loads(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--targets", default="direct,python,rust")
    parser.add_argument("--proxy-cpus", default="0-3")
    parser.add_argument("--client-cpus", default="4-15")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--scenarios", default="", help="substring filter on scenario names")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    state = json.loads(STATE.read_text())
    results = json.loads(options.out.read_text()) if options.out.exists() else []
    scenarios = [s for s in SCENARIOS if options.scenarios in s[0]]
    for target in options.targets.split(","):
        if target == "direct":
            endpoint = os.environ["FLOCK_S3_UPSTREAM_ENDPOINT"]
            creds = {"id": os.environ["FLOCK_S3_UPSTREAM_ACCESS_KEY_ID"],
                     "secret": os.environ["FLOCK_S3_UPSTREAM_SECRET_ACCESS_KEY"]}  # fmt: skip
            bucket, process = state["upstream_bucket"], None
        else:
            endpoint = f"http://127.0.0.1:{PORT}"
            creds = {"id": state["access_key_id"], "secret": state["secret_access_key"]}
            bucket = state["bucket"]
            log = options.out.with_name(f"{options.out.stem}-{target}.log")
            process = start(target, state, options.proxy_cpus, options.threads, log)
        try:
            for name, args in scenarios:
                pids = tree(process.pid) if process else []
                before = cpu_seconds(pids)
                peak = [rss_mib(pids)]
                done = threading.Event()

                def sample(
                    pids: list[int] = pids, peak: list[float] = peak, done: threading.Event = done
                ) -> None:
                    while not done.wait(0.5):
                        peak[0] = max(peak[0], rss_mib(pids))

                sampler = threading.Thread(target=sample, daemon=True)
                sampler.start()
                window: list[float] = []

                def deadline(
                    window: list[float] = window,
                    before: float = before,
                    process: subprocess.Popen | None = process,
                ) -> None:
                    if process:
                        window.append(cpu_seconds(tree(process.pid)) - before)

                report = bench(
                    endpoint, creds, bucket, args, options.client_cpus, options.duration, deadline
                )
                done.set()
                sampler.join()
                cpu = window[0] if window else None
                gib = report["mib_per_s"] * options.duration / 1024
                row = {
                    "target": target,
                    "threads": options.threads if process else None,
                    "scenario": name,
                    **report,
                    "proxy_cpu_s": cpu,
                    "proxy_cores": cpu / options.duration if cpu is not None else None,
                    "cpu_s_per_gib": cpu / gib if cpu is not None and gib else None,
                    "cpu_ms_per_req": cpu * 1000 / (report["req_per_s"] * options.duration)
                    if cpu is not None and report["req_per_s"]
                    else None,
                    "peak_rss_mib": peak[0] if process else None,
                }
                results.append(row)
                options.out.write_text(json.dumps(results, indent=1))
                usage = (
                    f"cores {row['proxy_cores']:.2f} rss {row['peak_rss_mib']:.0f} MiB"
                    if process
                    else ""
                )
                print(
                    f"{target:>7} {name:<28} {report['mib_per_s']:8.1f} MiB/s "
                    f"{report['req_per_s']:8.1f} req/s p50 {report['p50_ms']:8.1f} ms "
                    f"p99 {report['p99_ms']:8.1f} ms errors {report['errors']} "
                    f"stalls {report['stalls_over_10s']} {usage}",
                    flush=True,
                )
        finally:
            if process:
                stop(process)


if __name__ == "__main__":
    main()
