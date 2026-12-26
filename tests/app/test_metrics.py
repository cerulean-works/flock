"""Metrics (053)."""

import asyncio
import gzip
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry import metrics as otel
from opentelemetry.metrics import Observation
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from starlette.responses import StreamingResponse

from app.api.src import metrics, telemetry
from app.api.src.core.live import Subscriber
from app.api.src.core.stalls import watch_stalls
from app.api.src.core.store import _log_state
from app.api.src.db.database import Database, PoolTimeout


class Reading:
    """Metrics as they'd be sent now. They add up over the process, so tests compare two."""

    reader: InMemoryMetricReader | None = None

    def __init__(self) -> None:
        reader = self.reader
        if reader is None:  # a process can set its provider once
            reader = type(self).reader = InMemoryMetricReader()
            otel.set_meter_provider(MeterProvider([reader]))
        data = reader.get_metrics_data()
        self.points: dict[str, list[Any]] = {}
        for resource in data.resource_metrics if data else ():
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    self.points.setdefault(metric.name, []).extend(metric.data.data_points)

    def get(self, name: str, **labels: Any) -> float:
        """The sum of the values (for a histogram, how many) whose labels include ``labels``, in
        which ``__`` is a dot."""
        found = self._find(name, labels)
        return sum(p.count if hasattr(p, "count") else p.value for p in found)

    def has(self, name: str, **labels: Any) -> bool:
        return bool(self._find(name, labels))

    def _find(self, name: str, labels: dict[str, Any]) -> list[Any]:
        wanted = {key.replace("__", "."): value for key, value in labels.items()}
        return [p for p in self.points.get(name, ()) if wanted.items() <= p.attributes.items()]


@pytest.fixture(autouse=True)
def provider() -> None:
    Reading()


def test_requests_are_measured_by_route() -> None:
    app = FastAPI(telemetry=telemetry.FASTAPI)

    @app.get("/invites/{token}")
    async def invite(token: str) -> dict[str, bool]:
        return {"ok": True}

    @app.get("/{project}/stream")
    async def stream(project: str) -> StreamingResponse:
        return StreamingResponse(iter([b"event"]))

    async def requests() -> None:
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://flock.test") as client:
            await client.get("/invites/hunter2?signature=hunter2")
            await client.get("/llm/stream")

    asyncio.run(requests())
    now, name = Reading(), "http.server.request.duration"
    assert now.get(name, http__route="/invites/{token}", http__response__status_code=200) == 1
    assert now.get(name, http__route="/{project}/stream") == 0  # open for hours
    assert "hunter2" not in str(now.points)


def test_a_job_that_fails_says_so() -> None:
    before, name = Reading(), "flock.job.duration"
    with telemetry.job("test fine"), telemetry.span("step") as step:
        telemetry.failed(step, OSError())  # one try of several
    with telemetry.job("test handled") as span:
        telemetry.failed(span, KeyError())
    with pytest.raises(ValueError), telemetry.job("test raised"):
        raise ValueError
    now = Reading()
    assert (
        before.get(name, job__name="test fine") == 0 and now.get(name, job__name="test fine") == 1
    )
    assert now.get(name, job__name="test fine", error__type="OSError") == 0
    assert now.get(name, job__name="test handled", error__type="KeyError") == 1
    assert now.get(name, job__name="test raised", error__type="ValueError") == 1


def test_a_loop_without_a_good_round_is_overdue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics.Loop, "running", {})
    loop = metrics.Loop("test", every=60)
    assert Reading().has("flock.loop.overdue", loop="test")
    assert Reading().get("flock.loop.overdue", loop="test") == 0
    loop.last -= 100
    assert 40 <= Reading().get("flock.loop.overdue", loop="test") < 50
    loop.done()
    assert Reading().get("flock.loop.overdue", loop="test") == 0


