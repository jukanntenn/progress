"""Bugsink error reporting through sentry-sdk (spec 04).

Bugsink receives error events only: ``traces_sample_rate=0`` keeps Sentry's
own trace plumbing out of OTel's way, and every event passes through
``scrub_event`` before it leaves the process. Bugsink applies no
server-side scrubbing, so that hook is the only redaction on this path.
"""

from __future__ import annotations

from contextlib import suppress
import logging

import sentry_sdk

from progress.observability.scrub import scrub_event

_logger = logging.getLogger(__name__)


def init_bugsink(dsn: str, environment: str, version: str, component: str) -> None:
    """Initialize sentry-sdk for Bugsink.

    An empty ``dsn`` disables error reporting with a warning, and a failed
    initialization degrades the same way instead of blocking startup.
    """
    if not dsn:
        _logger.warning("bugsink dsn empty; error reporting disabled")
        return
    try:
        sentry_sdk.init(
            dsn=dsn,
            environment=environment,
            release=f"progress@{version}",
            traces_sample_rate=0,
            auto_session_tracking=False,
            send_default_pii=False,
            before_send=scrub_event,
        )
        sentry_sdk.set_tag("component", component)
    except Exception as e:
        _logger.warning("bugsink initialization failed; error events will not be sent: %s", e)


def flush_bugsink() -> None:
    """Flush pending events; a failure is contained."""
    with suppress(Exception):
        sentry_sdk.flush(timeout=5)


def report_severe(exc: BaseException) -> None:
    """Best-effort Bugsink capture for a swallowed severe exception.

    Policy (single source of truth): every caught exception is reported unless
    the catch is provably part of the normal business-logic chain (probe /
    multi-format try / filter / cleanup) — graceful degradation included.
    Never raises; a no-op when Bugsink is uninitialized (early startup) or
    unconfigured (empty DSN). Events pass through ``before_send=scrub_event``
    so secrets stay redacted.
    """
    with suppress(Exception):
        sentry_sdk.capture_exception(exc)


__all__ = ["flush_bugsink", "init_bugsink", "report_severe"]
