"""Flock's logs and traces (052), and what sends its metrics (053).

Every module logs through ``telemetry.logger(__name__)``: a fixed message, and what it is about
as fields, so that a line can be found by either. Spans are exported over OTLP when
``OTEL_EXPORTER_OTLP_ENDPOINT`` is set. Without it nothing is recorded, but requests still get a
trace id, which their log lines and responses carry.
"""

import contextlib
import logging
import os
import re
import socket
import sys
import threading
import time
import traceback
from collections.abc import Generator, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

import asyncpg
import httpx
import orjson
from fastapi import Request
from fastapi.telemetry import TelemetryConfig
from opentelemetry import context, propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import SERVICE_INSTANCE_ID, SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF
from opentelemetry.trace import Span, SpanKind, StatusCode
from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.src import metrics

TRACER = trace.get_tracer("flock")

# Fields of every line logged while handling a request or running a job. The dict is shared by
# all of its tasks and threads, so ``bind`` in a dependency also reaches the request's own line.
_bound: ContextVar[dict[str, Any] | None] = ContextVar("flock_log_fields", default=None)


# ---------------------------------------------------------------------------------- logs


class Logger:
    """The standard library's logger, taking fields as keyword arguments."""

    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(name)

    def debug(self, message: str, /, **fields: Any) -> None:
        self._log(logging.DEBUG, message, fields)

    def info(self, message: str, /, **fields: Any) -> None:
        self._log(logging.INFO, message, fields)

    def warning(self, message: str, /, *, exc_info: bool = False, **fields: Any) -> None:
        self._log(logging.WARNING, message, fields, exc_info)

    def error(self, message: str, /, *, exc_info: bool = False, **fields: Any) -> None:
        self._log(logging.ERROR, message, fields, exc_info)

    def exception(self, message: str, /, **fields: Any) -> None:
        """An error, with the traceback of the exception being handled."""
        self._log(logging.ERROR, message, fields, True)

    def _log(
        self, level: int, message: str, fields: dict[str, Any], exc_info: bool = False
    ) -> None:
        if self._logger.isEnabledFor(level):
            # Added here, not in the formatter: a handler may format on another thread.
            fields = {**(_bound.get() or {}), **fields, **_trace_ids()}
            self._logger.log(level, message, exc_info=exc_info, extra={"fields": fields})


def _trace_ids() -> dict[str, str]:
    span = trace.get_current_span().get_span_context()
    if not span.is_valid:
        return {}
    return {
        "trace_id": trace.format_trace_id(span.trace_id),
        "span_id": trace.format_span_id(span.span_id),
    }


def logger(name: str) -> Logger:
    return Logger(name)


def bind(**fields: Any) -> None:
    """Put ``fields`` on every later line of this request or job, and on its span."""
    bound = _bound.get()
    if bound is not None:
        bound.update(fields)
    trace.get_current_span().set_attributes(_attributes(fields))


def explain(error: BaseException) -> None:
    """Put ``error`` on the request's own line, as why it was refused or failed."""
    bound = _bound.get()
    if bound is not None:
        bound["error"] = error


def since(started: float) -> float:
    """Milliseconds since ``started`` (``time.perf_counter()``), for a ``duration_ms`` field."""
    return round((time.perf_counter() - started) * 1000, 1)


def _attributes(fields: Mapping[str, Any]) -> dict[str, Any]:
    """``fields`` as span attributes, under a prefix of Flock's own."""
    return {
        f"flock.{name}": value if isinstance(value, bool | int | float) else str(value)
        for name, value in fields.items()
        if value is not None
    }


# What a URL may hold that is secret: a user and password, and a signature in its query.
_URL = re.compile(r"((?<!\w)\w{1,20}://)(?:[^\s/?#'\"@]*@)?([^\s?'\"]*)(\?[^\s'\"]*)?")


def _text(value: Any) -> str:
    """``value`` in a line. An exception with its type, since some have no message."""
    if isinstance(value, BaseException):
        said = _safe(str(value), value)
        return f"{type(value).__name__}: {said}" if said else type(value).__name__
    return str(value)


def _hide(text: str, secret: str, shown: str) -> str:
    """``text`` with ``shown`` for ``secret``, whose later lines the traceback of an exception
    group indents."""
    if not secret:
        return text
    lines = r"\n[ |]*".join(map(re.escape, secret.split("\n")))
    return re.sub(lines, lambda _: shown, text)


