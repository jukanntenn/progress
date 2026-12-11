"""Composition-layer errors raised on top of the cordis kernel.

``ServiceNotFound`` subclasses :class:`AttributeError` on purpose: attribute
probing (``hasattr``, ``getattr``) must resolve to a missing service without
special-casing, and the attribute worldview and the domain worldview must
agree — a missing service *is* a missing attribute.
"""

from __future__ import annotations


class ServiceNotFound(AttributeError):  # noqa: N818
    """Raised when root attribute access cannot resolve an active service."""

    def __init__(self, name: str, *, detail: str = "") -> None:
        self.service_name = name
        self.detail = detail
        super().__init__(f"service {name!r} not found" + (f": {detail}" if detail else ""))


class BootError(Exception):
    """Composition failed to activate; carries per-fiber diagnostics."""

    def __init__(self, diagnostics: list[str]) -> None:
        self.diagnostics = diagnostics
        preview = "; ".join(diagnostics[:3])
        super().__init__(f"composition failed to boot: {preview}")


class DuplicateServiceError(Exception):
    """A second provider registered the same service in one isolate scope."""


class InactiveEffectError(Exception):
    """An effect or plugin was attached to a fiber that is no longer accepting them."""


__all__ = [
    "BootError",
    "DuplicateServiceError",
    "InactiveEffectError",
    "ServiceNotFound",
]
