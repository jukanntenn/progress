"""Secret redaction shared by every telemetry sink (spec 04).

One helper serves the Sentry ``before_send`` hook, the structlog event dict
processor, the OTel log bridge and business-event attributes. It is recursive
over dicts, lists and tuples: the value of a secret-named key becomes
``[REDACTED]`` and ``user:password@`` credentials are stripped from URLs
wherever they appear in a string, as a whole value or inside a longer message.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import TYPE_CHECKING, Any

from sentry_sdk.scrubber import DEFAULT_DENYLIST

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

_SECRET_MARKERS = ("token", "secret", "password", "api_key", "apikey")
_SECRET_KEYS = frozenset(DEFAULT_DENYLIST) | {"webhook_url", "dsn"}
_REDACTED = "[REDACTED]"
_URL_CREDENTIALS = re.compile(r"(?<=://)[^/\s]*@")


def scrub_secrets(value: Any) -> Any:
    """Recursively redact a value (dict / list / tuple / scalar). Never raises on malformed input."""
    if isinstance(value, dict):
        return {k: _REDACTED if _is_secret_key(k) else scrub_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_secrets(item) for item in value)
    if isinstance(value, str):
        return _URL_CREDENTIALS.sub("", value)
    return value


def scrub_secrets_processor(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor form of :func:`scrub_secrets`."""
    return scrub_secrets(event_dict)


def scrub_event(event: Mapping[str, Any], _hint: Hint) -> Event:
    """Sentry ``before_send`` hook: return a redacted copy of the event."""
    return scrub_secrets(event)


def _is_secret_key(key: object) -> bool:
    lowered = key.lower() if isinstance(key, str) else ""
    return lowered in _SECRET_KEYS or any(marker in lowered for marker in _SECRET_MARKERS)


__all__ = ["scrub_event", "scrub_secrets", "scrub_secrets_processor"]
