"""Unit tests for ``progress.observability.metrics`` (spec 04).

The business-metric helpers are wired into the run pipeline. In the default
test environment no provider is registered and the OTel API hands back
no-op proxies, so the helpers must be safe no-ops there. The ``sdk``
fixture binds real SDK objects through local providers instead, leaving the
process-global providers untouched.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import StatusCode, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
import pytest

from progress.observability import (
    mark_span_outcome,
    metrics as metrics_module,
    observe_gauge,
    observe_span,
    record_business_event,
)
from progress.observability.metrics import set_active_hub

TOKEN_URL = "https://x-access-token:ghp_SECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class _RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append((kind, payload))


class _Sdk:
    """Local providers with in-memory export; what the helpers recorded is read back from here."""

    def __init__(self) -> None:
        self.spans = InMemorySpanExporter()
        self.reader = InMemoryMetricReader()
        tracer_provider = TracerProvider()
        tracer_provider.add_span_processor(SimpleSpanProcessor(self.spans))
        self.tracer = tracer_provider.get_tracer("test")
        self.meter = MeterProvider(metric_readers=[self.reader]).get_meter("test")

    def points(self) -> dict[str, list[tuple[Any, dict[str, Any]]]]:
        data = self.reader.get_metrics_data()
        assert data is not None
        return {
            metric.name: [
                (getattr(point, "value", None), dict(point.attributes or {}))
                for point in getattr(metric.data, "data_points", ())
            ]
            for resource in data.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
        }


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Sdk]:
    harness = _Sdk()
    # Instruments are cached per name, so the cache is cleared on both sides
    # of the test to keep instruments bound to this provider out of others.
    metrics_module._histogram.cache_clear()
    metrics_module._counter.cache_clear()
    monkeypatch.setattr(trace, "get_tracer", lambda name: harness.tracer)
    monkeypatch.setattr(metrics, "get_meter", lambda name: harness.meter)
    yield harness
    metrics_module._histogram.cache_clear()
    metrics_module._counter.cache_clear()


@pytest.fixture
def sink() -> Iterator[_RecordingSink]:
    recording = _RecordingSink()
    previous = set_active_hub(recording)
    yield recording
    set_active_hub(previous)


class TestNoOpInTestEnvironment:
    """No provider registered (the test environment): never raise, regardless of the proxy meter."""

    def test_record_business_event_does_not_raise(self) -> None:
        record_business_event("progress.test.event", attributes={"k": "v"})
        record_business_event("progress.test.event", value=5)

    async def test_observe_span_does_not_raise(self) -> None:
        async with observe_span("progress.test.span", attributes={"k": "v"}):
            value = await _sample_async()
        assert value == 42

    async def test_observe_span_propagates_exception(self) -> None:
        with pytest.raises(ValueError, match="boom"):
            async with observe_span("progress.test.span"):
                raise ValueError("boom")

    def test_observe_gauge_does_not_raise(self) -> None:
        observe_gauge("progress.test.gauge", lambda: [(1.0, {"k": "v"})], unit="s", description="d")

    def test_mark_span_outcome_does_not_raise(self) -> None:
        mark_span_outcome("failed", error_message="boom")


class TestWithRealProviders:
    async def test_observe_span_yields_the_span_and_scrubs_its_attributes(self, sdk: _Sdk) -> None:
        attributes = {"command": "clone", "token": "ghp_X", "url": TOKEN_URL}
        async with observe_span("test.span", attributes=attributes) as span:
            assert span.get_span_context().is_valid
            assert attributes == {"command": "clone", "token": "ghp_X", "url": TOKEN_URL}

        (recorded,) = sdk.spans.get_finished_spans()
        assert recorded.name == "test.span"
        assert recorded.status.status_code == StatusCode.UNSET
        assert dict(recorded.attributes or {}) == {"command": "clone", "token": "[REDACTED]", "url": CLEAN_URL}
        assert "test.span.duration" in sdk.points()
        assert "test.span.failures" not in sdk.points()

    async def test_observe_span_records_an_escaping_exception_once(self, sdk: _Sdk) -> None:
        with pytest.raises(ValueError, match="boom"):
            async with observe_span("test.failing"):
                raise ValueError("boom")

        (recorded,) = sdk.spans.get_finished_spans()
        assert recorded.status.status_code == StatusCode.ERROR
        assert [event.name for event in recorded.events] == ["exception"]
        points = sdk.points()
        assert points["test.failing.failures"] == [(1, {})]
        assert "test.failing.duration" in points

    async def test_mark_span_outcome_mirrors_business_status(self, sdk: _Sdk) -> None:
        async with observe_span("test.outcome"):
            mark_span_outcome("down")
            mark_span_outcome("failed", error_message="integration x failed")

        (recorded,) = sdk.spans.get_finished_spans()
        assert dict(recorded.attributes or {}) == {"result.status": "failed"}
        assert recorded.status.status_code == StatusCode.ERROR
        assert recorded.status.description == "integration x failed"

    def test_record_business_event_counts_and_fans_out(self, sdk: _Sdk, sink: _RecordingSink) -> None:
        record_business_event("test.event", value=3, attributes={"repo": "acme/app", "token": "ghp_X"})
        assert sdk.points()["test.event"] == [(3, {"repo": "acme/app", "token": "[REDACTED]"})]
        assert sink.events == [
            (
                "business_event",
                {"name": "test.event", "value": 3, "attributes": {"repo": "acme/app", "token": "[REDACTED]"}},
            )
        ]

    def test_record_business_event_reaches_the_counter_without_a_hub(self, sdk: _Sdk) -> None:
        record_business_event("test.event", attributes={"repo": "acme/app"})
        assert sdk.points()["test.event"] == [(1, {"repo": "acme/app"})]

    def test_observe_gauge_samples_on_every_collection(self, sdk: _Sdk) -> None:
        current = [(1.5, {"k": "v"})]
        observe_gauge("test.gauge", lambda: current, unit="s", description="d")
        assert sdk.points()["test.gauge"] == [(1.5, {"k": "v"})]
        current[:] = [(2.5, {"k": "w"})]
        assert sdk.points()["test.gauge"] == [(2.5, {"k": "w"})]


async def _sample_async() -> int:
    return 42
