"""structlog logging with file, console and OTel sinks (spec 04).

``structlog.configure`` sets one shared processor chain for structlog
loggers. A stdlib ``TimedRotatingFileHandler`` owns the file (daily rotation,
N days retained) and formats through a ``ProcessorFormatter`` that runs the
same processors on records emitted via stdlib ``logging`` (third-party
libraries), so every sink sees the same event dict.

Three sinks, two level thresholds: stderr is human-readable at
``console_level`` (INFO by default, quiet interactive use); the file is JSON
at ``file_level`` (DEBUG by default, local timezone ``yyyy-mm-dd HH:MM:SS``
timestamps) and is always on — the crash channel when remote sinks are down;
:class:`OtelLogHandler` ships INFO and above to the OTel logs signal.
"""

from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
import traceback
from typing import Any, override
import warnings

from opentelemetry import trace
from opentelemetry._logs import SeverityNumber, get_logger
from opentelemetry.context import get_current
import structlog

from progress.observability.scrub import scrub_secrets, scrub_secrets_processor

LOG_BACKUP_COUNT: int = 14

_SEVERITY = {
    logging.DEBUG: SeverityNumber.DEBUG,
    logging.INFO: SeverityNumber.INFO,
    logging.WARNING: SeverityNumber.WARN,
    logging.ERROR: SeverityNumber.ERROR,
    logging.CRITICAL: SeverityNumber.FATAL,
}
_ATTRIBUTE_TYPES = (str, int, float, bool)
_NON_ATTRIBUTE_KEYS = frozenset(
    {
        "event",
        "level",
        "timestamp",
        "trace_id",
        "span_id",
        "exc_info",
        "stack_info",
        "positional_args",
        "_record",
        "_from_structlog",
    }
)
_owned_handlers: list[logging.Handler] = []


def inject_trace_context(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Add ``trace_id`` and ``span_id`` of the active OTel span, when there is one."""
    span_context = trace.get_current_span().get_span_context()
    if span_context.is_valid:
        event_dict.setdefault("trace_id", f"{span_context.trace_id:032x}")
        event_dict.setdefault("span_id", f"{span_context.span_id:016x}")
    return event_dict


class OtelLogHandler(logging.Handler):
    """Bridge stdlib records, structlog's included, to the OTel logs signal.

    A stdlib ``Handler`` — not a structlog processor — so every record
    reaches the signal exactly once, regardless of how many
    ``ProcessorFormatter`` sinks format it afterwards. A structlog record
    carries its event dict as ``record.msg``: the event becomes the body and
    the remaining scalar fields become attributes; any other record exports
    its message as the body. Severity follows the OTel log data model
    (``WARNING`` → ``WARN``, ``CRITICAL`` → ``FATAL``) and the live trace
    context is attached natively. Records are scrubbed here, at the sink, so
    redaction does not depend on which producer built the record, and
    records from the OTel SDK's own loggers are skipped so an export failure
    cannot feed back into the signal it reports on.

    ``logger`` is injectable for tests. It defaults to the API-level OTel
    logger, a proxy that starts forwarding as soon as the provider is set,
    so the handler may be created before the telemetry providers.
    """

    def __init__(self, level: int = logging.INFO, logger: Any = None) -> None:
        super().__init__(level=level)
        self._logger = logger if logger is not None else get_logger("progress")

    @override
    def emit(self, record: logging.LogRecord) -> None:
        # The SDK's own diagnostics (export failures, retries) must not feed
        # back into the signal they report on.
        if record.name.startswith("opentelemetry"):
            return
        event = dict(record.msg) if isinstance(record.msg, dict) else {"event": record.getMessage()}
        if record.exc_info and record.exc_info[1] is not None:
            event["exception"] = "".join(traceback.format_exception(record.exc_info[1]))
        severity = _SEVERITY.get(record.levelno, SeverityNumber.UNSPECIFIED)
        attributes = {
            key: list(value) if isinstance(value, tuple) else value
            for key, value in event.items()
            if key not in _NON_ATTRIBUTE_KEYS and _is_attribute_value(value)
        }
        self._logger.emit(
            severity_number=severity,
            severity_text=severity.name,
            body=str(scrub_secrets(event.get("event", ""))),
            attributes=scrub_secrets(attributes) or None,
            context=get_current(),
        )


def configure_structlog(
    log_dir: Path,
    *,
    backup_count: int = LOG_BACKUP_COUNT,
    console_level: int = logging.INFO,
    file_level: int = logging.DEBUG,
) -> None:
    """Configure structlog + stdlib logging and attach the three sinks to the root logger.

    Logs go to **stderr** (``console_level``, human-readable), to the file
    ``<log_dir>/progress.log`` (``file_level``, JSON, rotated daily,
    ``backup_count`` days retained) and to the OTel logs signal
    (:class:`OtelLogHandler`, INFO and above).

    ``log_dir`` is created if missing. Restart-safe: the handlers a previous
    call installed on the root logger are removed first, so a hot-reloaded
    row (L0) reconfigures instead of duplicating sinks.
    """
    log_dir.mkdir(parents=True, exist_ok=True)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="%Y-%m-%d %H:%M:%S", utc=False),
        inject_trace_context,
        scrub_secrets_processor,
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    def formatter(renderer: Any) -> structlog.stdlib.ProcessorFormatter:
        return structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                renderer,
            ],
            foreign_pre_chain=shared_processors,
        )

    file_handler = TimedRotatingFileHandler(
        filename=str(log_dir / "progress.log"),
        when="midnight",
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(file_level)
    file_handler.setFormatter(formatter(structlog.processors.JSONRenderer()))

    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_level)
    console_handler.setFormatter(formatter(structlog.dev.ConsoleRenderer(colors=False)))

    # Each sink filters by its own level, so the root logger must pass everything.
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for stale in _owned_handlers:
        root.removeHandler(stale)
        stale.close()
    _owned_handlers.clear()
    otel_handler = OtelLogHandler()
    for handler in (file_handler, console_handler, otel_handler):
        root.addHandler(handler)
        _owned_handlers.append(handler)

    # Third-party DEBUG and trace output (raw SQL with full report content,
    # complete AI prompts, connection lifecycle, parser internals) has no
    # operational value and buries business DEBUG logs in the file sink.
    for noisy in ("tortoise", "pydantic_ai", "httpx", "httpcore", "openai", "markdown_it", "aiosqlite"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.captureWarnings(True)
    # aiohttp warns about disabled TLS-in-TLS on every proxied HTTPS request,
    # even on Python versions where it works; the text checks a transport
    # flag, not the runtime version.
    warnings.filterwarnings(
        "ignore",
        message="An HTTPS request is being sent through an HTTPS proxy",
        category=RuntimeWarning,
    )


def _is_attribute_value(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return all(isinstance(item, _ATTRIBUTE_TYPES) for item in value)
    return isinstance(value, _ATTRIBUTE_TYPES)


__all__ = ["OtelLogHandler", "configure_structlog"]
