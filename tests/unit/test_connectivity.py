"""Unit tests for ``progress.config.connectivity`` (the shared probe helper)."""

from __future__ import annotations

import asyncio

from progress.config.connectivity import connection_test_sections, probe
from progress.integrations.registry import discover_integrations


class TestProbe:
    async def test_success_records_status_and_elapsed(self) -> None:
        async def run() -> int:
            return 204

        result = await probe("T", "https://x", run)
        assert result.ok is True
        assert result.status_code == 204
        assert result.error is None
        assert result.elapsed_ms >= 0

    async def test_failure_carries_the_exception_text(self) -> None:
        async def run() -> int:
            raise RuntimeError("HTTP 404")

        result = await probe("T", "https://x", run)
        assert result.ok is False
        assert result.status_code is None
        assert result.error == "HTTP 404"

    async def test_failure_without_message_names_the_exception_type(self) -> None:
        async def run() -> int:
            raise ValueError

        result = await probe("T", "https://x", run)
        assert result.error == "ValueError"

    async def test_secrets_are_redacted_from_the_error(self) -> None:
        async def run() -> int:
            raise RuntimeError("rejected key hunter2 for https://user:pw@host/x")

        result = await probe("T", "https://x", run, secrets=("hunter2", ""))
        assert result.error == "rejected key [REDACTED] for https://host/x"

    async def test_timeout_is_reported_not_raised(self) -> None:
        async def run() -> int:
            await asyncio.sleep(1)
            return 200

        result = await probe("T", "https://x", run, timeout=0.01)
        assert result.ok is False
        assert result.error == "timed out after 0.01s"
        assert result.elapsed_ms < 1000


class TestConnectionTestSections:
    def test_core_is_first_and_every_entry_has_a_probe(self) -> None:
        sections = connection_test_sections()
        assert sections[0] == "core"
        integrations = discover_integrations()
        assert set(sections[1:]) == {name for name, cls in integrations.items() if hasattr(cls, "test_connection")}
        assert "proposal" not in sections
