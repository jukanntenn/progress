"""Secret redaction on the local git path: the authenticated clone URL never reaches a log line or an error message."""

from __future__ import annotations

from contextlib import AbstractContextManager
import logging
from typing import Any, override
import unittest.mock

import pytest

from progress.cli.git.local import CommandException, _run_git, clone

AUTHENTICATED_URL = "https://x-access-token:ghp_TOPSECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class _Process:
    def __init__(self, returncode: int = 128, stderr: bytes = b"fatal: could not read Username\n") -> None:
        self.returncode = returncode
        self._stderr = stderr

    async def communicate(self) -> tuple[bytes, bytes]:
        return (b"", self._stderr)

    def kill(self) -> None:
        return None


def _git(process: _Process) -> AbstractContextManager[Any]:
    return unittest.mock.patch("progress.cli.git.local.asyncio.create_subprocess_exec", return_value=process)


async def test_failure_message_quotes_a_redacted_command() -> None:
    with _git(_Process()), pytest.raises(CommandException) as caught:
        await _run_git(["clone", AUTHENTICATED_URL, "/tmp/repo"], timeout=5)

    message = str(caught.value)
    assert "ghp_TOPSECRET" not in message
    assert f"git clone {CLEAN_URL} /tmp/repo failed (exit=128): fatal: could not read Username" in message


async def test_failure_message_scrubs_credentials_echoed_by_git() -> None:
    stderr = f"fatal: unable to access '{AUTHENTICATED_URL}': Failed to connect\n".encode()
    with _git(_Process(stderr=stderr)), pytest.raises(CommandException) as caught:
        await _run_git(["fetch", "origin"], timeout=5)

    assert "ghp_TOPSECRET" not in str(caught.value)
    assert CLEAN_URL in str(caught.value)


async def test_timeout_message_is_redacted() -> None:
    class _HangingProcess(_Process):
        @override
        async def communicate(self) -> tuple[bytes, bytes]:
            raise TimeoutError

    with _git(_HangingProcess()), pytest.raises(CommandException) as caught:
        await _run_git(["clone", AUTHENTICATED_URL, "/tmp/repo"], timeout=1)

    assert "ghp_TOPSECRET" not in str(caught.value)
    assert f"git clone {CLEAN_URL} /tmp/repo timed out after 1s" in str(caught.value)


async def test_clone_log_line_does_not_carry_the_url(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    with _git(_Process(returncode=0)), caplog.at_level(logging.DEBUG):
        await clone(AUTHENTICATED_URL, tmp_path / "repo")

    assert f"git clone -> {tmp_path / 'repo'}" in caplog.text
    assert AUTHENTICATED_URL not in caplog.text
    assert "ghp_TOPSECRET" not in caplog.text
