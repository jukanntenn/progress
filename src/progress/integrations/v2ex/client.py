"""Async HTTP client for the V2EX API.

Native aiohttp on the shared ``ClientSession`` owned by the lifespan, one
request per configured source: ``hot`` → ``/api/topics/hot.json``, ``all`` →
``/api/topics/latest.json``, any other id → ``/api/topics/show.json?node_name=``
(the ten most recently created topics of that node). Every item carries its
rendered body, so no per-topic request is made. The HTML pages sit behind a
Cloudflare managed challenge that this client cannot pass; the JSON API is the
route RSSHub's v2ex feeds take, and v2ex serves it CDN-cached (120 s) under a
limit of 600 requests per hour per IP.

Two deliberate deviations from the changelog HTTP template, both flagged with
inline comments:

- **Proxy per request.** The shared session is created with ``trust_env=False``
  and carries no proxy; only GitHub traffic is proxied today (via
  ``ProxiedGitHubAPI``). V2EX must likewise pass ``proxy=`` on each
  ``session.get`` so a user behind a proxy can still reach the site, reusing the
  project's single ``cfg.github.proxy`` setting (no new config field).
- **Real browser User-Agent.** changelog identifies as ``"progress"``; V2EX
  runs aggressive anti-bot, and honestly identifying as a bot on a public-content
  scrape invites blocking faster. RSSHub's v2ex route sets no custom UA either.

Retry policy: transient ``429``/``503`` + network/timeout errors
retry via :func:`progress.utils.http.retry_async` (pure exponential jitter,
aligned with changelog). ``403`` and other 4xx raise a NON-retried
``ProgressException`` — 403 is a rate-control/ban signal and retrying it only
worsens the ban; a Cloudflare challenge and the API's own error message are
quoted in the exception. The two-type split (``ExternalServiceException``
retried vs ``ProgressException`` not) mirrors changelog's ``_fetch_text``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from progress.errors import ExternalServiceException, ProgressException
from progress.utils.http import retry_async

logger = logging.getLogger(__name__)

V2EX_TIMEOUT: int = 30
V2EX_USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_HEADERS = {
    "User-Agent": V2EX_USER_AGENT,
    "Accept": "application/json",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

_RETRY_STATUSES: frozenset[int] = frozenset({429, 503})


class V2exClient:
    """Fetch V2EX topic lists over the shared aiohttp session."""

    def __init__(self, session: aiohttp.ClientSession, base_url: str, proxy: str | None) -> None:
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._proxy = proxy

    async def fetch_tab(self, tab: str) -> list[dict[str, Any]]:
        """Fetch one source's topic list as the API returns it (JSON items)."""
        path, params = _listing(tab)
        return await self._get_json(path, params, what=f"tab {tab}")

    async def _get_json(
        self,
        path: str,
        params: dict[str, str] | None,
        *,
        what: str,
    ) -> list[dict[str, Any]]:
        timeout = aiohttp.ClientTimeout(total=V2EX_TIMEOUT)
        url = f"{self._base_url}{path}"

        async def _do_get() -> list[dict[str, Any]]:
            try:
                async with self._session.get(
                    url, params=params, headers=_HEADERS, proxy=self._proxy, timeout=timeout
                ) as resp:
                    status = resp.status
                    if status in _RETRY_STATUSES:
                        raise ExternalServiceException(f"v2ex fetch {what} failed: HTTP {status}")
                    if status >= 400:
                        # 403/4xx are not retried: 403 is a ban/rate-control signal.
                        raise ProgressException(f"v2ex fetch {what} failed: HTTP {status}{await _error_detail(resp)}")
                    try:
                        payload = await resp.json(content_type=None)
                    except ValueError as e:
                        raise ProgressException(
                            f"v2ex fetch {what} returned a non-JSON body ({resp.content_type}){_challenge_suffix(resp)}"
                        ) from e
                    if not isinstance(payload, list):
                        raise ProgressException(f"v2ex fetch {what} returned {type(payload).__name__}, expected a list")
                    return payload
            except aiohttp.ClientError as e:
                raise ExternalServiceException(f"v2ex fetch {what} network error: {e}") from e
            except TimeoutError as e:
                raise ExternalServiceException(f"v2ex fetch {what} timed out after {V2EX_TIMEOUT}s") from e

        return await retry_async(
            _do_get,
            retry_on=(ExternalServiceException, aiohttp.ClientError, asyncio.TimeoutError),
        )


def _listing(tab: str) -> tuple[str, dict[str, str] | None]:
    """The topic-list endpoint of a source: a list id is a fixed path, a node is a query."""
    if tab == "hot":
        return "/api/topics/hot.json", None
    if tab == "all":
        return "/api/topics/latest.json", None
    return "/api/topics/show.json", {"node_name": tab}


def _challenge_suffix(resp: aiohttp.ClientResponse) -> str:
    if resp.headers.get("Cf-Mitigated", "").strip().lower() == "challenge":
        return " (cloudflare challenge)"
    return ""


async def _error_detail(resp: aiohttp.ClientResponse) -> str:
    challenge = _challenge_suffix(resp)
    try:
        payload = await resp.json(content_type=None)
    except ValueError:
        return challenge
    message = payload.get("message") if isinstance(payload, dict) else None
    return f"{challenge} ({message})" if message else challenge


__all__ = [
    "V2EX_TIMEOUT",
    "V2EX_USER_AGENT",
    "V2exClient",
]
