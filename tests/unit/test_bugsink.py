"""Unit tests for ``progress.observability.bugsink``."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from progress.observability.bugsink import flush_bugsink, init_bugsink
from progress.observability.scrub import scrub_event


def test_init_configures_error_events_only() -> None:
    with patch("sentry_sdk.init") as init, patch("sentry_sdk.set_tag") as set_tag:
        init_bugsink("https://key@bugsink.example/1", "staging", "1.2.3", "api")
    init.assert_called_once_with(
        dsn="https://key@bugsink.example/1",
        environment="staging",
        release="progress@1.2.3",
        traces_sample_rate=0,
        auto_session_tracking=False,
        send_default_pii=False,
        before_send=scrub_event,
    )
    set_tag.assert_called_once_with("component", "api")


def test_empty_dsn_disables_reporting_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with patch("sentry_sdk.init") as init, caplog.at_level(logging.WARNING):
        init_bugsink("", "production", "1.2.3", "cli")
    init.assert_not_called()
    assert "bugsink dsn empty; error reporting disabled" in caplog.text


def test_failed_init_degrades_instead_of_raising(caplog: pytest.LogCaptureFixture) -> None:
    with patch("sentry_sdk.init", side_effect=RuntimeError("sdk broken")), caplog.at_level(logging.WARNING):
        init_bugsink("https://key@bugsink.example/1", "production", "1.2.3", "cli")
    assert "bugsink initialization failed" in caplog.text


def test_flush_contains_failures() -> None:
    with patch("sentry_sdk.flush", side_effect=RuntimeError("sdk broken")) as flush:
        flush_bugsink()
    flush.assert_called_once_with(timeout=5)
