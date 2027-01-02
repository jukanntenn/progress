"""Secret redaction shared by every telemetry sink.

One helper serves the Sentry ``before_send`` hook, the structlog event dict
processor, the OTel log bridge and business-event attributes. It is recursive
over dicts, lists and tuples: the value of a secret-named key becomes
``[REDACTED]``, ``user:password@`` credentials are stripped from URLs
wherever they appear in a string, a credential carried inside a string
value — an ``Authorization`` header or header list, a ``Bearer`` token, a
``token=`` / ``api_key=`` style assignment — is redacted in place, and a
configured secret (:func:`register_secrets`) is hidden wherever its value
appears, the token in a URL path included.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, SecretStr
from sentry_sdk.scrubber import DEFAULT_DENYLIST

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

_SECRET_MARKERS = ("token", "secret", "password", "api_key", "apikey")
_SECRET_KEYS = frozenset(DEFAULT_DENYLIST) | {"webhook_url", "dsn"}
_REDACTED = "[REDACTED]"
_MIN_SECRET_LENGTH = 8
_known_secrets: dict[str, str] = {}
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


def register_secrets(value: Any) -> None:
    """Record every secret in ``value`` so :func:`scrub_secrets` hides it wherever it appears.

    ``value`` is a configuration tree — a Pydantic model, a mapping, a list —
    or a bare secret: a ``SecretStr``, a bare ``str`` and every string under a
    secret-named key is one. A URL is recorded twice, whole and by each
    token-like path segment on its own: a request line that repeats the URL
    with a query string keeps its origin and public path, and a bare token is
    hidden too. Values shorter than eight characters and all-asterisk masks
    are skipped — too short to be a secret, too common to hide safely.
    """
    for secret in _secret_values(value, secret=True):
        _remember(secret)


def _secret_values(value: Any, *, secret: bool) -> Iterator[str]:
    if isinstance(value, SecretStr):
        yield value.get_secret_value()
    elif isinstance(value, str):
        if secret:
            yield value
    elif isinstance(value, BaseModel):
        yield from _secret_values(value.model_dump(mode="python"), secret=False)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _secret_values(item, secret=_is_secret_key(key))
    elif isinstance(value, list | tuple | set | frozenset):
        for item in value:
            yield from _secret_values(item, secret=secret)


def _remember(secret: str) -> None:
    global _known_secrets
    for candidate in dict.fromkeys((secret, secret.strip())):
        if len(candidate) < _MIN_SECRET_LENGTH or set(candidate) == {"*"}:
            continue
        entries = {candidate: _REDACTED}
        if _SCHEME in candidate:
            entries[candidate], tokens = _hide_secret_url(candidate)
            entries.update((token, _REDACTED) for token in tokens)
        merged = {**_known_secrets, **entries}
        # Longest secret first: when one secret contains another, replacing the
        # shorter one first would leave the longer one's tail behind.
        _known_secrets = dict(sorted(merged.items(), key=lambda entry: -len(entry[0])))


def _hide_secret_url(url: str) -> tuple[str, tuple[str, ...]]:
    """The stand-in for a secret URL and the path segments that carry its token."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return _REDACTED, ()
    segments = parts.path.split("/")
    tokens = tuple(segment for segment in segments if _looks_like_token(segment))
    if tokens:
        path = "/".join(_REDACTED if _looks_like_token(segment) else segment for segment in segments)
    else:
        path = f"/{_REDACTED}" if parts.path.strip("/") else ""
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], path, "", "")), tokens


def _looks_like_token(segment: str) -> bool:
    """A path segment carries a token when it is at least eight characters long and has a digit.

    Public path words — ``open-apis``, ``releases`` — stay readable; a token
    of letters only is still hidden inside its URL by the whole-path stand-in.
    """
    return len(segment) >= _MIN_SECRET_LENGTH and any(character.isdigit() for character in segment)


def _redact_known_secrets(text: str) -> str:
    for secret, replacement in _known_secrets.items():
        if secret in text:
            text = text.replace(secret, replacement)
    return text


def scrub_secrets(value: Any) -> Any:
    """Recursively redact a value (dict / list / tuple / scalar). Never raises on malformed input."""
    if isinstance(value, dict):
        return {k: _REDACTED if _is_secret_key(k) else scrub_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub_secrets(item) for item in value)
    if isinstance(value, str):
        return _strip_credential_values(_strip_url_credentials(_redact_known_secrets(value)))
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


__all__ = ["register_secrets", "scrub_event", "scrub_secrets", "scrub_secrets_processor"]
