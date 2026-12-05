"""Context: the handle every plugin receives.

cordis's layered context resolves services, requires ``inject`` for a fiber to
read one, and carries the ``isolate``/``intercept`` scopes. The subclass adds
progress's composition vocabulary: typed service keys (``ctx.get(Definition)``),
a fail-loud root — an unresolved service raises
:class:`~progress.kernel.errors.ServiceNotFound` — ``ctx.effect(disposer)``,
scope-free catalogued events, and ``ctx.plugin``.
"""

from __future__ import annotations

from collections import ChainMap
from collections.abc import Callable, Sequence
import logging
from typing import Any, override

from cordis import (
    AsyncDisposable,
    Context as CordisContext,
    Disposable,
    EventOptions,
    Exporter,
    Impl,
    Logger,
    LoggerService as CordisLoggerService,
    Message,
    ReflectService as CordisReflectService,
    settle,
)
from cordis.service import merge_intercept

from progress.kernel.errors import DuplicateServiceError, ServiceNotFound
from progress.kernel.events import EventsService, adapted, no_core_action
from progress.kernel.fiber import Fiber
from progress.kernel.registry import RegistryService, component_of
from progress.kernel.service import service_name_of

_LEVELS = {"error": logging.ERROR, "warn": logging.WARNING, "info": logging.INFO, "debug": logging.DEBUG}


def _export(message: Message) -> None:
    """One cordis log record to stdlib logging: fiber load and disposer failures land here."""
    text = Logger.format(_BRIDGE, message)
    logging.getLogger("progress.kernel").log(_LEVELS[message.type], "%s %s", message.name, text)


_BRIDGE = Exporter(export=_export)


class LoggerService(CordisLoggerService):
    """cordis's logger, exporting to stdlib logging.

    ``exporter`` registers through the fiber directly: ``ctx.effect`` on a progress context
    takes a disposer, not the body cordis's own implementation hands it.
    """

    def __init__(self, ctx: Context) -> None:
        super().__init__(ctx)
        self.exporters[0] = _BRIDGE

    @override
    def exporter(self, exporter: Exporter) -> AsyncDisposable[None]:
        def register() -> Callable[[], bool]:
            self._sn_exporter += 1
            key = self._sn_exporter
            self.exporters[key] = exporter
            return lambda: self.exporters.pop(key, None) is not None

        return self.ctx.fiber.effect(register, "ctx.logger.exporter()")


class ReflectService(CordisReflectService):
    """cordis's service store plus the in-place value swap the L0 config reload needs."""

    def replace(self, chain: ChainMap[str, Any], name: str, value: Any) -> Impl | None:
        """Swap the value inside the existing implementation (same provider fiber).

        The provider identity is unchanged so epochs stay stable; consumers that must
        observe the new value re-run via ``fiber.update()``, not via the epoch cascade.
        """
        impl = self.store.get(chain.get(name))
        if impl is not None:
            impl.value = value
        return impl


def _service_name(ref: str | type) -> str:
    return ref if isinstance(ref, str) else service_name_of(ref)


def _resolution_detail(reflect: CordisReflectService, name: str) -> str:
    impl = reflect._get_impl(name, False)  # noqa: SLF001
    if impl is None:
        return "no provider registered in this scope"
    return f"provider fiber {impl.ctx.fiber.name} is {impl.ctx.fiber.state.name.lower()}"


