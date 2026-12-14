"""Unit tests for ``progress.observability.logging``."""

from __future__ import annotations

import io
import logging
from logging.handlers import TimedRotatingFileHandler
import re
import sys

import pytest
import structlog

from progress.observability.logging import configure_structlog

pytestmark = pytest.mark.usefixtures("clean_root_logger")

TOKEN_URL = "https://x-access-token:ghp_SECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


def _read_log(tmp_path) -> str:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return (tmp_path / "progress.log").read_text()


def test_console_filters_debug(tmp_path):
    before = {id(h) for h in logging.getLogger().handlers}
    configure_structlog(tmp_path, console_level=logging.INFO, file_level=logging.DEBUG)
    added = [h for h in logging.getLogger().handlers if id(h) not in before]
    console_handlers = [
        h
        for h in added
        if isinstance(h, logging.StreamHandler) and not isinstance(h, (logging.FileHandler, TimedRotatingFileHandler))
    ]
    assert console_handlers, "no stderr console handler registered"
    assert console_handlers[0].level == logging.INFO


def test_file_collects_debug(tmp_path):
    configure_structlog(tmp_path, console_level=logging.INFO, file_level=logging.DEBUG)
    file_handler = next(h for h in logging.getLogger().handlers if isinstance(h, TimedRotatingFileHandler))
    assert file_handler.level == logging.DEBUG
    logging.getLogger("test.file.debug").debug("debug line that should reach the file sink")
    assert "debug line that should reach the file sink" in _read_log(tmp_path)


def test_timestamp_format(tmp_path):
    configure_structlog(tmp_path)
    logging.getLogger("test.timestamp").warning("test message")
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", _read_log(tmp_path))


def test_console_renders_human_readable_lines(tmp_path, monkeypatch: pytest.MonkeyPatch):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)
    configure_structlog(tmp_path)
    structlog.get_logger("test.console").warning("clone failed", repo="acme/app", token="ghp_X")
    line = stream.getvalue().strip()
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[warning  \] clone failed\s+repo=acme/app token=\[REDACTED\]",
        line,
    )
    assert "\x1b" not in line


def test_file_sink_scrubs_stdlib_records(tmp_path):
    """The leak shape from the git clone path: a credential-bearing URL interpolated into a stdlib message."""
    configure_structlog(tmp_path)
    logging.getLogger("test.scrub").error("git clone %s /tmp/repo failed (exit=128)", TOKEN_URL)
    content = _read_log(tmp_path)
    assert f"git clone {CLEAN_URL} /tmp/repo failed" in content
    assert "ghp_SECRET" not in content


def test_noisy_third_party_loggers_downgraded(tmp_path):
    """Third-party DEBUG noise (httpx/markdown_it/openai internals) must be
    downgraded to WARNING so it doesn't drown out business DEBUG in the file
    sink, while the root logger stays DEBUG for our own code."""
    configure_structlog(tmp_path)
    for name in ("httpx", "httpcore", "openai", "markdown_it", "aiosqlite"):
        assert logging.getLogger(name).level == logging.WARNING
    assert logging.getLogger().level == logging.DEBUG
