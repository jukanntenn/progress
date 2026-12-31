"""Integration discovery: the entry-point scan is cached until something invalidates it."""

from __future__ import annotations

from collections.abc import Iterator
import importlib.metadata

import pytest

from progress.integrations.registry import discover_integrations, invalidate_entry_points


class _FakeEntryPoint:
    def __init__(self, name: str) -> None:
        self.name = name

    def load(self) -> type:
        return type(self.name.capitalize(), (), {})


class _Scanner:
    """Stands in for ``importlib.metadata.entry_points``: counts scans, serves what is installed."""

    def __init__(self) -> None:
        self.installed: list[_FakeEntryPoint] = []
        self.scans = 0

    def __call__(self, **params: str) -> list[_FakeEntryPoint]:
        assert params == {"group": "progress.integrations"}
        self.scans += 1
        return list(self.installed)


@pytest.fixture
def scanner(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Scanner]:
    scan = _Scanner()
    monkeypatch.setattr(importlib.metadata, "entry_points", scan)
    invalidate_entry_points()
    yield scan
    invalidate_entry_points()


def test_the_scan_runs_once_across_calls(scanner: _Scanner) -> None:
    """Every config route asks for section models; none of them should rescan site-packages."""
    scanner.installed.append(_FakeEntryPoint("cached-plugin"))
    assert "cached-plugin" in discover_integrations()
    scanner.installed.clear()
    assert "cached-plugin" in discover_integrations()
    assert scanner.scans == 1


def test_invalidation_makes_a_newly_installed_plugin_visible(scanner: _Scanner) -> None:
    assert "late-plugin" not in discover_integrations()
    scanner.installed.append(_FakeEntryPoint("late-plugin"))
    assert "late-plugin" not in discover_integrations()

    invalidate_entry_points()

    assert "late-plugin" in discover_integrations()
    assert scanner.scans == 2


def test_a_failed_scan_is_retried_on_the_next_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a successful scan is cached: a broken environment must not hide plugins until a recompose."""
    attempts = 0

    def flaky(**params: str) -> list[_FakeEntryPoint]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("unreadable dist-info")
        return [_FakeEntryPoint("late-plugin")]

    monkeypatch.setattr(importlib.metadata, "entry_points", flaky)
    invalidate_entry_points()
    try:
        assert "late-plugin" not in discover_integrations()

        assert "late-plugin" in discover_integrations()
        assert attempts == 2
    finally:
        invalidate_entry_points()
