"""Observability wiring: the structlog→OTel log bridge, environment identity and exporter selection."""

from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import Any

from fastapi import FastAPI
from opentelemetry._logs import SeverityNumber
from opentelemetry.exporter.otlp.json.file._log_exporter import FileLogExporter
from opentelemetry.exporter.otlp.json.file.metric_exporter import FileMetricExporter
from opentelemetry.exporter.otlp.json.file.trace_exporter import FileSpanExporter
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
import pytest

from progress import __version__
from progress.observability.logging import OtelLogHandler, configure_structlog
from progress.observability.telemetry import (
    build_exporters,
    build_resource,
    effective_environment,
    instrument_fastapi_app,
    otlp_mode,
)

pytestmark = pytest.mark.usefixtures("clean_root_logger")

TOKEN_URL = "https://x-access-token:ghp_SECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class _Recorder:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def emit(self, **kwargs: Any) -> None:
        self.records.append(kwargs)


def _handle(
    msg: Any,
    level: int,
    name: str = "test.bridge",
    exc_info: Any = None,
    handler_level: int = logging.INFO,
) -> _Recorder:
    """Push one record through ``Handler.handle``, so the level filter is part of what is tested."""
    recorder = _Recorder()
    record = logging.LogRecord(
        name=name, level=level, pathname=__file__, lineno=1, msg=msg, args=None, exc_info=exc_info
    )
    OtelLogHandler(level=handler_level, logger=recorder).handle(record)
    return recorder


def test_bridge_ships_info_and_above() -> None:
    shipped = _handle({"event": "info event", "level": "info", "integration": "repo"}, logging.INFO).records
    _handle({"event": "debug event", "level": "debug"}, logging.DEBUG)
    shipped += _handle({"event": "error event", "level": "error"}, logging.ERROR).records
    assert [r["body"] for r in shipped] == ["info event", "error event"]
    assert [r["severity_text"] for r in shipped] == ["INFO", "ERROR"]
    assert shipped[0]["attributes"] == {"integration": "repo"}


@pytest.mark.parametrize(
    ("level", "severity"),
    [
        (logging.DEBUG, "DEBUG"),
        (logging.INFO, "INFO"),
        (logging.WARNING, "WARN"),
        (logging.ERROR, "ERROR"),
        (logging.CRITICAL, "FATAL"),
    ],
)
def test_severity_follows_the_otel_log_data_model(level: int, severity: str) -> None:
    recorder = _handle({"event": "e", "level": "whatever-structlog-named-it"}, level, handler_level=logging.DEBUG)
    (record,) = recorder.records
    assert record["severity_text"] == severity
    assert record["severity_number"] == SeverityNumber[severity]


def test_unknown_level_is_unspecified() -> None:
    (record,) = _handle("custom level", 25).records
    assert record["severity_text"] == "UNSPECIFIED"
    assert record["severity_number"] == SeverityNumber.UNSPECIFIED


def test_bridge_scrubs_a_stdlib_dict_at_the_sink() -> None:
    event = {"repo_url": TOKEN_URL, "Authorization": "Bearer qwerty", "token": "ghp_X"}
    (record,) = _handle(event, logging.ERROR).records
    assert record["attributes"] == {"repo_url": CLEAN_URL, "Authorization": "[REDACTED]", "token": "[REDACTED]"}


def test_bridge_scrubs_the_body() -> None:
    (record,) = _handle(f"clone failed: git clone {TOKEN_URL} /tmp/repo", logging.ERROR).records
    assert record["body"] == f"clone failed: git clone {CLEAN_URL} /tmp/repo"


def test_bridge_drops_reserved_and_non_scalar_attributes() -> None:
    event = {
        "event": "e",
        "level": "warning",
        "timestamp": "2026-10-04 12:00:00",
        "trace_id": "0" * 32,
        "span_id": "0" * 16,
        "_record": object(),
        "_from_structlog": True,
        "ratio": 0.5,
        "count": 2,
        "tags": ("a", "b"),
        "payload": {"nested": "dict"},
    }
    (record,) = _handle(event, logging.WARNING).records
    assert record["attributes"] == {"ratio": 0.5, "count": 2, "tags": ["a", "b"]}


