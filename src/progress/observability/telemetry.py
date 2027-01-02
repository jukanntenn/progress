"""OpenTelemetry providers, exporters and auto-instrumentation.

Traces, metrics and logs share one resource and one exporter switch: with
``OTEL_EXPORTER_OTLP_ENDPOINT`` set, every signal ships over OTLP HTTP;
otherwise each signal is appended to a JSON-Lines file under the
observability directory (``traces.jsonl`` / ``metrics.jsonl`` /
``logs.jsonl``).

Environment identity: the standard OTel env vars win over the code defaults
— ``OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=<env>`` and
``OTEL_SERVICE_NAME`` override the constants here — so container deploys
inject identity without config-schema changes.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
import os
from pathlib import Path
from typing import Any

from opentelemetry import _logs, metrics, trace
from opentelemetry.exporter.otlp.json.file._log_exporter import FileLogExporter
from opentelemetry.exporter.otlp.json.file.metric_exporter import FileMetricExporter
from opentelemetry.exporter.otlp.json.file.trace_exporter import FileSpanExporter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.aiohttp_client import AioHttpClientInstrumentor
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlite3 import SQLite3Instrumentor
from opentelemetry.instrumentation.system_metrics import SystemMetricsInstrumentor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, LogRecordExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricExporter, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import OTELResourceDetector, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.util.types import AttributeValue

from progress import __version__

SERVICE_NAME: str = "progress"
SAMPLING_RATE: float = 1.0
METRIC_EXPORT_INTERVAL_MILLIS: int = 60_000

_providers: tuple[TracerProvider, MeterProvider, LoggerProvider] | None = None
_logger = logging.getLogger(__name__)


def otlp_mode() -> bool:
    """Whether ``OTEL_EXPORTER_OTLP_ENDPOINT`` selects the OTLP exporters."""
    return bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"))


def _env_attributes() -> Mapping[str, AttributeValue]:
    return OTELResourceDetector().detect().attributes or {}


def effective_environment(fallback: str) -> str:
    """Resolve ``deployment.environment.name``: ``OTEL_RESOURCE_ATTRIBUTES`` beats ``fallback``.

    Both the OTel resource and the Bugsink ``environment`` tag are fed from
    this one resolver, so the two backends label a deploy identically.
    """
    environment = _env_attributes().get("deployment.environment.name")
    return environment if isinstance(environment, str) else fallback


def build_resource(environment: str) -> Resource:
    return Resource.create(
        {
            "service.name": SERVICE_NAME,
            "service.version": __version__,
            "deployment.environment.name": environment,
            **_env_attributes(),
        }
    )


def build_exporters(observability_dir: Path) -> tuple[SpanExporter, MetricExporter, LogRecordExporter]:
    """The span, metric and log exporters for the active mode.

    The OTLP exporters read their endpoint from the environment and append
    the signal path (``/v1/traces`` ...) themselves: passing ``endpoint=``
    would post to the bare base URL and get a 404.
    """
    if otlp_mode():
        return OTLPSpanExporter(), OTLPMetricExporter(), OTLPLogExporter()
    return (
        FileSpanExporter(str(observability_dir / "traces.jsonl")),
        FileMetricExporter(str(observability_dir / "metrics.jsonl")),
        FileLogExporter(str(observability_dir / "logs.jsonl")),
    )


def setup_telemetry(observability_dir: Path, *, environment: str) -> None:
    """Install the global providers and the auto-instrumentation; a no-op from the second call on.

    ``AioHttpClientInstrumentor`` must be armed before any
    ``aiohttp.ClientSession`` is constructed, otherwise that session has no
    ``TraceConfig`` and its calls are not traced: call this before the CLI or
    the API build their sessions.

    The providers are process-global and the OTel APIs refuse a second
    ``set_tracer_provider``, so a hot-reloaded row (L0) must re-enter this as
    a no-op instead of tearing the globals down and re-creating them. Each
    provider shuts itself down at process exit through its own ``atexit``
    handler.
    """
    global _providers
    if _providers is not None:
        return

    observability_dir.mkdir(parents=True, exist_ok=True)
    resource = build_resource(environment)
    span_exporter, metric_exporter, log_exporter = build_exporters(observability_dir)

    tracer_provider = TracerProvider(resource=resource, sampler=ParentBased(TraceIdRatioBased(SAMPLING_RATE)))
    tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
    trace.set_tracer_provider(tracer_provider)

    metric_reader = PeriodicExportingMetricReader(
        exporter=metric_exporter,
        export_interval_millis=METRIC_EXPORT_INTERVAL_MILLIS,
    )
    meter_provider = MeterProvider(resource=resource, metric_readers=[metric_reader])
    metrics.set_meter_provider(meter_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))
    _logs.set_logger_provider(logger_provider)
    _providers = (tracer_provider, meter_provider, logger_provider)

    for instrumentor in (SystemMetricsInstrumentor, AioHttpClientInstrumentor, SQLite3Instrumentor):
        instrumentor().instrument()


def instrument_fastapi_app(app: Any) -> None:
    """Instrument a FastAPI app; call it after :func:`setup_telemetry`.

    Idempotent and quiet: the webserver row re-runs this on every config reload, and the
    instrumentor only warns when asked to instrument an app twice — its own marker on the
    app says whether it already ran.
    """
    if not getattr(app, "_is_instrumented_by_opentelemetry", False):
        FastAPIInstrumentor.instrument_app(app)


def flush_telemetry() -> None:
    """Force-export buffered spans, metrics and logs without tearing the providers down.

    A fiber disposer can run while the process keeps serving, so it may only
    flush; shutting the providers down is left to their own exit handlers.
    """
    for provider in _providers or ():
        try:
            provider.force_flush()
        except Exception as e:
            _logger.debug("%s flush failed: %s", type(provider).__name__, e)


__all__ = [
    "SAMPLING_RATE",
    "SERVICE_NAME",
    "build_exporters",
    "build_resource",
    "effective_environment",
    "flush_telemetry",
    "instrument_fastapi_app",
    "otlp_mode",
    "setup_telemetry",
]