def _safe(text: str, error: BaseException | None = None) -> str:
    """``text``, which may tell of ``error``, without what it may quote (D330): secrets in URLs,
    PostgreSQL's details, such as ``Key (email)=(...) already exists``, and the text of an error
    that has a ``loggable`` one in its place."""
    waiting, seen = [error], set()
    while waiting:
        e = waiting.pop()
        if e is None or id(e) in seen:
            continue
        seen.add(id(e))
        if loggable := getattr(e, "loggable", None):
            text = _hide(text, str(e), loggable)
        if isinstance(e, asyncpg.PostgresError) and (detail := getattr(e, "detail", None)):
            text = _hide(text, detail, "(not logged)")
        waiting += [e.__cause__, e.__context__]
        if isinstance(e, BaseExceptionGroup):
            waiting += e.exceptions
    return _URL.sub(lambda m: m[1] + m[2] + ("?..." if m[3] else ""), text)


class Formatter(logging.Formatter):
    """A line of JSON, or of text for a terminal."""

    def __init__(self, json: bool) -> None:
        super().__init__()
        self.json = json

    def format(self, record: logging.LogRecord) -> str:
        given = getattr(record, "fields", None)
        if given is None:  # a library's line
            given = _trace_ids()
        fields = {
            name: _safe(value) if isinstance(value, str) else value
            for name, value in given.items()
            if value is not None
        }
        if record.exc_info and record.exc_info[0] is not None:
            fields["error_type"] = record.exc_info[0].__name__
            text = "".join(traceback.format_exception(*record.exc_info)).rstrip()
            fields["traceback"] = _safe(text, record.exc_info[1])
        at = datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds")
        level = record.levelname.lower()
        if self.json:
            # Flock's own keys last, so that no field can replace one.
            line = {
                **fields,
                "time": at,
                "level": level,
                "logger": record.name,
                "message": record.getMessage(),
            }
            return orjson.dumps(
                line, default=_text, option=orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY
            ).decode()
        trailing = fields.pop("traceback", None)
        shown = "".join(f" {name}={_text(value)}" for name, value in fields.items())
        text = f"{at} {level.upper()} {record.name}: {record.getMessage()}{shown}"
        return f"{text}\n{trailing}" if trailing else text


def configure_logging(level: str, form: str = "auto") -> None:
    """Send every logger's lines, uvicorn's included, to standard output in one format:
    ``json``, ``text``, or for ``auto`` text on a terminal and JSON elsewhere."""
    form = form.lower()
    if form not in ("auto", "json", "text"):
        raise ValueError(f"log_format must be auto, json or text, got {form!r}")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(Formatter(form == "json" or (form == "auto" and not sys.stdout.isatty())))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    for name in (
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "fastapi",
        "fastapi_cli",
        "huggingface_hub",
    ):
        library = logging.getLogger(name)
        library.handlers, library.propagate = [], True
    logging.getLogger("uvicorn.access").disabled = True  # RequestLog logs requests
    # A line per request at INFO, with URLs that may be signed.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


# -------------------------------------------------------------------------------- traces


def _exports(signal: str) -> bool:
    """Whether the standard ``OTEL_*`` variables say where to send ``signal``."""
    return (
        any(
            os.environ.get(name)
            for name in ("OTEL_EXPORTER_OTLP_ENDPOINT", f"OTEL_EXPORTER_OTLP_{signal}_ENDPOINT")
        )
        and os.environ.get("OTEL_SDK_DISABLED", "").lower() != "true"
        and os.environ.get(f"OTEL_{signal}_EXPORTER") != "none"
    )


def configure_export(service: str = "flock-api") -> None:
    """Export spans and metrics as the standard ``OTEL_*`` variables say, once per process."""
    for name in [n for n, value in os.environ.items() if n.startswith("OTEL_") and not value]:
        del os.environ[name]  # Compose passes the ones that aren't set as ""
    # OTEL_SERVICE_NAME and OTEL_RESOURCE_ATTRIBUTES win over the names given here.
    resource = Resource({SERVICE_NAME: service}).merge(Resource.create())
    if f"{SERVICE_INSTANCE_ID}=" not in os.environ.get("OTEL_RESOURCE_ATTRIBUTES", ""):
        # Keeps replicas' metrics apart. The container's name, not the SDK's random id.
        resource = resource.merge(Resource({SERVICE_INSTANCE_ID: socket.gethostname()}))
    if resource.attributes[SERVICE_NAME] in ("unknown_service", "unknown_service:python"):
        resource = resource.merge(Resource({SERVICE_NAME: service}))
    if _exports("TRACES"):
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    else:
        provider = TracerProvider(resource=resource, sampler=ALWAYS_OFF)
    trace.set_tracer_provider(provider)
    if _exports("METRICS"):
        metrics.configure(resource)


def flush_export(timeout: float = 5.0) -> None:
    """Send the last spans and metrics before the process ends, waiting ``timeout`` seconds at
    most."""
    provider = trace.get_tracer_provider()
    ends = [metrics.shutdown]
    if isinstance(provider, TracerProvider):
        ends.append(provider.shutdown)
    # Not joined past the timeout: a collector that's down must not hold up a shutdown.
    flushes = [threading.Thread(target=end, name="flush-export", daemon=True) for end in ends]
    for flush in flushes:
        flush.start()
    until = time.monotonic() + timeout
    for flush in flushes:
        flush.join(max(0.0, until - time.monotonic()))


