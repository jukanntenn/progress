"""Telemetry rows: the hub and the logfile / otel / bugsink backends (PRFC 2026-08-31 phase 3).

``ctx.telemetry`` is a sink seam: backends and third-party rows register
sinks, and ``record_business_event`` writes every business event to each of
them through the funnel the hub row installs. The one ordering invariant
inject cannot derive: the OTel aiohttp instrumentor must arm before any
session is created, so the otel backend provides the ``telemetryOtel``
marker and ``http`` injects it by name.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from progress import __version__
from progress.kernel import Definition, Entry
from progress.kernel.events import set_background_error_handler
from progress.observability.bugsink import flush_bugsink, init_bugsink, report_severe
from progress.observability.logging import configure_structlog
from progress.observability.metrics import TelemetrySink, set_active_hub
from progress.observability.telemetry import effective_environment, flush_telemetry, setup_telemetry

if TYPE_CHECKING:
    from progress.config.root import CoreConfig

logger = logging.getLogger(__name__)


class TelemetryService(Definition):
    service_name = "telemetry"


class TelemetryOtel(Definition):
    service_name = "telemetryOtel"


class TelemetryHub:
    """Sink registry: every business event is written to each registered sink.

    A sink that exposes ``flush`` is flushed when it is unregistered, and
    when the hub is disposed if it is still registered. Fibers unload in
    reverse order, so a sink's owning row is gone before the hub row: the
    hub's own teardown cannot be the only flush point.
    """

    def __init__(self) -> None:
        self.sinks: list[TelemetrySink] = []

    def add_sink(self, sink: TelemetrySink) -> Callable[[], None]:
        self.sinks.append(sink)

        def _remove() -> None:
            if sink in self.sinks:
                self.sinks.remove(sink)
                _flush_sink(sink)

        return _remove

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        for sink in self.sinks:
            try:
                sink.write(kind, payload)
            except Exception:
                logger.exception("telemetry sink failed")

    def flush(self) -> None:
        for sink in self.sinks:
            _flush_sink(sink)


def _flush_sink(sink: TelemetrySink) -> None:
    flush = getattr(sink, "flush", None)
    if flush is None:
        return
    try:
        flush()
    except Exception:
        logger.exception("telemetry sink flush failed")


def make_telemetry_entry() -> Entry:
    """The hub: installs the business-event funnel and the background-error reporter."""

    async def _apply(ctx: Any, config: Any) -> None:
        hub = TelemetryHub()
        previous_hub = set_active_hub(hub)
        set_background_error_handler(lambda event, exc: report_severe(exc))
        ctx.provide(TelemetryService, hub)

        def _teardown() -> None:
            set_active_hub(previous_hub)
            set_background_error_handler(None)
            hub.flush()

        ctx.effect(_teardown)

    return Entry(id="telemetry", plugin=_apply)


def make_telemetry_otel_entry() -> Entry:
    """OTel traces/metrics/logs and the auto-instrumentation; provides ``telemetryOtel``."""

    async def _apply(ctx: Any, config: Any) -> None:
        cfg: CoreConfig = ctx.config
        setup_telemetry(
            Path(cfg.state_home) / "observability",
            environment=effective_environment(cfg.observability.bugsink.environment),
        )
        ctx.provide(TelemetryOtel, True)
        ctx.effect(partial(_flush_off_loop, flush_telemetry))

    return Entry(
        id="telemetry-otel",
        plugin=_apply,
        inject=["config", "telemetry"],
        config_keys=("state_home", "observability"),
    )


def make_telemetry_bugsink_entry(component: str = "cli") -> Entry:
    """Bugsink error reporting (sentry-sdk) with a scrubbing ``before_send``."""

    async def _apply(ctx: Any, config: Any) -> None:
        cfg: CoreConfig = ctx.config
        init_bugsink(
            cfg.observability.bugsink.dsn.get_secret_value(),
            effective_environment(cfg.observability.bugsink.environment),
            __version__,
            component,
        )
        ctx.effect(partial(_flush_off_loop, flush_bugsink))

    return Entry(
        id="telemetry-bugsink",
        plugin=_apply,
        inject=["config", "telemetry"],
        config_keys=("observability",),
    )


def make_telemetry_logfile_entry() -> Entry:
    """File and console logs under ``<state_home>/logs``.

    This row comes before the other backends so that their startup warnings
    (an empty Bugsink DSN, a failed init) land in the configured sinks.
    """

    async def _apply(ctx: Any, config: Any) -> None:
        cfg: CoreConfig = ctx.config
        configure_structlog(Path(cfg.state_home) / "logs")

    return Entry(
        id="telemetry-logfile",
        plugin=_apply,
        inject=["config", "telemetry"],
        config_keys=("state_home",),
    )


async def _flush_off_loop(flush: Callable[[], None]) -> None:
    """An SDK flush is a blocking network round trip, and a fiber disposer runs on the event loop."""
    await asyncio.to_thread(flush)


__all__ = [
    "TelemetryHub",
    "TelemetryOtel",
    "TelemetryService",
    "make_telemetry_bugsink_entry",
    "make_telemetry_entry",
    "make_telemetry_logfile_entry",
    "make_telemetry_otel_entry",
]