def test_bridge_renders_exception_into_attributes() -> None:
    try:
        raise ValueError("kaputt")
    except ValueError:
        recorder = _handle({"event": "e", "level": "error", "exc_info": True}, logging.ERROR, exc_info=sys.exc_info())
    (record,) = recorder.records
    assert "ValueError: kaputt" in record["attributes"]["exception"]


def test_bridge_passes_current_context() -> None:
    (record,) = _handle({"event": "e", "level": "info"}, logging.INFO).records
    assert record["context"] is not None


def test_bridge_skips_otel_sdk_loggers() -> None:
    assert _handle("sdk internal noise", logging.ERROR, name="opentelemetry.exporter.otlp").records == []


def test_configure_structlog_attaches_single_bridge_handler(tmp_path: Path) -> None:
    configure_structlog(tmp_path)
    configure_structlog(tmp_path)
    handlers = [h for h in logging.getLogger().handlers if isinstance(h, OtelLogHandler)]
    assert len(handlers) == 1


def test_effective_environment_env_var_beats_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)
    assert effective_environment("production") == "production"
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment.name=staging")
    assert effective_environment("production") == "staging"


def test_environment_matches_the_resource_for_url_encoded_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """One parser must feed the OTel resource and the Bugsink tag, or the two label a deploy differently."""
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment.name=st%20aging")
    assert effective_environment("production") == "st aging"
    assert build_resource("production").attributes["deployment.environment.name"] == "st aging"


def test_resource_env_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)
    plain = build_resource("production").attributes
    assert plain["service.name"] == "progress"
    assert plain["service.version"] == __version__
    assert plain["deployment.environment.name"] == "production"

    monkeypatch.setenv("OTEL_SERVICE_NAME", "progress-staging")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment.name=staging")
    overridden = build_resource("production").attributes
    assert overridden["service.name"] == "progress-staging"
    assert overridden["deployment.environment.name"] == "staging"


def test_otlp_mode_follows_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert otlp_mode() is False
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    assert otlp_mode() is True


def test_otlp_exporters_append_signal_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """kwarg-less construction appends /v1/<signal>; an explicit endpoint kwarg
    would post to the base URL and the collector would answer 404."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    span_exporter, metric_exporter, log_exporter = build_exporters(Path("/tmp/obs"))
    assert isinstance(span_exporter, OTLPSpanExporter)
    assert isinstance(metric_exporter, OTLPMetricExporter)
    assert isinstance(log_exporter, OTLPLogExporter)
    assert span_exporter._endpoint == "http://collector:4318/v1/traces"
    assert metric_exporter._endpoint == "http://collector:4318/v1/metrics"
    assert log_exporter._endpoint == "http://collector:4318/v1/logs"


def test_file_exporters_write_one_file_per_signal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    span_exporter, metric_exporter, log_exporter = build_exporters(tmp_path)
    try:
        assert isinstance(span_exporter, FileSpanExporter)
        assert isinstance(metric_exporter, FileMetricExporter)
        assert isinstance(log_exporter, FileLogExporter)
    finally:
        for exporter in (span_exporter, metric_exporter, log_exporter):
            exporter.shutdown()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["logs.jsonl", "metrics.jsonl", "traces.jsonl"]


def test_instrument_fastapi_app_is_idempotent_and_quiet(caplog: pytest.LogCaptureFixture) -> None:
    """The webserver row re-instruments on every reload; a second call must neither wrap twice nor warn."""
    app = FastAPI()
    with caplog.at_level(logging.WARNING, logger="opentelemetry.instrumentation.fastapi"):
        instrument_fastapi_app(app)
        instrument_fastapi_app(app)
    assert vars(app).get("_is_instrumented_by_opentelemetry") is True
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
