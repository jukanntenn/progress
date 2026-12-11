"""Component regression tests for the real OTLP observability setup.

Runs ``setup_observability`` in an isolated subprocess so the test suite's
autouse ``_stub_observability`` fixture and process-global OTel singletons do
not mask real handler registration or log export behavior.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

_PROBE_SCRIPT = """
import json
import logging
from pathlib import Path
import sys

from opentelemetry import trace
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics.export import MetricExporter, MetricExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
import structlog

from progress.observability import setup_observability, telemetry


class _SinkMetricExporter(MetricExporter):
    def export(self, metrics_data, timeout_millis=10_000, **kwargs):
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis=30_000):
        return True

    def shutdown(self, timeout_millis=30_000, **kwargs):
        return None


state_home = Path(sys.argv[1])
result_path = Path(sys.argv[2])

exported_logs = InMemoryLogRecordExporter()
telemetry.OTLPLogExporter = lambda: exported_logs
telemetry.OTLPSpanExporter = lambda: InMemorySpanExporter()
telemetry.OTLPMetricExporter = _SinkMetricExporter

setup_observability(str(state_home))

tracer = trace.get_tracer("test.observability")
with tracer.start_as_current_span("probe-span") as span:
    span_ctx = span.get_span_context()
    expected_trace_id = f"{span_ctx.trace_id:032x}"
    expected_span_id = f"{span_ctx.span_id:016x}"
    log = structlog.get_logger("probe")
    log.info("info event", integration="repo")
    log.warning("warn event")
    log.debug("debug event")
    logging.getLogger("probe.stdlib").error("stdlib error")

telemetry.flush_telemetry()
for handler in logging.getLogger().handlers:
    handler.flush()

otel_handlers = [
    {
        "type": f"{type(h).__module__}.{type(h).__name__}",
        "level": logging.getLevelName(h.level),
    }
    for h in logging.getLogger().handlers
    if "opentelemetry" in type(h).__module__ or type(h).__name__ == "OtelLogHandler"
]
records = [
    {
        "severity": item.log_record.severity_text,
        "body": str(item.log_record.body),
        "trace_id": f"{item.log_record.trace_id:032x}" if item.log_record.trace_id else "",
        "span_id": f"{item.log_record.span_id:016x}" if item.log_record.span_id else "",
        "attributes": dict(item.log_record.attributes or {}),
    }
    for item in exported_logs.get_finished_logs()
]
file_lines = [
    json.loads(line)
    for line in (state_home / "logs" / "progress.log").read_text(encoding="utf-8").splitlines()
    if line.strip()
]

result_path.write_text(
    json.dumps(
        {
            "expected_trace_id": expected_trace_id,
            "expected_span_id": expected_span_id,
            "otel_handlers": otel_handlers,
            "records": records,
            "file_lines": file_lines,
        }
    ),
    encoding="utf-8",
)
"""


def test_otlp_log_export_is_single_path_and_filters_debug(tmp_path: Path) -> None:
    state_home = tmp_path / "state"
    result_path = tmp_path / "result.json"
    env = {key: value for key, value in os.environ.items() if not key.startswith("OTEL_")}
    env["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://127.0.0.1:4318"

    proc = subprocess.run(
        [sys.executable, "-c", _PROBE_SCRIPT, str(state_home), str(result_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"probe failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"

    data = json.loads(result_path.read_text(encoding="utf-8"))
    assert data["otel_handlers"] == [{"type": "progress.observability.logging.OtelLogHandler", "level": "INFO"}]

    probe_records = [
        r for r in data["records"] if r["body"] in {"info event", "warn event", "debug event", "stdlib error"}
    ]
    assert [(r["severity"], r["body"]) for r in probe_records] == [
        ("INFO", "info event"),
        ("WARNING", "warn event"),
        ("ERROR", "stdlib error"),
    ]
    assert all(r["severity"] != "DEBUG" for r in data["records"])
    assert all(r["severity"] != "WARN" for r in data["records"])
    assert all(r["trace_id"] == data["expected_trace_id"] for r in probe_records)
    assert all(r["span_id"] == data["expected_span_id"] for r in probe_records)
    assert probe_records[0]["attributes"] == {"integration": "repo"}

    file_by_event = {entry["event"]: entry for entry in data["file_lines"]}
    assert "debug event" in file_by_event
    for event_name in ("info event", "warn event", "debug event", "stdlib error"):
        assert file_by_event[event_name]["trace_id"] == data["expected_trace_id"]
        assert file_by_event[event_name]["span_id"] == data["expected_span_id"]
