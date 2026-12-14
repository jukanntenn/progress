"""Business metrics helpers (spec 04).

``observe_span`` wraps a block in an OTel span and records a duration
histogram and a failure counter under the same name;
``record_business_event`` counts a discrete business event and fans it out
to the sinks of the active telemetry hub; ``observe_gauge`` registers a
gauge that is sampled on every metric collection.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from functools import cache
from time import perf_counter
from typing import Any, Protocol

from opentelemetry import metrics, trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.util.types import AttributeValue

from progress.observability.scrub import scrub_secrets

GaugeReading = tuple[float, dict[str, str]]


class TelemetrySink(Protocol):
    """Sync sink contract; write failures are contained by the hub."""

    def write(self, kind: str, payload: dict[str, Any]) -> None: ...


_active_hub: TelemetrySink | None = None


def set_active_hub(hub: TelemetrySink | None) -> TelemetrySink | None:
    """Install the hub that receives business events and return the previous one.

    Business events are recorded from sync functions that hold no ``ctx``,
    so the hub is reached through this process-wide funnel rather than
    through service injection: a row installs it on apply and restores the
    previous value on dispose. With no hub installed (unit tests, hub-less
    boots) events only reach the OTel counter.
    """
    global _active_hub
    previous, _active_hub = _active_hub, hub
    return previous


@cache
def _histogram(name: str) -> metrics.Histogram:
    return metrics.get_meter("progress").create_histogram(
        name=f"{name}.duration",
        unit="s",
        description=f"Duration of {name}",
    )


@cache
def _counter(name: str, description: str) -> metrics.Counter:
    return metrics.get_meter("progress").create_counter(name=name, description=description)


@asynccontextmanager
async def observe_span(
    name: str, *, attributes: Mapping[str, AttributeValue] | None = None
) -> AsyncIterator[trace.Span]:
    """Wrap a block in the span ``name`` and yield the span.

    A duration histogram ``<name>.duration`` and a failure counter
    ``<name>.failures`` are recorded under the same name, with the scrubbed
    ``attributes``. An exception escaping the block is recorded on the span
    by the SDK (exception event and ERROR status), counted as a failure and
    propagates unchanged.
    """
    attrs = scrub_secrets(attributes or {})
    start = perf_counter()
    with trace.get_tracer("progress").start_as_current_span(name, attributes=attrs) as span:
        try:
            yield span
        except Exception:
            _counter(f"{name}.failures", f"Failure count of {name}").add(1, attrs)
            raise
        finally:
            _histogram(name).record(perf_counter() - start, attrs)


def mark_span_outcome(status: str, *, error_message: str = "") -> None:
    """Mirror a business outcome onto the currently active OTel span.

    Integrations (and other swallowed-error flows) report success/failure via
    a status string rather than by propagating an exception.
    :func:`observe_span` only marks a span ERROR when an exception escapes,
    so a partial/failed run would otherwise look successful in traces. This
    records ``status`` as a span attribute always, and marks the span ERROR
    on a hard ``"failed"``.
    """
    span = trace.get_current_span()
    span.set_attribute("result.status", status)
    if status == "failed":
        span.set_status(trace.Status(trace.StatusCode.ERROR, error_message or "operation failed"))


def record_business_event(
    name: str, *, value: float = 1, attributes: Mapping[str, AttributeValue] | None = None
) -> None:
    """Count a business event and pass it to the sinks of the active hub, if any.

    Attributes are scrubbed once, here, so the counter and every sink see
    the same redacted payload.
    """
    payload = {"name": name, "value": value, "attributes": scrub_secrets(attributes or {})}
    _counter(name, f"Business event: {name}").add(value, payload["attributes"])
    if _active_hub is not None:
        _active_hub.write("business_event", payload)


def observe_gauge(
    name: str,
    readings: Callable[[], Iterable[GaugeReading]],
    *,
    unit: str,
    description: str,
) -> None:
    """Register a gauge sampled on every metric collection.

    ``readings`` returns ``(value, attributes)`` pairs when called. A
    callback gauge keeps its series present between collections, where a
    sync gauge emits a point only on ``set()`` and goes stale in the stores.
    """

    def _observe(_options: CallbackOptions) -> list[Observation]:
        return [Observation(value, attributes) for value, attributes in readings()]

    metrics.get_meter("progress").create_observable_gauge(
        name, callbacks=[_observe], unit=unit, description=description
    )


__all__ = [
    "TelemetrySink",
    "mark_span_outcome",
    "observe_gauge",
    "observe_span",
    "record_business_event",
    "set_active_hub",
]
