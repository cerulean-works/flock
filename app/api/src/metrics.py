"""Flock's metrics (053), exported over OTLP like its spans.

Without a collector the instruments below do nothing. Labels take few values: a route, a job's
name, never a run, project or user, since each combination is a series that is stored.
"""

import time
from collections.abc import Iterable

from opentelemetry import metrics
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

# Seconds, from waits that should be nothing to ones that end in a timeout.
WAITS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)
JOBS = (0.01, 0.05, 0.1, 0.5, 1, 5, 10, 30, 60, 300, 900, 3600, 14400)

METER = metrics.get_meter("flock")

# Names of OpenTelemetry's conventions where there is one, else under ``flock.``.
CONNECTION_WAIT = METER.create_histogram(
    "db.client.connection.wait_time",
    unit="s",
    description="Time to get a connection from the pool.",
    explicit_bucket_boundaries_advisory=WAITS,
)
CONNECTION_TIMEOUTS = METER.create_counter(
    "db.client.connection.timeouts",
    unit="{timeout}",
    description="Times no connection came free.",
)
CONNECTIONS = METER.create_gauge(
    "db.client.connection.count", unit="{connection}", description="Connections, by state."
)
CONNECTIONS_MAX = METER.create_gauge(
    "db.client.connection.max", unit="{connection}", description="Connections the pool may open."
)
CLIENT_REQUESTS = METER.create_histogram(
    "http.client.request.duration",
    unit="s",
    description="Time for another service to answer.",
    explicit_bucket_boundaries_advisory=WAITS,
)
WRITE_WAIT = METER.create_histogram(
    "flock.ingest.wait",
    unit="s",
    description="Time run logging waits for a write slot.",
    explicit_bucket_boundaries_advisory=WAITS,
)
INGESTED_LINES = METER.create_counter(
    "flock.ingest.lines", unit="{line}", description="New lines logged by runs, by stream."
)
INGESTED_BYTES = METER.create_counter(
    "flock.ingest.bytes", unit="By", description="Bytes of run logging requests, uncompressed."
)
RUNS_ENDED = METER.create_counter(
    "flock.runs.ended", unit="{run}", description="Runs that ended, by state."
)
LOOP_DELAY = METER.create_histogram(
    "flock.event_loop.delay",
    unit="s",
    description="How late the event loop wakes a sleeping task.",
    explicit_bucket_boundaries_advisory=WAITS,
)
DASHBOARDS = METER.create_gauge(
    "flock.dashboards.open", unit="{stream}", description="Dashboards with an open event stream."
)
DASHBOARDS_DROPPED = METER.create_counter(
    "flock.dashboards.dropped",
    unit="{stream}",
    description="Event streams ended because the dashboard fell behind.",
)
LIVE_QUEUE = METER.create_gauge(
    "flock.live.queue", unit="{event}", description="Live events not yet sent to dashboards."
)
JOB_DURATION = METER.create_histogram(
    "flock.job.duration",
    unit="s",
    description="Duration of background jobs by job.name, with error.type if they failed.",
    explicit_bucket_boundaries_advisory=JOBS,
)


class Database:
    """What was last read from the database. Sent only while it's recent: a gauge would go on
    reporting its last value, such as an empty queue, while the database can't be read."""

    FRESH = 60.0  # seconds
    values: dict[str, list[Observation]] = {}  # noqa: RUF012 - by metric
    at = 0.0

    @classmethod
    def read(cls, values: dict[str, list[Observation]]) -> None:
        cls.values, cls.at = values, time.monotonic()

    @classmethod
    def gauge(cls, name: str, unit: str, description: str) -> None:
        def observe(options: CallbackOptions) -> list[Observation]:
            fresh = time.monotonic() - cls.at < cls.FRESH
            return cls.values.get(name, []) if fresh else []

        METER.create_observable_gauge(name, [observe], unit=unit, description=description)


Database.gauge("flock.runs.active", "{run}", "Runs being logged to.")
Database.gauge("flock.backlog.size", "{item}", "Work waiting, by queue.")
Database.gauge("flock.backlog.age", "s", "Age of the oldest waiting item, by queue.")


class Loop:
    """Work repeated for as long as the server runs. ``done`` says that a round succeeded, so
    one that fails, hangs or has ended shows as overdue."""

    running: dict[str, Loop] = {}  # noqa: RUF012 - by name; the server has one of each

    def __init__(self, name: str, every: float) -> None:
        self.every = every  # seconds between rounds at most
        self.last = time.monotonic()
        self.running[name] = self

    def done(self) -> None:
        self.last = time.monotonic()

    @classmethod
    def overdue(cls, options: CallbackOptions) -> Iterable[Observation]:
        now = time.monotonic()
        for name, loop in list(cls.running.items()):
            yield Observation(max(0.0, now - loop.last - loop.every), {"loop": name})


# Read by the exporter's thread, so it grows even while the event loop is stuck.
METER.create_observable_gauge(
    "flock.loop.overdue",
    [Loop.overdue],
    unit="s",
    description="How long repeated background work is past the time it should have succeeded.",
)


# Whether anything reads the metrics: gauges that need a query are only kept up then.
exporting = False


def configure(resource: Resource) -> None:
    """Export every minute, or as ``OTEL_METRIC_EXPORT_INTERVAL`` says."""
    global exporting
    reader = PeriodicExportingMetricReader(OTLPMetricExporter())
    metrics.set_meter_provider(MeterProvider([reader], resource, shutdown_on_exit=False))
    exporting = True


def shutdown() -> None:
    """Send the last values."""
    provider = metrics.get_meter_provider()
    if isinstance(provider, MeterProvider):
        provider.shutdown()
