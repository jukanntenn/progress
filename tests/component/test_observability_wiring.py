"""Real-wiring observability tests.

Every in-process test stubs the telemetry rows (root ``conftest.py``), so
these tests run ``_telemetry_probe.py`` in a fresh interpreter: it boots the
production serve tree, drives an HTTP request, the business-metric helpers
and a failing token-bearing ``clone()``, and reports what each signal
received.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

PROBE = Path(__file__).with_name("_telemetry_probe.py")
TOKEN = "ghp_TOPSECRET"
CLEAN_URL = "https://github.com/acme/app.git"
PROBE_EVENTS = ("info event", "warn event", "debug event", "critical event", "stdlib error")
SHIPPED_EVENTS = [
    ("INFO", "info event"),
    ("WARN", "warn event"),
    ("FATAL", "critical event"),
    ("ERROR", "stdlib error"),
]
SCRUBBED_ATTRIBUTES = {"command": "clone", "token": "[REDACTED]", "url": CLEAN_URL}


def _run_probe(tmp_path: Path, mode: str, **env_overrides: str) -> dict[str, Any]:
    state_home = tmp_path / "state"
    result_path = tmp_path / "result.json"
    env = {key: value for key, value in os.environ.items() if not key.startswith("OTEL_")}
    if mode == "otlp":
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://127.0.0.1:4318"
    env.update(env_overrides)
    proc = subprocess.run(
        [sys.executable, str(PROBE), mode, str(state_home), str(result_path)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert proc.returncode == 0, f"probe failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    return json.loads(result_path.read_text(encoding="utf-8"))


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_otlp_mode_exports_each_signal_once(tmp_path: Path) -> None:
    data = _run_probe(
        tmp_path,
        "otlp",
        OTEL_SERVICE_NAME="progress-probe",
        OTEL_RESOURCE_ATTRIBUTES="deployment.environment.name=staging",
    )

    assert data["otel_handlers"] == [{"type": "progress.observability.logging.OtelLogHandler", "level": "INFO"}]

    records = [r for r in data["records"] if r["body"] in PROBE_EVENTS]
    assert [(r["severity"], r["body"]) for r in records] == SHIPPED_EVENTS
    assert all(r["trace_id"] == data["expected_trace_id"] for r in records)
    assert all(r["span_id"] == data["expected_span_id"] for r in records)

    attributes_by_body = {r["body"]: r["attributes"] for r in data["records"]}
    assert attributes_by_body["info event"] == {"integration": "repo", "token": "[REDACTED]"}
    assert attributes_by_body[""] == {"repo_url": CLEAN_URL, "Authorization": "[REDACTED]"}
    assert "sdk internal noise" not in attributes_by_body

    spans = {span["name"]: span for span in data["spans"]}
    assert spans["GET /ping"]["kind"] == "SERVER"
    assert spans["probe.observed"]["attributes"] == SCRUBBED_ATTRIBUTES
    git_span = spans["progress.git.op"]
    assert git_span["status"] == "ERROR"
    assert [event["name"] for event in git_span["events"]] == ["exception"]

    samples = data["metric_samples"]
    assert samples["probe.event"] == {"repo": "acme/app", "token": "[REDACTED]"}
    assert samples["probe.observed.duration"] == SCRUBBED_ATTRIBUTES
    assert {"probe.event", "probe.gauge", "probe.observed.duration"} <= samples.keys()

    assert set(data["token_counts"].values()) == {0}
    assert data["resource"] == {
        "service.name": "progress-probe",
        "service.version": data["progress_version"],
        "deployment.environment.name": "staging",
    }

    file_by_event = {entry["event"]: entry for entry in _jsonl(tmp_path / "state" / "logs" / "progress.log")}
    assert "debug event" in file_by_event
    assert "bugsink dsn empty; error reporting disabled" in file_by_event
    for event in PROBE_EVENTS:
        assert file_by_event[event]["trace_id"] == data["expected_trace_id"]
        assert file_by_event[event]["span_id"] == data["expected_span_id"]
    clone_warnings = [event for event in file_by_event if event.startswith("clone attempt 1/3 failed")]
    assert clone_warnings
    assert all(CLEAN_URL in event for event in clone_warnings)


def test_file_mode_writes_three_signals(tmp_path: Path) -> None:
    _run_probe(tmp_path, "file")
    state_home = tmp_path / "state"
    observability = state_home / "observability"

    outputs = [observability / name for name in ("traces.jsonl", "metrics.jsonl", "logs.jsonl")]
    outputs.append(state_home / "logs" / "progress.log")
    assert all(TOKEN not in path.read_text(encoding="utf-8") for path in outputs)

    logs = [
        record
        for frame in _jsonl(observability / "logs.jsonl")
        for resource in frame["resourceLogs"]
        for scope in resource["scopeLogs"]
        for record in scope["logRecords"]
    ]
    shipped = [(record["severityText"], record["body"]["stringValue"]) for record in logs]
    assert [entry for entry in shipped if entry[1] in PROBE_EVENTS] == SHIPPED_EVENTS

    spans = [
        span
        for frame in _jsonl(observability / "traces.jsonl")
        for resource in frame["resourceSpans"]
        for scope in resource["scopeSpans"]
        for span in scope["spans"]
    ]
    git_spans = [span for span in spans if span["name"] == "progress.git.op"]
    assert len(git_spans) == 1
    assert [event["name"] for event in git_spans[0]["events"]] == ["exception"]

    metric_names = {
        metric["name"]
        for frame in _jsonl(observability / "metrics.jsonl")
        for resource in frame["resourceMetrics"]
        for scope in resource["scopeMetrics"]
        for metric in scope["metrics"]
    }
    assert {"probe.event", "probe.gauge", "probe.observed.duration"} <= metric_names
