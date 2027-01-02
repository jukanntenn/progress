"""Secret redaction shared by every telemetry sink.

One helper serves the Sentry ``before_send`` hook, the structlog event dict
processor, the OTel log bridge and business-event attributes. It is recursive
over dicts, lists and tuples: the value of a secret-named key becomes
``[REDACTED]``, ``user:password@`` credentials are stripped from URLs
wherever they appear in a string, and a credential carried inside a string
value — an ``Authorization`` header or header list, a ``Bearer`` token, a
``token=`` / ``api_key=`` style assignment — is redacted in place.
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
_SCHEME = "://"
_AUTHORITY_END = re.compile(r"[/\s]")
_QUOTED_SEPARATOR = r"[\"']?[ \t]*[=:][ \t]*[\"']?"
_AUTHORIZATION_VALUE_RE = re.compile(rf"(?i)(\b(?:proxy-)?authorization{_QUOTED_SEPARATOR})[^\n,;&\"']+")
_BEARER_VALUE_RE = re.compile(r"(?i)(\bbearer(?:[ \t]+|%20))[A-Za-z0-9\-._~+/=]+")
_SECRET_ASSIGNMENT_VALUE_RE = re.compile(
    rf"(?i)(\b(?:(?:access_|refresh_|id_)?token|api[_-]?key|apikey|(?:client_)?secret|pass(?:word|wd))"
    rf"{_QUOTED_SEPARATOR})[^\s,;&\"']+"
)
_CREDENTIAL_TRIGGERS = ("authorization", "bearer", "token", "api_key", "api-key", "apikey", "secret", "passw")


def _strip_url_credentials(text: str) -> str:
    r"""Strip ``user:password@`` credentials from every ``://`` URL in ``text``.

    The credentials of one URL run from after ``://`` to the last ``@`` before
    the first ``/`` or whitespace, wherever the URL sits in the string. The
    strip is a scan — ``str.find`` locates each ``://``, the ``[/\s]`` search
    ends the run, ``str.rfind`` takes the last ``@`` — and every step walks a
    disjoint span once, so the pass stays linear however the string is shaped
    and cannot raise on malformed input. A lookbehind regular expression does
    the same in one line, but its linearity rests on an argument a reader must
    reconstruct and a static analyzer cannot make.
    """
    if _SCHEME not in text:
        return text
    kept: list[str] = []
    cursor = 0
    scheme_at = text.find(_SCHEME)
    while scheme_at != -1:
        authority = scheme_at + len(_SCHEME)
        boundary = _AUTHORITY_END.search(text, authority)
        authority_end = boundary.start() if boundary else len(text)
        last_at = text.rfind("@", authority, authority_end)
        if last_at != -1:
            kept.append(text[cursor:authority])
            cursor = last_at + 1
        scheme_at = text.find(_SCHEME, scheme_at + len(_SCHEME))
    kept.append(text[cursor:])
    return "".join(kept)


def _strip_credential_values(text: str) -> str:
    """Redact credential values assigned or prefixed inside ``text``.

    Three anchored substitutions run in sequence: an ``Authorization`` /
    ``Proxy-Authorization`` header or header-list entry (its whole value,
    ``Basic abc`` included), a ``Bearer`` token in plain or percent-encoded
    form, and a ``token=`` / ``api_key=`` / ``secret=`` / ``password=``
    assignment. Every quantifier is flat, so no pass can backtrack
    quadratically, and an already redacted value is left as it is. A string
    that contains none of the trigger words skips the passes entirely — every
    log event and span attribute passes through here.
    """
    lowered = text.lower()
    if not any(trigger in lowered for trigger in _CREDENTIAL_TRIGGERS):
        return text
    text = _AUTHORIZATION_VALUE_RE.sub(r"\1[REDACTED]", text)
    text = _BEARER_VALUE_RE.sub(r"\1[REDACTED]", text)
    return _SECRET_ASSIGNMENT_VALUE_RE.sub(r"\1[REDACTED]", text)


def scrub_secrets(value: Any) -> Any:
    """Recursively redact a value (dict / list / tuple / scalar). Never raises on malformed input."""
    if isinstance(value, dict):
        return {k: _REDACTED if _is_secret_key(k) else scrub_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_secrets(item) for item in value)
    if isinstance(value, str):
        return _strip_credential_values(_strip_url_credentials(value))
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
