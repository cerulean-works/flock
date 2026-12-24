"""Logs and traces (052)."""

import ast
import asyncio
import io
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest
from fastapi import Depends, FastAPI
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

from app.api.src import telemetry
from app.api.src.core.errors import BadGateway

API = Path(telemetry.__file__).parents[1]


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    """The spans that end during the test."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr(telemetry, "TRACER", provider.get_tracer("test"))
    yield exporter
    provider.shutdown()


@pytest.fixture
def lines() -> Iterator[Any]:
    """The lines logged so far, as the JSON written for them."""
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(telemetry.Formatter(json=True))
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield lambda: [json.loads(line) for line in out.getvalue().splitlines()]
    root.removeHandler(handler)
    root.setLevel(level)


def app() -> FastAPI:
    app = FastAPI(dependencies=[Depends(telemetry.bind_path)], telemetry=telemetry.FASTAPI)

    @app.get("/invites/{token}")
    async def invite(token: str) -> dict[str, bool]:
        return {"ok": True}

    @app.get("/p/{entity}/{project}")
    async def project(entity: str, project: str) -> dict[str, bool]:
        telemetry.bind(user=7)
        telemetry.logger("test").info("project read", rows=3)
        return {"ok": True}

    @app.get("/broken")
    async def broken() -> None:
        raise ValueError("a secret")

    @app.get("/late")
    async def late() -> dict[str, bool]:
        await asyncio.sleep(0.05)
        return {"ok": True}

    @app.get("/open")
    async def stay_open() -> StreamingResponse:
        async def events() -> AsyncIterator[bytes]:
            yield b"first"
            await asyncio.sleep(0.05)
            yield b"last"

        return StreamingResponse(events())

    @app.get("/gone")
    async def gone() -> None:
        raise ClientDisconnect

    app.add_middleware(telemetry.RequestLog)
    return app


async def get(path: str, **headers: str) -> httpx.Response:
    transport = httpx.ASGITransport(app())
    async with httpx.AsyncClient(transport=transport, base_url="http://flock.test") as client:
        return await client.get(path, headers=headers)


def named(spans: InMemorySpanExporter, name: str) -> ReadableSpan:
    return next(span for span in spans.get_finished_spans() if span.name == name)


def test_a_requests_lines_carry_its_fields_and_trace(
    spans: InMemorySpanExporter, lines: Any
) -> None:
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    response = asyncio.run(get("/p/lab/llm", traceparent=f"00-{trace_id}-b7ad6b7169203331-01"))
    assert response.headers["x-trace-id"] == trace_id
    read, request = (line for line in lines() if line["logger"] in ("test", "flock.request"))
    assert read["message"] == "project read" and read["rows"] == 3 and read["level"] == "info"
    assert request["message"] == "request" and request["level"] == "debug"
    assert request["route"] == "/p/{entity}/{project}" and request["status"] == 200
    for line in (read, request):
        assert (line["org"], line["project"], line["user"]) == ("lab", "llm", 7)
        assert line["trace_id"] == trace_id
    attributes = named(spans, "GET /p/{entity}/{project}").attributes or {}
    assert attributes["flock.org"] == "lab" and attributes["flock.user"] == 7


def test_no_token_reaches_a_span_or_a_line(spans: InMemorySpanExporter, lines: Any) -> None:
    asyncio.run(get("/invites/hunter2?signature=hunter3"))
    named(spans, "GET /invites/{token}")
    recorded = [span.to_json() for span in spans.get_finished_spans()]
    ours = [line for line in lines() if line["logger"] == "flock.request"]
    assert ours and "hunter" not in str(recorded) and "hunter" not in str(ours)


def test_an_unhandled_error_is_one_line_and_a_500(spans: InMemorySpanExporter, lines: Any) -> None:
    response = asyncio.run(get("/broken"))
    assert response.status_code == 500 and response.json() == {"error": "internal server error"}
    (line,) = (line for line in lines() if line["level"] == "error")
    assert line["trace_id"] == response.headers["x-trace-id"]
    assert line["error_type"] == "ValueError" and "a secret" in line["traceback"]
    span = named(spans, "GET /broken")
    assert span.status.status_code is trace.StatusCode.ERROR and "a secret" not in span.to_json()


def test_a_request_is_slow_by_when_its_answer_starts(
    spans: InMemorySpanExporter, lines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(telemetry.RequestLog, "SLOW", 40)
    asyncio.run(get("/late"))
    asyncio.run(get("/open"))
    late, stayed = (line for line in lines() if line["logger"] == "flock.request")
    assert late["level"] == "info"
    assert stayed["level"] == "debug" and stayed["duration_ms"] >= 40


def test_a_client_that_leaves_is_no_error(spans: InMemorySpanExporter, lines: Any) -> None:
    with pytest.raises(AssertionError):  # there's no one to answer, and httpx wants an answer
        asyncio.run(get("/gone"))
    (line,) = (line for line in lines() if line["logger"] == "flock.request")
    assert line["status"] == 499 and line["level"] == "info"


def test_a_job_is_a_trace_of_its_own(spans: InMemorySpanExporter, lines: Any) -> None:
    log = telemetry.logger("test")
    with telemetry.span("request"):
        with telemetry.job("import runs", org="lab"), ThreadPoolExecutor() as pool:
            log.info("inside")
            pool.submit(log.info, "elsewhere").result()  # without the context: no fields
        log.info("after")
    inside, _, after = lines()
    assert (inside["job"], inside["org"]) == ("import runs", "lab") and "job" not in after
    job, request = named(spans, "import runs"), named(spans, "request")
    assert job.parent is None and job.context and request.context
    assert job.context.trace_id != request.context.trace_id
    assert job.links[0].context.span_id == request.context.span_id


def test_statements_are_recorded_without_their_values(
    postgres: Any, spans: InMemorySpanExporter
) -> None:
    url = postgres.create(migrated=False)

    async def statements() -> None:
        pool = await asyncpg.create_pool(
            url,
            min_size=1,
            max_size=1,
            connection_class=telemetry.TracedConnection,
        )
        async with pool:
            await pool.fetchval("SELECT 1")  # outside a request: not recorded
            with telemetry.span("request"):
                assert await pool.fetchval("SELECT $1::text", "hunter2") == "hunter2"
                with pytest.raises(asyncpg.PostgresError):
                    await pool.execute("SELECT 1/0")

    asyncio.run(statements())
    good, bad, _ = spans.get_finished_spans()
    assert (good.attributes or {})["db.query.text"] == "SELECT $1::text"
    assert "hunter2" not in good.to_json()
    assert bad.status.status_code is trace.StatusCode.ERROR
    assert (bad.attributes or {})["error.type"] == "DivisionByZeroError"


def test_requests_to_others_are_recorded_without_their_url(spans: InMemorySpanExporter) -> None:
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers)
        return httpx.Response(200)

    async def requests() -> None:
        for propagates in (True, False):
            async with telemetry.TracedClient(
                "s3", propagate=propagates, transport=httpx.MockTransport(answer)
            ) as client:
                await client.get("http://s3.test/bucket/key?X-Amz-Signature=hunter2")

    with telemetry.span("request"):
        asyncio.run(requests())
    assert "traceparent" in sent[0] and "traceparent" not in sent[1]
    span = named(spans, "s3 GET")
    assert (span.attributes or {})["http.response.status_code"] == 200
    assert "hunter2" not in span.to_json() and "bucket" not in span.to_json()


def test_a_unique_violation_does_not_quote_the_row(postgres: Any, lines: Any) -> None:
    log = telemetry.logger("test")

    url, row = postgres.create(migrated=False), "INSERT INTO t VALUES ('a@' || 'b.c')"

    async def twice() -> None:
        conn = await asyncpg.connect(url)
        try:
            await conn.execute(f"CREATE TABLE t (email text UNIQUE); {row}")
            try:
                await conn.execute(row)
            except asyncpg.UniqueViolationError as e:
                log.exception("not added", error=e)
                raise ValueError("no") from e
        finally:
            await conn.close()

    try:
        asyncio.run(twice())
    except ValueError:
        log.exception("not added")
    ours = [line for line in lines() if line["logger"] == "test"]
    assert len(ours) == 2 and all("UniqueViolationError" in str(line) for line in ours)
    assert "a@b.c" not in str(ours)


def test_an_error_does_not_quote_a_signature(lines: Any) -> None:
    log = telemetry.logger("test")
    request = httpx.Request("GET", "https://s3.test/bucket/key?X-Amz-Signature=hunter2")
    try:
        httpx.Response(403, request=request).raise_for_status()
    except httpx.HTTPStatusError as e:
        log.exception("not read", error=e)
    (line,) = (line for line in lines() if line["logger"] == "test")
    assert "https://s3.test/bucket/key" in line["error"] and "hunter2" not in str(line)


def test_text_from_elsewhere_loses_its_secrets(lines: Any) -> None:
    log = telemetry.logger("test")
    log.info("a", error="no answer from https://me:hunter1@s3.test/key?sig=hunter2, twice")
    secret = "hunter3"
    said = BadGateway(f"the model refused:\nit said\n\n{secret}")
    said.loggable = "the model refused"
    try:
        raise ExceptionGroup("several", [said])
    except ExceptionGroup:
        log.exception("b", error=said)
    first, second = (line for line in lines() if line["logger"] == "test")
    assert first["error"] == "no answer from https://s3.test/key?... twice"
    assert second["error"] == "BadGateway: the model refused"
    assert "the model refused" in second["traceback"] and secret not in second["traceback"]


def test_long_text_is_written_quickly(lines: Any) -> None:
    started = time.perf_counter()
    telemetry.logger("test").info("a", error="https://a.test/x " + "a" * 200_000)
    assert time.perf_counter() - started < 1  # each letter once began a search


def test_text_lines_are_for_people(capsys: pytest.CaptureFixture[str]) -> None:
    record = logging.LogRecord("flock", logging.INFO, "", 0, "run deleted", None, None)
    record.fields = {"run": "abc", "org": None}
    text = telemetry.Formatter(json=False).format(record)
    assert text.endswith("INFO flock: run deleted run=abc")


def test_a_field_cannot_replace_a_lines_own_key() -> None:
    record = logging.LogRecord("flock", logging.INFO, "", 0, "run deleted", None, None)
    record.fields = {"level": "x", "time": "x", "path": Path("a")}
    line = json.loads(telemetry.Formatter(json=True).format(record))
    assert line["level"] == "info" and line["time"] != "x" and line["path"] == "a"


def calls(tree: ast.AST) -> Iterator[ast.Call]:
    levels = ("debug", "info", "warning", "error", "exception")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in levels
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "log"
        ):
            yield node


@pytest.mark.parametrize("path", sorted(API.rglob("*.py")), ids=lambda p: str(p.relative_to(API)))
def test_every_module_follows_the_standard(path: Path) -> None:
    """One logger, a fixed message, and fields by name (052)."""
    source = path.read_text()
    if path.name != "telemetry.py":
        assert "logging.getLogger" not in source and "logging.basicConfig" not in source
    for call in calls(ast.parse(source)):
        at = f"{path}:{call.lineno}"
        assert len(call.args) == 1, f"{at}: pass values as fields"
        message = call.args[0]
        assert isinstance(message, ast.Constant) and isinstance(message.value, str), (
            f"{at}: the message is a fixed text"
        )
        assert "%" not in message.value, f"{at}: pass values as fields"
        assert message.value[-1] not in ".:", f"{at}: no punctuation at the end"
