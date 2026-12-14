"""Scenario for ``test_observability_wiring``, run in a fresh interpreter.

Usage: ``python _telemetry_probe.py <otlp|file> <state_home> <result_path>``

The script boots the production serve tree with real telemetry. In ``otlp``
mode the three exporters are swapped for in-memory ones at the exporter
seam; in ``file`` mode nothing is replaced and the test reads the
JSON-Lines files back instead. ``result_path`` receives the in-memory
results; it is written in both modes, and is empty of signal data in file
mode.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import json
import logging
from pathlib import Path
import sys
from typing import Any, override
from unittest.mock import patch

from fastapi import FastAPI
import httpx
from opentelemetry import trace
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics.export import MetricExportResult, MetricExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
import structlog

from progress import __version__
from progress.cli.git.local import CommandException, clone
from progress.config.root import CoreConfig
from progress.kernel import boot
from progress.observability import observe_gauge, observe_span, record_business_event, telemetry
from progress.runtime import compose_serve

TOKEN = "ghp_TOPSECRET"
AUTHENTICATED_URL = f"https://x-access-token:{TOKEN}@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class _SinkMetricExporter(MetricExporter):
    def __init__(self) -> None:
        super().__init__()
        self.frames: list[Any] = []

    # The SDK passes a single MetricsData although the base class annotates a sequence of them.
    @override
    def export(self, metrics_data: Any, timeout_millis: float = 10_000, **kwargs: Any) -> MetricExportResult:
        self.frames.append(metrics_data)
        return MetricExportResult.SUCCESS

    @override
    def force_flush(self, timeout_millis: float = 10_000) -> bool:
        return True

    @override
    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        return None


class _FailingGitProcess:
    returncode = 128

    async def communicate(self) -> tuple[bytes, bytes]:
        return (b"", b"fatal: could not read Username\n")


def _log_records(exporter: InMemoryLogRecordExporter) -> list[dict[str, Any]]:
    return [
        {
            "severity": item.log_record.severity_text,
            "body": str(item.log_record.body),
            "trace_id": f"{item.log_record.trace_id:032x}",
            "span_id": f"{item.log_record.span_id:016x}",
            "attributes": dict(item.log_record.attributes or {}),
        }
        for item in exporter.get_finished_logs()
    ]


def _spans(exporter: InMemorySpanExporter) -> list[dict[str, Any]]:
    return [
        {
            "name": span.name,
            "kind": span.kind.name,
            "status": span.status.status_code.name,
            "description": span.status.description or "",
            "attributes": dict(span.attributes or {}),
            "events": [{"name": event.name, "attributes": dict(event.attributes or {})} for event in span.events],
        }
        for span in exporter.get_finished_spans()
    ]


def _metric_samples(exporter: _SinkMetricExporter) -> dict[str, dict[str, Any]]:
    samples: dict[str, dict[str, Any]] = {}
    for metrics_data in exporter.frames:
        for resource_metrics in metrics_data.resource_metrics:
            for scope_metrics in resource_metrics.scope_metrics:
                if scope_metrics.scope.name != "progress":
                    continue
                for metric in scope_metrics.metrics:
                    data_points = getattr(metric.data, "data_points", ())
                    if data_points:
                        samples[metric.name] = dict(data_points[0].attributes or {})
    return samples


async def _scenario(app: FastAPI, state_home: Path) -> tuple[str, str]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://probe") as client:
        await client.get("/ping")

    with trace.get_tracer("probe").start_as_current_span("probe-span") as probe_span:
        span_context = probe_span.get_span_context()
        log = structlog.get_logger("probe")
        log.info("info event", integration="repo", token="ghp_X")
        log.warning("warn event")
        log.debug("debug event")
        log.critical("critical event")
        stdlib = logging.getLogger("probe.stdlib")
        stdlib.error("stdlib error")
        stdlib.error("clone attempt failed: git clone %s failed (exit=128)", AUTHENTICATED_URL)
        stdlib.error({"repo_url": AUTHENTICATED_URL, "Authorization": "Bearer qwerty"})
        logging.getLogger("opentelemetry.exporter").error("sdk internal noise")
        async with observe_span(
            "probe.observed", attributes={"command": "clone", "token": "ghp_X", "url": AUTHENTICATED_URL}
        ):
            pass

    record_business_event("probe.event", attributes={"repo": "acme/app", "token": "ghp_X"})
    observe_gauge("probe.gauge", lambda: [(1.5, {"k": "v"})], unit="s", description="probe")

    # The leak the scrubbing exists for: the real clone() path failing with
    # the token-bearing URL, logged the way the repo integration logs it.
    with patch("progress.cli.git.local.asyncio.create_subprocess_exec", return_value=_FailingGitProcess()):
        try:
            await clone(AUTHENTICATED_URL, state_home / "repo")
        except CommandException as e:
            logging.getLogger("probe.commit").warning("clone attempt 1/3 failed for acme/app: %s; retrying in 3.0s", e)

    await asyncio.sleep(0.7)
    return f"{span_context.trace_id:032x}", f"{span_context.span_id:016x}"


def main() -> None:
    mode, state_home, result_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    logs, spans, metric_exporter = InMemoryLogRecordExporter(), InMemorySpanExporter(), _SinkMetricExporter()

    with ExitStack() as stack:
        if mode == "otlp":
            stack.enter_context(patch.object(telemetry, "OTLPLogExporter", lambda: logs))
            stack.enter_context(patch.object(telemetry, "OTLPSpanExporter", lambda: spans))
            stack.enter_context(patch.object(telemetry, "OTLPMetricExporter", lambda: metric_exporter))
        # The cadence is a code constant; a short one lets the scenario see a collection.
        stack.enter_context(patch.object(telemetry, "METRIC_EXPORT_INTERVAL_MILLIS", 200))

        app = FastAPI()

        @app.get("/ping")
        async def _ping() -> dict[str, bool]:
            return {"ok": True}

        async def _run() -> tuple[str, str]:
            cfg = CoreConfig(state_home=str(state_home))
            async with boot(compose_serve(cfg, app=app)):
                return await _scenario(app, state_home)

        trace_id, span_id = asyncio.run(_run())

    records = _log_records(logs)
    exported_spans = _spans(spans)
    finished_spans = spans.get_finished_spans()
    identity_keys = ("service.name", "service.version", "deployment.environment.name")
    result = {
        "expected_trace_id": trace_id,
        "expected_span_id": span_id,
        "progress_version": __version__,
        "resource": {key: finished_spans[0].resource.attributes.get(key) for key in identity_keys}
        if finished_spans
        else {},
        "otel_handlers": [
            {"type": f"{type(h).__module__}.{type(h).__name__}", "level": logging.getLevelName(h.level)}
            for h in logging.getLogger().handlers
            if "opentelemetry" in type(h).__module__ or type(h).__name__ == "OtelLogHandler"
        ],
        "records": records,
        "spans": exported_spans,
        "metric_samples": _metric_samples(metric_exporter),
        "token_counts": {
            "otel_logs": json.dumps(records).count(TOKEN),
            "spans": json.dumps(exported_spans).count(TOKEN),
            "progress.log": (state_home / "logs" / "progress.log").read_text(encoding="utf-8").count(TOKEN),
        },
    }
    result_path.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