class _Job:
    """The job being done, for how it ended."""

    def __init__(self, span: Span) -> None:
        self.span = span
        self.error: str | None = None


_job: ContextVar[_Job | None] = ContextVar("flock_job", default=None)


def failed(span: Span, error: BaseException) -> None:
    """Mark ``span`` as failed. Only the exception's type: its text may hold user data, and is
    in the log line with the same trace id."""
    span.set_attribute("error.type", type(error).__name__)
    span.set_status(StatusCode.ERROR)
    job = _job.get()
    if job is not None and job.span is span:
        job.error = type(error).__name__


@contextlib.contextmanager
def span(name: str, /, kind: SpanKind = SpanKind.INTERNAL, **attributes: Any) -> Generator[Span]:
    """A step of the current request or job. ``name`` is fixed; what varies is an attribute."""
    with TRACER.start_as_current_span(
        name,
        kind=kind,
        attributes=_attributes(attributes),
        record_exception=False,
        set_status_on_exception=False,
    ) as current:
        try:
            yield current
        except Exception as e:
            failed(current, e)
            raise


@contextlib.contextmanager
def job(name: str, /, **fields: Any) -> Generator[Span]:
    """Background work as a trace of its own, linked to the request that started it, with
    ``fields`` on each of its lines, and its duration as a metric. Open it around work that was
    found, not around polling."""
    cause = trace.get_current_span().get_span_context()
    links = [trace.Link(cause)] if cause.is_valid else None
    attached = context.attach(trace.set_span_in_context(trace.INVALID_SPAN))
    bound = _bound.set({"job": name, **fields})
    started = time.perf_counter()
    try:
        with TRACER.start_as_current_span(
            name,
            attributes=_attributes(fields),
            links=links,
            record_exception=False,
            set_status_on_exception=False,
        ) as current:
            doing = _Job(current)
            token = _job.set(doing)
            try:
                yield current
            except Exception as e:
                failed(current, e)
                raise
            finally:
                _job.reset(token)
                # Not `job`: Prometheus names the service so.
                ended = {"job.name": name} | ({"error.type": doing.error} if doing.error else {})
                metrics.JOB_DURATION.record(time.perf_counter() - started, ended)
    finally:
        _bound.reset(bound)
        context.detach(attached)


# -------------------------------------------------------------------------------- database


class TracedConnection(asyncpg.Connection):
    """Records each statement of a traced request or job. The text has only placeholders; the
    values are never recorded."""

    async def _traced(self, query: str, run: Any) -> Any:
        # The pool resets a connection each time it goes back.
        if not trace.get_current_span().is_recording() or query == self.get_reset_query():
            return await run
        text = " ".join(query.split())
        verb = text.partition(" ")[0].rstrip(";").upper() or "QUERY"
        with TRACER.start_as_current_span(
            f"postgres {verb}",
            kind=SpanKind.CLIENT,
            attributes={"db.system.name": "postgresql", "db.query.text": text[:2000]},
            record_exception=False,
            set_status_on_exception=False,
        ) as current:
            try:
                return await run
            except Exception as e:
                failed(current, e)
                raise

    async def execute(self, query: str, *args: Any, **kwargs: Any) -> str:
        return await self._traced(query, super().execute(query, *args, **kwargs))

    async def executemany(self, command: str, *args: Any, **kwargs: Any) -> None:
        return await self._traced(command, super().executemany(command, *args, **kwargs))

    async def fetch(self, query: str, *args: Any, **kwargs: Any) -> list[asyncpg.Record]:
        return await self._traced(query, super().fetch(query, *args, **kwargs))

    async def fetchrow(self, query: str, *args: Any, **kwargs: Any) -> asyncpg.Record | None:
        return await self._traced(query, super().fetchrow(query, *args, **kwargs))

    async def fetchval(self, query: str, *args: Any, **kwargs: Any) -> Any:
        return await self._traced(query, super().fetchval(query, *args, **kwargs))

    async def copy_records_to_table(self, table_name: str, **kwargs: Any) -> str:
        return await self._traced(
            f"COPY {table_name}", super().copy_records_to_table(table_name, **kwargs)
        )


def waited_for_connection(since: float, least: float = 0.005) -> None:
    """Record a wait for a pool connection that began at ``since`` (``time.time()``)."""
    if time.time() - since >= least and trace.get_current_span().is_recording():
        TRACER.start_span("postgres wait for a connection", start_time=int(since * 1e9)).end()


# ------------------------------------------------------------------------------------ HTTP