def test_a_blocked_event_loop_is_measured() -> None:
    def slow(reading: Reading) -> int:
        """Delays over 0.25 s."""
        (point,) = reading.points.get("flock.event_loop.delay") or [None]
        first = metrics.WAITS.index(0.25) + 1
        return sum(point.bucket_counts[first:]) if point else 0

    async def main() -> None:
        stop = watch_stalls(threshold=1)
        await asyncio.sleep(0.05)
        time.sleep(0.6)  # noqa: ASYNC251 - it blocks the loop
        await asyncio.sleep(0.05)
        stop()

    before = slow(Reading())
    asyncio.run(main())
    assert slow(Reading()) == before + 1


def test_requests_to_others_are_measured() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            raise httpx.ConnectError("down")
        return httpx.Response(503)

    async def requests() -> None:
        transport = httpx.MockTransport(answer)
        async with telemetry.TracedClient("test", transport=transport) as client:
            await client.get("http://s3.test/bucket/hunter2")
            with pytest.raises(httpx.ConnectError):
                await client.put("http://s3.test/bucket/hunter2")

    asyncio.run(requests())
    now, name = Reading(), "http.client.request.duration"
    assert now.get(name, peer__service="test", http__response__status_code=503) == 1
    assert now.get(name, peer__service="test", error__type="ConnectError") == 1
    assert "hunter2" not in str(now.points)


def test_waits_for_a_connection_are_measured(postgres: Any) -> None:
    before, url = Reading(), postgres.create()

    async def main() -> None:
        database = Database(url, max_size=1, min_size=1, acquire_timeout=0.05)
        await database.open(migrate=False)
        async with database.pool.acquire():
            with pytest.raises(PoolTimeout):
                await database.pool.fetchval("SELECT 1")
        await database.close()

    asyncio.run(main())
    now = Reading()
    timeouts, waits = "db.client.connection.timeouts", "db.client.connection.wait_time"
    assert now.get(timeouts) == before.get(timeouts) + 1
    assert now.get(waits) >= before.get(waits) + 2


@pytest.fixture
def lost_dashboard() -> Iterator[Subscriber]:
    subscriber = Subscriber(["r"])
    for _ in range(Subscriber.QUEUE_SIZE):
        subscriber.push(b"event")
    yield subscriber


def test_a_dashboard_that_falls_behind_is_counted(lost_dashboard: Subscriber) -> None:
    before = Reading().get("flock.dashboards.dropped")
    lost_dashboard.push(b"one too many")
    lost_dashboard.push(b"after it closed")
    assert Reading().get("flock.dashboards.dropped") == before + 1


def test_run_logging_is_counted_once(make_flock: Any) -> None:
    server = make_flock()
    client = server.client()
    before = Reading()
    client.create_run("p", "r")
    rows = [{"_step": step, "loss": 1.0} for step in range(3)]
    client.stream("p", "r", history=rows, events=[{"_runtime": 1, "system.cpu": 2}])
    client.stream("p", "r", history=rows)  # sent again
    server.call(server.store.measure())
    during = Reading()

    def grew(now: Reading, name: str, **labels: Any) -> float:
        return now.get(name, **labels) - before.get(name, **labels)

    assert grew(during, "flock.ingest.lines", stream="history") == 3
    assert grew(during, "flock.ingest.lines", stream="system") == 1
    assert grew(during, "flock.ingest.bytes") > 100
    assert grew(during, "flock.ingest.wait") == 2
    assert during.get("flock.runs.active") == 1
    assert during.has("flock.dashboards.open") and during.get("flock.dashboards.open") == 0
    assert during.get("flock.backlog.size", queue="S3 changes") == 0
    assert during.has("flock.backlog.age", queue="S3 changes")
    assert during.get("db.client.connection.max") == server.store.settings.pool_size
    assert during.get("db.client.connection.count") >= 1
    assert during.get("flock.loop.overdue", loop="background work") < 60
    for loop in ("background work", "crash detection", "sweep datasets", "purge buckets"):
        assert during.has("flock.loop.overdue", loop=loop)

    client.stream("p", "r", complete=0)
    server.call(server.store.measure())
    after = Reading()
    assert grew(after, "flock.runs.ended", state="finished") == 1
    assert after.get("flock.runs.active") == 0


