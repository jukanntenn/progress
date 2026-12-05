"""progress.kernel — progress's composition layer on the cordis kernel.

The engine is ``cordis-meta``: contexts, fibers, the service store and the
event bus. This package holds what progress adds on top — typed service keys,
the event catalog, pydantic plugin configs, composition entries with a fail-loud
boot audit, and TOML patch layers.
"""

from progress.kernel.compose import Entry, assert_active, boot
from progress.kernel.context import root_context
from progress.kernel.errors import ServiceNotFound
from progress.kernel.events import declare_event
from progress.kernel.fiber import Fiber, FiberState
from progress.kernel.service import Definition, Service

__all__ = [
    "Definition",
    "Entry",
    "Fiber",
    "FiberState",
    "Service",
    "ServiceNotFound",
    "assert_active",
    "boot",
    "declare_event",
    "root_context",
]
