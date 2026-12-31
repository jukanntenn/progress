"""Telemetry hub seam (PRFC phase 3): sink fan-out and the business-event funnel."""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import patch

import pytest

from progress.config.root import CoreConfig
from progress.kernel import Entry, boot
from progress.kernel.events import _report_background_error
from progress.observability import metrics as metrics_module, record_business_event
from progress.runtime.telemetry import TelemetryService, make_telemetry_entry, make_telemetry_otel_entry

TOKEN_URL = "https://x-access-token:ghp_SECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.flushed = False

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append((kind, payload))

    def flush(self) -> None:
        self.flushed = True


class FailingSink:
    def write(self, kind: str, payload: dict[str, Any]) -> None:
        raise RuntimeError("sink broke")


def _sink_entry(sink: Any) -> Entry:
    async def _apply(ctx: Any, config: Any) -> None:
        ctx.effect(ctx.telemetry.add_sink(sink))

    return Entry(id=f"sink-{id(sink)}", plugin=_apply, inject=["telemetry"])


def _config_entry(cfg: CoreConfig) -> Entry:
    async def _apply(ctx: Any, config: Any) -> None:
        ctx.provide("config", cfg)

    return Entry(id="stub-config", plugin=_apply)


async def test_third_party_sink_receives_scrubbed_business_events(tmp_state_home: str) -> None:
    sink = RecordingSink()
    async with boot([_config_entry(CoreConfig(state_home=tmp_state_home)), make_telemetry_entry(), _sink_entry(sink)]):
        record_business_event(
            "progress.test.event",
            attributes={"repo": "acme/app", "secret_key": "abc", "url": TOKEN_URL},
        )
    assert sink.events == [
        (
            "business_event",
            {
                "name": "progress.test.event",
                "value": 1,
                "attributes": {"repo": "acme/app", "secret_key": "[REDACTED]", "url": CLEAN_URL},
            },
        )
    ]


async def test_a_failing_sink_does_not_block_the_others(tmp_state_home: str) -> None:
    healthy = RecordingSink()
    rows = [
        _config_entry(CoreConfig(state_home=tmp_state_home)),
        make_telemetry_entry(),
        _sink_entry(FailingSink()),
        _sink_entry(healthy),
    ]
    async with boot(rows):
        record_business_event("progress.test.event")

    assert len(healthy.events) == 1


async def test_hub_row_wires_background_errors_to_bugsink(tmp_state_home: str) -> None:
    rows = [_config_entry(CoreConfig(state_home=tmp_state_home)), make_telemetry_entry()]
    async with boot(rows):
        with patch("sentry_sdk.capture_exception") as capture:
            _report_background_error("test/event", ValueError("listener failed"))
    exc = capture.call_args.args[0]
    assert isinstance(exc, ValueError)


async def test_funnel_and_sinks_are_released_on_dispose(tmp_state_home: str) -> None:
    sentinel = RecordingSink()
    previous = metrics_module.set_active_hub(sentinel)
    try:
        sink = RecordingSink()
        rows = [_config_entry(CoreConfig(state_home=tmp_state_home)), make_telemetry_entry(), _sink_entry(sink)]
        async with boot(rows) as ctx:
            hub = ctx.get(TelemetryService)
            assert metrics_module._active_hub is hub
            record_business_event("progress.test.event")
        assert metrics_module._active_hub is sentinel
        assert hub.sinks == []
        assert sink.flushed is True

        record_business_event("progress.test.event")
        assert len(sink.events) == 1
    finally:
        metrics_module.set_active_hub(previous)


async def test_backend_flush_leaves_the_event_loop(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An SDK flush is a blocking network round trip; a reloading row must not stall the loop with it."""
    threads: list[int] = []
    monkeypatch.setattr("progress.runtime.telemetry.flush_telemetry", lambda: threads.append(threading.get_ident()))
    cfg = CoreConfig(state_home=tmp_state_home)

    async with boot([_config_entry(cfg), make_telemetry_entry(), make_telemetry_otel_entry()]):
        loop_thread = threading.get_ident()

    assert len(threads) == 1
    assert threads[0] != loop_thread