class TracedClient(httpx.AsyncClient):
    """Records and measures each request to ``peer``, a fixed name such as ``s3``. Never its URL, which may be
    signed. ``propagate`` sends the trace along, for services of Flock's own."""

    def __init__(self, peer: str, *, propagate: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._peer = peer
        self._propagates = propagate

    async def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        """Until the answer's headers if ``stream``, else its whole body."""
        labels = {"peer.service": self._peer, "http.request.method": request.method}
        started = time.perf_counter()
        try:
            response = await self._send(request, **kwargs)
        except Exception as e:
            labels["error.type"] = type(e).__name__
            metrics.CLIENT_REQUESTS.record(time.perf_counter() - started, labels)
            raise
        status = {"http.response.status_code": response.status_code}
        metrics.CLIENT_REQUESTS.record(time.perf_counter() - started, labels | status)
        return response

    async def _send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        if not trace.get_current_span().is_recording():  # such as a poll that finds nothing
            if self._propagates:
                propagate.inject(request.headers)
            return await super().send(request, **kwargs)
        with TRACER.start_as_current_span(
            f"{self._peer} {request.method}",
            kind=SpanKind.CLIENT,
            attributes={
                "http.request.method": request.method,
                "server.address": request.url.host,
                "peer.service": self._peer,
            },
            record_exception=False,
            set_status_on_exception=False,
        ) as current:
            if self._propagates:
                propagate.inject(request.headers)
            try:
                response = await super().send(request, **kwargs)
            except Exception as e:
                failed(current, e)
                raise
            current.set_attribute("http.response.status_code", response.status_code)
            if response.status_code >= 500:
                current.set_status(StatusCode.ERROR)
            return response


def untraced(scope: Mapping[str, Any]) -> bool:
    """Requests FastAPI neither records a span for nor measures: health checks, and event streams, which stay open
    for hours."""
    return scope["path"] in ("/healthz", "/readyz") or scope["path"].endswith("/stream")


# FastAPI makes the span of each request, and measures it by route. Flock's logs say what failed, and spans for each
# dependency would bury the queries.
FASTAPI: TelemetryConfig = {
    "auto_configure": False,
    "logs": False,
    "operation_spans": False,
    "exclude": untraced,
}


class RequestLog:
    """The outermost middleware: a log line for each request, and its trace id in the
    ``x-trace-id`` header. An error nothing handled is logged and answered 500 here.

    A successful request is a DEBUG line, as what it changed has a line of its own. Refused and
    slow ones are INFO, and 5xx answers WARNING.
    """

    SLOW = 2000  # milliseconds until the answer starts: event streams stay open for hours

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.log = logger("flock.request")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in ("/healthz", "/readyz"):
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        bound = _bound.set({})
        current = trace.get_current_span()
        # FastAPI records both as sent, and some hold a token: an invitation's path, a signed
        # upload's query. The route, organization, project and run are recorded instead.
        current.set_attributes({"url.path": "", "url.query": ""})
        status = 0
        answered = 0.0

        def line(level: int | None = None) -> None:
            took = since(started)
            if level is None:
                level = logging.DEBUG
                if status >= 500:
                    level = logging.WARNING
                elif status >= 400 or answered >= self.SLOW:
                    level = logging.INFO
            fields = {
                "method": scope["method"],
                "route": getattr(scope.get("route"), "path", None) or "(none)",
                "status": status,
                "duration_ms": took,
            }
            self.log._log(level, "request", fields, exc_info=level == logging.ERROR)

        async def respond(message: Message) -> None:
            nonlocal status, answered
            if message["type"] == "http.response.start":
                status, answered = message["status"], since(started)
                span = current.get_span_context()
                if span.is_valid:
                    trace_id = trace.format_trace_id(span.trace_id)
                    MutableHeaders(scope=message)["x-trace-id"] = trace_id
            await send(message)

        try:
            await self.app(scope, receive, respond)
            line()
        except ClientDisconnect:
            status = 499
            line(logging.INFO)
        except Exception as e:
            begun = status != 0
            status = 500
            line(logging.ERROR)
            # Not error.type, which FastAPI sets to the status. An answer cut short has ended it.
            if current.is_recording():
                current.set_attribute("flock.error_type", type(e).__name__)
            if begun:
                raise  # the server cuts the connection, so the client sees it's incomplete
            response = Response(
                orjson.dumps({"error": "internal server error"}),
                status_code=500,
                headers={"cache-control": "private, no-store"},
                media_type="application/json",
            )
            await response(scope, receive, respond)
        finally:
            _bound.reset(bound)


async def bind_path(request: Request) -> None:
    """A dependency of every route: the organization, project and run its path names, as fields."""
    names = {"entity": "org", "org": "org", "project": "project", "run": "run"}
    params = request.path_params
    if found := {names[key]: params[key] for key in names if key in params}:
        bind(**found)
