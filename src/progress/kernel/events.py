"""The event catalog and the progress contracts layered on cordis's event bus.

cordis leaves an event's dispatch mode to TypeScript declaration merging. The
process-wide :data:`catalog` of :class:`EventSpec` entries is the Python-side
equivalent: dispatch validates against it and fails loud on undeclared events or
mode mismatches. cordis's own ``internal/*`` events stay out of the catalog —
they are the kernel's contract, not progress's.

On top of cordis's dispatch, progress promises plugin authors three things the
kernel does not: ``await ctx.emit(...)`` and ``await next()`` inside a waterfall
listener are valid, a waterfall may omit its core action, and an emit-mode
listener's failure reaches the background error handler instead of leaking as
an unretrieved task exception.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any, override

from cordis import DispatchMode, EventsService as CordisEventsService, Hook, settle
from cordis.utils import resolved

logger = logging.getLogger("progress.kernel.events")

DISPATCH_MODES = ("emit", "parallel", "serial", "bail", "waterfall")

BackgroundErrorHandler = Callable[[str, BaseException], None]

_background_error_handler: BackgroundErrorHandler | None = None


def set_background_error_handler(handler: BackgroundErrorHandler | None) -> None:
    """Route emit-mode listener failures somewhere visible (observability)."""
    global _background_error_handler
    _background_error_handler = handler


def _report_background_error(event: str, exc: BaseException) -> None:
    if _background_error_handler is not None:
        try:
            _background_error_handler(event, exc)
        except Exception:
            logger.exception("background error handler failed for event %s", event)
    else:
        logger.exception("emit listener failed for event %s", event)  # noqa: LOG004


@dataclass(frozen=True)
class EventSpec:
    """An event name and the dispatch mode it is public contract under."""

    name: str
    mode: DispatchMode

    def __post_init__(self) -> None:
        if self.mode not in DISPATCH_MODES:
            raise ValueError(f"event {self.name!r} declares unknown mode {self.mode!r}")


catalog: dict[str, EventSpec] = {}


def declare_event(name: str, *, mode: DispatchMode, replace: bool = False) -> EventSpec:
    spec = EventSpec(name=name, mode=mode)
    if name in catalog and not replace:
        raise ValueError(f"event {name!r} is already declared")
    catalog[name] = spec
    return spec


def _check_event(name: str, mode: DispatchMode) -> None:
    spec = catalog.get(name)
    if spec is None:
        raise KeyError(
            f"event {name!r} is not declared in the catalog; declare it with declare_event() before dispatch"
        )
    aliases = {("serial", "bail"), ("bail", "serial")}
    if spec.mode != mode and (spec.mode, mode) not in aliases:
        raise TypeError(f"event {name!r} is declared {spec.mode!r} but dispatched as {mode!r}")


def adapted(event: str, listener: Callable[..., Any]) -> Callable[..., Any]:
    """A listener in the shape progress promises for its catalogued events.

    A waterfall listener may ``await next()`` (cordis hands it a bare result); an
    emit-mode listener's failure reaches the background error handler instead of leaking
    as an unretrieved task exception. Every other listener is returned unchanged.
    """

    spec = catalog.get(event)
    if spec is None:
        return listener

    if spec.mode == "emit":

        async def emit_listener(*args: Any) -> Any:
            try:
                return await settle(listener(*args))
            except Exception as exc:
                _report_background_error(event, exc)
                return None

        return emit_listener

    if spec.mode == "waterfall":

        async def waterfall_listener(*args: Any) -> Any:
            continue_ = args[-1]
            return await settle(listener(*args[:-1], lambda: settle(continue_())))

        return waterfall_listener

    return listener


def no_core_action() -> Any:
    return None


class EventsService(CordisEventsService):
    """cordis's event bus, validating every non-internal dispatch against the catalog."""

    @override
    def _resolve(self, type: DispatchMode, args: list[Any]) -> tuple[Any, list[Hook], Any]:
        this_arg, hooks, name = super()._resolve(type, args)
        if isinstance(name, str) and not name.startswith("internal/"):
            _check_event(name, type)
        return this_arg, hooks, name

    @override
    def emit(self, *args: Any) -> Any:
        """cordis's fire-and-forget emit, answering with a settled future: progress awaits
        ``ctx.emit(...)`` while cordis's own fibers call it without awaiting.
        """
        super().emit(*args)
        return resolved(None)

    @override
    def waterfall(self, *args: Any) -> Any:
        """cordis's waterfall or, when the last argument is not the core action, one that
        wraps a null core action and returns what awaits the dispatch.
        """
        if not args or not callable(args[-1]):
            return settle(super().waterfall(*args, no_core_action))
        return super().waterfall(*args)


__all__ = [
    "EventSpec",
    "EventsService",
    "adapted",
    "catalog",
    "declare_event",
    "no_core_action",
    "set_background_error_handler",
]
