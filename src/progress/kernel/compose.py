"""Composition helpers: entries as data, boot, fail-loud activation audit.

Phase one composes in code — an ordered list of :class:`Entry` rows. Entry ids
are stable contract (phase-four patch layers target them by id), which is why
ids are assigned here rather than at serialization time.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from cordis import FiberState

from progress.kernel.context import Context, root_context
from progress.kernel.errors import BootError
from progress.kernel.fiber import Fiber


@dataclass
class Entry:
    """One composition row: an id, a plugin, its config, extra injects.

    ``config_keys`` names the top-level ``CoreConfig`` fields the plugin reads
    from ``ctx.config``, so a config reload restarts the row only when one of
    them changed. ``None`` (undeclared) means any core config change restarts
    it; ``()`` means it reads nothing and injects ``config`` for ordering only.
    """

    id: str
    plugin: Any
    config: Any = None
    inject: list[str] = field(default_factory=list)
    disabled: bool = False
    config_keys: Sequence[str] | None = None


def assert_active(fibers: Iterable[Fiber]) -> None:
    """Fail loud unless every fiber reached ACTIVE.

    The error carries per-fiber diagnostics: the state, and for a pending fiber the
    precise missing service names.
    """
    diagnostics = [fiber.diagnostics() for fiber in fibers if fiber.state != FiberState.ACTIVE]
    if diagnostics:
        raise BootError(diagnostics)


@asynccontextmanager
async def boot(entries: Iterable[Entry]) -> AsyncIterator[Context]:
    """Mount a composition, drive it to a fixed point, fail loud, yield, unwind.

    Every entry must reach ACTIVE; a FAILED or eternally PENDING fiber raises
    :class:`BootError`. Exit disposes the tree: a fiber unloads its effects in
    reverse registration order, children with their parent.
    """
    ctx = root_context()
    try:
        fibers = [
            ctx.plugin(entry.plugin, entry.config, name=entry.id, inject=entry.inject)
            for entry in entries
            if not entry.disabled
        ]
        await ctx.fiber.settle_tree()
        assert_active(fibers)
        yield ctx
    finally:
        await ctx.fiber.dispose()


__all__ = ["Entry", "assert_active", "boot"]