@pytest.mark.parametrize(
    ("variables", "sent"),
    [
        ({}, False),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c"}, True),
        ({"OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://c/v1/metrics"}, True),
        ({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://c/v1/traces"}, False),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c", "OTEL_METRICS_EXPORTER": "none"}, False),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://c", "OTEL_SDK_DISABLED": "true"}, False),
    ],
)
def test_metrics_are_sent_when_a_collector_is_set(
    variables: dict[str, str], sent: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("ENDPOINT", "METRICS_ENDPOINT", "TRACES_ENDPOINT"):
        monkeypatch.delenv(f"OTEL_EXPORTER_OTLP_{name}", raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert telemetry._exports("METRICS") is sent


class Collector(ThreadingHTTPServer):
    """Keeps the metrics it's sent, or never answers."""

    def __init__(self, hangs: bool = False) -> None:
        self.sent: list[ExportMetricsServiceRequest] = []
        self.closing = threading.Event()
        collector = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["content-length"]))
                if hangs:
                    collector.closing.wait(30)
                    return
                if self.headers.get("content-encoding") == "gzip":
                    body = gzip.decompress(body)
                if self.path == "/v1/metrics":
                    collector.sent.append(ExportMetricsServiceRequest.FromString(body))
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Handler)

    def __enter__(self) -> Self:
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def server_close(self) -> None:
        self.closing.set()
        self.shutdown()
        super().server_close()


def export(collector: Collector, **variables: str) -> float:
    """Measure something in a process that sends it there; returns how long the last send took."""
    code = """
import time
from app.api.src import metrics, telemetry
telemetry.configure_export()
assert metrics.exporting
metrics.INGESTED_BYTES.add(5)
started = time.monotonic()
telemetry.flush_export(timeout=1)
print(time.monotonic() - started)
"""
    env = {
        "PYTHONPATH": ":".join(sys.path),
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{collector.server_port}",
        **variables,
    }
    command = [sys.executable, "-c", code]
    ran = subprocess.run(command, check=False, env=env, capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    return float(ran.stdout)


@pytest.mark.parametrize(
    ("given", "instance"),
    [("", socket.gethostname()), ("service.instance.id=pod-1", "pod-1")],
)
def test_the_last_metrics_are_sent_with_their_replica(given: str, instance: str) -> None:
    with Collector() as collector:
        export(collector, OTEL_RESOURCE_ATTRIBUTES=given)
        (request,) = collector.sent
    (sent,) = request.resource_metrics
    names = {a.key: a.value.string_value for a in sent.resource.attributes}
    assert (names["service.name"], names["service.instance.id"]) == ("flock-api", instance)
    found = {m.name: m for scope in sent.scope_metrics for m in scope.metrics}
    assert found["flock.ingest.bytes"].sum.data_points[0].as_int == 5


def test_a_hanging_collector_does_not_hold_up_the_exit() -> None:
    with Collector(hangs=True) as collector:
        started = time.monotonic()
        assert 0.9 < export(collector) < 3
        assert time.monotonic() - started < 15  # nor does anything after it


def test_what_the_database_said_is_not_repeated_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    name = "flock.runs.active"
    metrics.Database.read({name: [Observation(3)]})
    assert Reading().get(name) == 3 and Reading().get(name) == 3
    monkeypatch.setattr(metrics.Database, "at", time.monotonic() - 61)
    assert not Reading().has(name)


def test_a_run_that_ended_is_counted_once_and_by_known_states() -> None:
    before, name = Reading(), "flock.runs.ended"
    _log_state("running", "hunter2")
    _log_state("crashed", "finished")
    now = Reading()
    assert now.get(name, state="other") == before.get(name, state="other") + 1
    assert now.get(name) == before.get(name) + 1 and "hunter2" not in str(now.points)