class Context(CordisContext):
    """Per-fiber handle onto the kernel: cordis's context plus progress's composition API."""

    def __init__(self) -> None:
        # cordis.Context constructs its own service classes in place; the progress subclasses
        # have to be the ones built, before any fiber or mixin is derived from them.
        props: dict[str, Any] = {}
        object.__setattr__(self, "_props", ChainMap(props))
        object.__setattr__(self, "_parent", None)
        props["_isolate"] = ChainMap({})
        props["_intercept"] = ChainMap({})
        props["_root"] = self
        props["fiber"] = Fiber(self, {}, {}, None)
        props["reflect"] = ReflectService(self)
        props["registry"] = RegistryService(self)
        props["events"] = EventsService(self)
        props["logger"] = LoggerService(self)
        props["reflect"].namespace("std")
        props["fiber"]._disposables.clear()  # noqa: SLF001

    @property
    def root_fiber(self) -> Fiber:
        return self._root.fiber

    @property
    def isolate_chain(self) -> ChainMap[str, Any]:
        """The isolate scope labels in effect here, outermost layer last."""
        return self._isolate

    def _impl(self, name: str, *, active_only: bool = True) -> Impl | None:
        return self.reflect._get_impl(name, active_only)  # noqa: SLF001

    @override
    def _access(self, name: str, receiver: Any = None) -> Any:
        # cordis answers an unresolved root access with None (JS: undefined); a missing service
        # is a missing attribute here, so `hasattr` stays truthful and callers fail loud.
        if self.fiber.runtime is None:
            declared = self.reflect.props.get(name)
            if declared is None or (declared.type == "service" and self._impl(name) is None):
                raise ServiceNotFound(name, detail=_resolution_detail(self.reflect, name))
        return super()._access(name, receiver)

    def get(self, ref: str | type) -> Any:
        """Typed or literal service access; ``None`` when no active provider resolves."""
        return self.reflect.get(_service_name(ref))

    def has(self, ref: str | type) -> bool:
        return self._impl(_service_name(ref)) is not None

    def provide(self, ref: str | type, value: Any) -> Disposable[Any]:
        """Register a service as an effect of the current fiber.

        The returned handle is an async undo: it deregisters the service and notifies the
        tree to re-settle.
        """
        name = _service_name(ref)
        holder = self._impl(name, active_only=False)
        if holder is not None:
            raise DuplicateServiceError(
                f"service {name!r} is already registered at {holder.ctx.fiber.name!r}; "
                "provide is single-owner per scope"
            )
        return self.reflect.provide(name, value)

    def effect(self, disposer: Callable[[], Any]) -> AsyncDisposable[None]:
        """Register a disposer (sync or async callable) on the current fiber.

        Python adaptation of cordis's ``ctx.effect(() => disposer)`` body form: the callable is
        the disposer itself and runs at unload — the double-lambda body is a footgun Python does
        not need. The returned handle is an async undo that deregisters it and runs it.
        """
        return self.fiber.effect(lambda: disposer)

    def on(self, name: str, listener: Callable[..., Any], *, prepend: bool = False) -> Disposable[Any]:
        """Register a scope-free listener as an effect of the current fiber."""
        return self.events.on(name, adapted(name, listener), EventOptions(prepend=prepend, global_=True))

    def once(self, name: str, listener: Callable[..., Any]) -> Disposable[Any]:
        return self.events.once(name, adapted(name, listener), EventOptions(global_=True))

    async def bail(self, name: str, *args: Any) -> Any:
        """Veto alias of ``serial``: in order, stopping at the first bail value."""
        return await self.serial(name, *args)

    async def waterfall_default(self, name: str, *args: Any, default: Callable[[], Any] | None = None) -> Any:
        """Waterfall around an explicit core action; listeners always wrap it.

        A listener that never calls ``next`` vetoes the rest of the chain including the core
        action.
        """
        return await settle(self.events.waterfall(name, *args, default or no_core_action))

    def plugin(self, plugin: Any, config: Any = None, *, name: str | None = None, inject: Sequence[str] = ()) -> Fiber:
        """Mount a plugin under the current fiber as a child fiber.

        ``name`` overrides the plugin's declared name; ``inject`` adds required services on
        top of the ones it declares; ``isolate`` maps service names to the scope labels the
        plugin sees them under (a non-string label is a fresh, anonymous scope).
        """
        spec = component_of(plugin, name=name, inject=inject)
        ctx = self
        for service, label in spec.isolate.items():
            ctx = ctx.isolate(service, label if isinstance(label, str) else None)
        return ctx.registry.use(spec, config)

    def resolve_config(self, name: str, *, base: dict[str, Any] | None = None) -> dict[str, Any]:
        """Merge intercept fragments root-first over ``base`` (the weakest layer)."""
        fragments = [layer.get(name) for layer in reversed(self._intercept.maps)]
        return merge_intercept(base, *fragments)


def root_context() -> Context:
    """Create a fresh kernel tree and return its root context."""
    return Context()


__all__ = ["Context", "root_context"]
