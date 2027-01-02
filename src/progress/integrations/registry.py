"""Integration registry: ``@register`` decorator + entry_points discovery.

- Built-in integrations (``repo``/``changelog``/``proposal``) register
  themselves via ``@register`` when their package is imported.
- Third-party integrations declare ``[project.entry-points."progress.integrations"]``
  in their ``pyproject.toml`` and are discovered via ``importlib.metadata``.

The :func:`discover_integrations` function ensures built-in integration
packages are imported on first call so their ``@register`` decorators run,
then layers any third-party entries on top.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import logging
from typing import Any

from progress.observability import report_severe

logger = logging.getLogger(__name__)

_REGISTRY: dict[str, Any] = {}

_BUILTIN_INTEGRATIONS: tuple[str, ...] = (
    "progress.integrations.repo",
    "progress.integrations.changelog",
    "progress.integrations.proposal",
    "progress.integrations.feed",
    "progress.integrations.v2ex",
)

_discovered: bool = False
_entry_points: tuple[importlib.metadata.EntryPoint, ...] | None = None


def register(name: str):
    """Decorator: register an integration class under ``name``."""

    def deco(cls: type) -> type:
        _REGISTRY[name] = cls
        return cls

    return deco


def _import_builtins() -> None:
    """Import each built-in integration package so ``@register`` runs.

    Failures are logged but do not abort discovery: a single broken
    integration should not prevent the rest from loading.
    """
    for dotted in _BUILTIN_INTEGRATIONS:
        try:
            importlib.import_module(dotted)
        except ImportError as e:
            logger.debug("skipping integration %s: %s", dotted, e)


def discover_integrations() -> dict[str, Any]:
    """Return ``{name: integration_class}`` for all discoverable integrations.

    Built-ins are imported on first call (so ``@register`` runs). Third-party
    integrations are layered on top via ``importlib.metadata.entry_points``.

    The entry-point scan reads every installed distribution, so a successful
    result is cached until :func:`invalidate_entry_points`; a recompose (the
    activation point of a plugin install) is what invalidates it. A failed
    scan is not cached, so the next call retries it.
    """
    global _discovered, _entry_points
    if not _discovered:
        _import_builtins()
        _discovered = True
    if _entry_points is None:
        try:
            _entry_points = tuple(importlib.metadata.entry_points(group="progress.integrations"))
        except Exception as e:
            report_severe(e)

    result = dict(_REGISTRY)
    for ep in _entry_points or ():
        if ep.name in result:
            continue
        try:
            result[ep.name] = ep.load()
        except Exception as e:
            logger.warning("failed to load integration entry-point %s: %s", ep.name, e)
            report_severe(e)
    return result


def invalidate_entry_points() -> None:
    """Drop the cached entry-point scan so the next discovery rescans ``sys.path``."""
    global _entry_points
    _entry_points = None


def reset_registry() -> None:
    """Clear the registry and discovery cache. For tests only."""
    global _discovered
    _REGISTRY.clear()
    _discovered = False
    invalidate_entry_points()


__all__ = ["discover_integrations", "invalidate_entry_points", "register", "reset_registry"]
