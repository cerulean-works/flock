import asyncio
import contextlib
import json
import signal
import threading
from collections.abc import AsyncGenerator, Callable
from types import FrameType

import asyncpg
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from starlette.middleware.base import RequestResponseEndpoint

from app.api.src import telemetry
from app.api.src.api import (
    auth,
    avatars,
    comments,
    dashboard,
    datasets,
    evals,
    groups,
    hf_imports,
    home,
    models,
    oauth,
    orgs,
    projects,
    runs,
    s3,
    wandb_protocol,
)
from app.api.src.api.deps import APIError, JSONResponse
from app.api.src.core.errors import (
    BadGateway,
    Conflict,
    Forbidden,
    Invalid,
    NotFound,
    TooManyAttempts,
)
from app.api.src.core.query import FilterError
from app.api.src.core.stalls import watch_stalls
from app.api.src.core.store import Store
from app.api.src.db.database import PoolTimeout
from app.api.src.settings import Settings

log = telemetry.logger(__name__)


def create_app(store: Store) -> FastAPI:
    """Build the ASGI app serving the wandb protocol and the read API; it opens ``store``."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        await store.open()
        # Name whatever blocks the event loop in the logs, before the health check fails.
        stop_watching = watch_stalls()
        if await store.accounts.signup_open():
            # A fresh server: say where the first account comes from, since every request
            # (including the dashboard's) is refused until it exists.
            setup = store.settings.web_url
            log.warning(
                "no accounts yet: open the setup page to create the first one, "
                "which becomes the super admin",
                setup_url=f"{setup.rstrip('/')}/setup" if setup else None,
            )

        async def watch_crashed_runs(interval: float) -> None:
            failing = False
            while True:
                await asyncio.sleep(interval)
                try:
                    await store.mark_crashed_runs()
                except Exception:
                    if not failing:
                        log.exception("crash detection failed")
                    failing = True
                else:
                    if failing:
                        log.info("crash detection works again")
                    failing = False

        # Check often enough to notice a crash within ~1.25 timeouts, at least every 30s.
        interval = min(30.0, max(store.settings.crash_timeout / 4, 0.05))
        watcher = asyncio.create_task(watch_crashed_runs(interval))

        # The server waits for open responses to finish before shutting the app down, and
        # dashboard streams never finish on their own: end them as soon as a shutdown signal
        # arrives (clients reconnect and replay). Handlers can only be set on the main thread.
        loop = asyncio.get_running_loop()
        chained = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous = signal.getsignal(sig)
                if callable(previous):

                    def on_signal(
                        signum: int,
                        frame: FrameType | None,
                        previous: Callable[[int, FrameType | None], object] = previous,
                    ) -> None:
                        loop.call_soon_threadsafe(store.drain)
                        previous(signum, frame)

                    chained[sig] = previous
                    signal.signal(sig, on_signal)
        try:
            yield
        finally:
            stop_watching()
            for sig, previous in chained.items():
                signal.signal(sig, previous)
            store.live.close()
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            await store.close()
            telemetry.flush_traces()

    app = FastAPI(
        title="Flock",
        description="wandb-compatible experiment tracking with low-latency read APIs",
        lifespan=lifespan,
        default_response_class=JSONResponse,
        dependencies=[Depends(telemetry.bind_path)],
        telemetry=telemetry.FASTAPI,
    )
    app.state.store = store

    @app.middleware("http")
    async def content_cache(request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        # A public response must not survive a later visibility or membership change in a cache.
        if not request.url.path.startswith("/api/v1/avatars/"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(APIError)
    async def api_error(request: Request, exc: APIError) -> Response:
        # ``errors`` keeps GraphQL clients (the wandb SDK) able to surface the message.
        body = {"error": exc.message, "errors": [{"message": exc.message}], **exc.extra}
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exc: Conflict) -> Response:
        return JSONResponse({"error": exc.message, "ids": exc.ids}, status_code=409)

    @app.exception_handler(Forbidden)
    async def forbidden(request: Request, exc: Forbidden) -> Response:
        return JSONResponse({"error": exc.message, "ids": exc.ids}, status_code=403)

    @app.exception_handler(NotFound)
    async def not_found(request: Request, exc: NotFound) -> Response:
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(TooManyAttempts)
    async def too_many_attempts(request: Request, exc: TooManyAttempts) -> Response:
        return JSONResponse({"error": str(exc)}, status_code=429)

    @app.exception_handler(Invalid)
    async def invalid(request: Request, exc: Invalid) -> Response:
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.exception_handler(BadGateway)
    async def bad_gateway(request: Request, exc: BadGateway) -> Response:
        telemetry.explain(exc)
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.exception_handler(RequestValidationError)
    async def unprocessable(request: Request, exc: RequestValidationError) -> Response:
        # FastAPI's own answer repeats the input, and fails on what JSON can't hold: a NaN, half
        # of a surrogate pair.
        detail = [{k: v for k, v in e.items() if k in ("type", "loc", "msg")} for e in exc.errors()]
        return Response(json.dumps({"detail": detail}), 422, media_type="application/json")

    @app.exception_handler(FilterError)
    async def filter_error(request: Request, exc: FilterError) -> Response:
        return JSONResponse({"error": str(exc)}, status_code=400)

    # A database that can't keep up: no connection came free, or a statement ran past
    # FLOCK_STATEMENT_TIMEOUT. Clients may try again; waiting longer wouldn't help them.
    @app.exception_handler(PoolTimeout)
    async def pool_timeout(request: Request, exc: PoolTimeout) -> Response:
        log.warning("no database connection came free", error=exc)
        return JSONResponse({"error": "the database is busy"}, status_code=503)

    @app.exception_handler(asyncpg.QueryCanceledError)
    async def query_canceled(request: Request, exc: asyncpg.QueryCanceledError) -> Response:
        log.warning("a statement ran past the timeout", error=exc)
        return JSONResponse({"error": "the database took too long"}, status_code=503)

    if store.settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=store.settings.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["*"],
        )

    app.add_middleware(telemetry.RequestLog)  # last, so outermost

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> Response:
        """Liveness: touches nothing (D83)."""
        return JSONResponse({"ok": True})

    database_answers = True

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> Response:
        """Readiness (D83): the pool answers and the listening connection is up, so this
        replica sees every replica's writes; not while shutting down."""
        nonlocal database_answers
        ready = store.ready
        if ready:
            try:
                await asyncio.wait_for(store.db.fetchval("SELECT 1"), 2.0)
            except (
                OSError,
                TimeoutError,
                PoolTimeout,
                asyncpg.PostgresError,
                asyncpg.InterfaceError,
            ) as e:
                ready = False
                if database_answers:
                    log.warning("not ready: the database doesn't answer", error=e)
                database_answers = False
            else:
                if not database_answers:
                    log.info("ready again: the database answers")
                database_answers = True
        return JSONResponse({"ok": ready}, status_code=200 if ready else 503)

    app.include_router(wandb_protocol.router)
    app.include_router(wandb_protocol.public)
    app.include_router(auth.public)  # before auth.router: auth/device/token is public
    app.include_router(oauth.router)
    app.include_router(auth.router)
    app.include_router(orgs.public)
    app.include_router(orgs.router)
    app.include_router(projects.public)
    app.include_router(projects.router)
    app.include_router(runs.public)
    app.include_router(runs.router)
    app.include_router(evals.router)
    app.include_router(groups.public)
    app.include_router(groups.router)
    app.include_router(comments.public)
    app.include_router(comments.router)
    app.include_router(dashboard.public)
    app.include_router(home.router)
    app.include_router(avatars.public)
    app.include_router(avatars.router)
    app.include_router(s3.router)
    app.include_router(datasets.public)
    app.include_router(datasets.router)
    app.include_router(models.router)
    app.include_router(hf_imports.router)
    return app


# The app `fastapi run app.py` serves, configured from FLOCK_* environment variables.
settings = Settings.load()
telemetry.configure_logging(settings.log_level, settings.log_format)
telemetry.configure_tracing()
app = create_app(Store(settings))
