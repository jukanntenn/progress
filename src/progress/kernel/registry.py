"""Plugin components and the registry that mounts them.

A plugin is ``apply(ctx, config)`` plus three declarations — ``name``, ``inject``
(the required services) and ``Config`` (a pydantic model). It is written as a
function carrying those attributes, a mapping, or a class whose instance may
define ``start`` and ``stop``; :func:`component_of` normalizes every form into a
:class:`Component`. :class:`RegistryService` extends the cordis registry so a
mounted fiber is a progress :class:`~progress.kernel.fiber.Fiber` carrying a
:class:`PluginRuntime`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
import inspect
from typing import TYPE_CHECKING, Any, cast, override

from cordis import (
    FiberOptions,
    Inject,
    InjectSpec,
    RegistryService as CordisRegistryService,
    Runtime,
    StandardSchemaResult,
    StandardSchemaV1,
    member,
)
from pydantic import BaseModel, ValidationError

from progress.kernel.fiber import Fiber

if TYPE_CHECKING:
    from progress.kernel.context import Context


@dataclass(frozen=True)
class Component:
    """A plugin in the form the registry mounts: ``apply`` plus its declarations."""

    apply: Callable[..., Any]
    name: str
    inject: InjectSpec = field(default_factory=dict)
    isolate: Mapping[str, Any] = field(default_factory=dict)
    Config: StandardSchemaV1 | None = None
    source: Any = None


@dataclass
class PluginRuntime(Runtime):
    """A plugin as registered: cordis's ``Runtime`` plus the progress declarations.

    ``inject`` is the required services as declared when the plugin was first registered;
    ``source`` is the plugin in the form its author wrote it.
    """

    inject: dict[str, Any] = field(default_factory=dict)
    source: Any = None


def _standard_schema(model: type[BaseModel]) -> StandardSchemaV1:
    """A pydantic model as the Standard Schema cordis validates plugin configs through."""

    def validate(raw: Any) -> StandardSchemaResult:
        try:
            return {"value": model() if raw is None else model.model_validate(raw)}
        except ValidationError as exc:
            return {"issues": [{"message": error["msg"], "path": list(error["loc"])} for error in exc.errors()]}

    return {"~standard": {"version": 1, "vendor": "progress", "validate": validate}}


@cache
def _class_apply(cls: type) -> Callable[[Context, Any], Any]:
    """The ``apply`` a class plugin desugars to: construct, ``start``, register ``stop``.

    Cached per class so every mount of a class shares one component identity, which is
    what lets the registry replace all fibers of a plugin at once.
    """

    async def apply(ctx: Context, config: Any) -> None:
        instance = cls(ctx, config)
        start = getattr(instance, "start", None)
        if start is not None:
            await start()
        stop = getattr(instance, "stop", None)
        if stop is not None:
            ctx.effect(stop)

    return apply


def _merged(declared: InjectSpec | None, extra: Sequence[str]) -> dict[str, Any]:
    inject = Inject.resolve(declared)
    inject.update(dict.fromkeys(extra))
    return inject


def component_of(plugin: Any, *, name: str | None = None, inject: Sequence[str] = ()) -> Component:
    """Normalize a plugin declaration, overriding its name and adding required services."""
    if isinstance(plugin, Component):
        return replace(plugin, inject=_merged(plugin.inject, inject)) if inject else plugin
    callback = _class_apply(plugin) if inspect.isclass(plugin) else member(plugin, "apply") or plugin
    config = member(plugin, "Config")
    return Component(
        apply=callback,
        name=member(plugin, "name") or name or str(member(plugin, "__name__") or member(callback, "__name__")),
        inject=_merged(member(plugin, "inject"), inject),
        isolate=dict(member(plugin, "isolate") or {}),
        Config=_standard_schema(config) if config else None,
        source=plugin,
    )


class RegistryService(CordisRegistryService):
    """cordis's registry, mounting progress fibers that carry a :class:`PluginRuntime`."""

    @override
    def _create(self, callback: Callable[..., Any], component: Any) -> Runtime:
        spec = component_of(component)
        runtime = PluginRuntime(
            name=spec.name,
            callback=callback,
            Config=spec.Config,
            inject=Inject.resolve(spec.inject),
            source=spec.source,
        )
        self._internal[callback] = runtime
        return runtime

    @override
    def use(self, component: Any, config: Any = None, options: FiberOptions | None = None) -> Fiber:
        # cordis constructs its own Fiber here; the progress subclass adds behavior and no
        # state, so the finished fiber is re-typed instead of the construction being repeated.
        fiber = super().use(component_of(component), config, options)
        fiber.__class__ = Fiber
        return cast("Fiber", fiber)


__all__ = ["Component", "PluginRuntime", "RegistryService", "component_of"]
