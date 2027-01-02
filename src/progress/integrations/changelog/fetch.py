"""HTTP transport for changelog pages: one fetch + character-set decoding.

Separated from ``tracker.py`` so the connection test can fetch a tracker page
through the very code a run uses, without an import cycle: ``tracker`` and
``connectivity`` both depend on this module, never on each other.
"""

from __future__ import annotations

import aiohttp

from progress.errors import ExternalServiceException, ProgressException

FETCH_TIMEOUT_SECONDS: float = 300.0
FETCH_USER_AGENT: str = "progress"


async def fetch_changelog(
    session: aiohttp.ClientSession,
    url: str,
    *,
    proxy: str | None = None,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> tuple[int, str]:
    """One GET of a changelog page → ``(status, decoded text)``; raises on 4xx/5xx and network errors.

    User-Agent: ``progress``. 4xx/5xx → ``ProgressException`` / ``ExternalServiceException``;
    ``aiohttp.ClientError`` wrapped as ExternalServiceException. Character-set
    decoding is delegated to aiohttp's automatic detection with a
    mojibake-fallback chain. ``proxy`` is the tracker's own configured proxy
    URL, threaded per request (the shared session is ``trust_env=False`` and
    never proxies on its own); ``None`` fetches directly. Independent of
    ``core.github.proxy``.
    """
    headers = {"User-Agent": FETCH_USER_AGENT}
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout), headers=headers, proxy=proxy) as resp:
            if resp.status >= 500:
                raise ExternalServiceException(f"changelog fetch {url} failed: HTTP {resp.status}")
            if resp.status >= 400:
                raise ProgressException(f"changelog fetch {url} failed: HTTP {resp.status}")
            return resp.status, await _decode_response(resp)
    except aiohttp.ClientError as e:
        raise ExternalServiceException(f"changelog fetch {url} network error: {e}") from e
    except TimeoutError as e:
        raise ExternalServiceException(f"changelog fetch {url} timed out after {timeout}s") from e


async def _decode_response(resp: aiohttp.ClientResponse) -> str:
    """Decode an HTTP response body.

    Candidates are tried in order — the response's declared charset
    (``resp.charset``), then UTF-8 — and a candidate that fails to decode or
    looks like mojibake is skipped. When every candidate fails, the body is
    decoded as UTF-8 with replacement characters.
    """
    raw = await resp.read()
    if not raw:
        return ""
    candidates: list[str] = []
    if resp.charset:
        candidates.append(resp.charset)
    candidates.append("utf-8")
    for candidate in candidates:
        try:
            decoded = raw.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
        if _looks_like_mojibake(candidate, decoded):
            continue
        return decoded
    return raw.decode("utf-8", errors="replace")


def _looks_like_mojibake(charset: str, text: str) -> bool:
    """Detect mojibake on iso-8859-1 / latin-1 / windows-1252 decodes.

    Returns True when the candidate charset is one of the suspect ones AND the
    decoded text exhibits characteristic UTF-8-as-Latin-1 garbling:
    - Explicit U+FFFD replacement chars (defensive; should not occur on a
      successful decode but included for robustness).
    - A run of >= 3 consecutive bytes in the 0x80-0xFF range. UTF-8 multi-byte
      sequences decode to high-bit Latin-1 chars (lead bytes 0xC2-0xF4,
      continuation bytes 0x80-0xBF); genuine Latin-1 text rarely has 3+ such
      bytes in a row.
    """
    if charset.lower() not in {"iso-8859-1", "latin-1", "windows-1252"}:
        return False
    if "\ufffd" in text:
        return True
    consecutive_high = 0
    max_run = 0
    for ch in text:
        if ord(ch) >= 0x80:
            consecutive_high += 1
            max_run = max(max_run, consecutive_high)
        else:
            consecutive_high = 0
    return max_run >= 3


__all__ = ["FETCH_TIMEOUT_SECONDS", "FETCH_USER_AGENT", "fetch_changelog"]
