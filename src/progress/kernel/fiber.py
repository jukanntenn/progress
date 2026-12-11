"""Fiber: one plugin instance and its lifecycle.

cordis owns the lifecycle: the states (``PENDING → LOADING → ACTIVE →
``UNLOADING`` / ``DISPOSED``, with ``FAILED`` as the apply-error terminal), the
epoch fingerprint that reloads a fiber when an injected service's implementation
changes, and the effects disposed when it unloads. The subclass adds the
operations progress composes trees with — settling a subtree to a fixed point,
walking it, and the diagnostics the boot audit reports.
"""

from __future__ import annotations

import asyncio
from typing import Any, override

from cordis import Fiber as CordisFiber, FiberState

from progress.kernel.errors import InactiveEffectError


class Fiber(CordisFiber):
    @property
    def raw_config(self) -> Any:
        """The config as handed to ``plugin()`` or ``update()``, before validation."""
        return self.config

    @override
    def assert_active(self) -> None:
        if self.uid is None:
            raise InactiveEffectError(f"fiber {self.name} no longer accepts effects")

    def walk(self) -> list[Fiber]:
        """The plugin fibers mounted in this subtree, depth-first in mount order.

        The root fiber is not a plugin and has no runtime; it is the tree, not part of it.
        """
        children: dict[Fiber, list[Fiber]] = {}
        for runtime in self.ctx.registry.values():
            for fiber in runtime.fibers:
                children.setdefault(fiber.parent.fiber, []).append(fiber)
        for fibers in children.values():
            fibers.sort(key=lambda fiber: fiber.uid or 0)
        ordered = [self] if self.runtime is not None else list(children.get(self, ()))
        index = 0
        while index < len(ordered):
            ordered[index + 1 : index + 1] = children.get(ordered[index], ())
            index += 1
        return ordered

    async def settle_tree(self) -> None:
        """Wait until no fiber in this subtree is loading or unloading.

        A fiber that fails to load records its error instead of raising here; the boot
        audit reports it.
        """
        while True:
            pending = [fiber for fiber in self.walk() if fiber.inertia is not None]
            if not pending:
                return
            await asyncio.gather(*(fiber.await_() for fiber in pending), return_exceptions=True)

    def missing_injects(self) -> list[str]:
        """The injected services no active provider resolves right now."""
        for name in self.inject:
            self._check_impl(name)
        return [name for name in self.inject if name not in self._store]

    def diagnostics(self) -> str:
        """A one-line state report; pending and failed fibers say precisely why."""
        if self.state == FiberState.FAILED:
            return f"{self.name}: failed: {self._error!r}"
        if self.state == FiberState.PENDING:
            missing = ", ".join(self.missing_injects()) or "(none)"
            return f"{self.name}: pending (injects [{', '.join(self.inject)}], missing [{missing}])"
        return f"{self.name}: {self.state.name.lower()}"


__all__ = ["Fiber", "FiberState"]
