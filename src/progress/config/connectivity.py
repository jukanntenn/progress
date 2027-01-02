"""Connection tests for the external services a config section points at.

The settings editor calls :func:`run_connection_test` with the section payload
as currently edited — before it is saved — so a mistyped URL, a wrong API key
or an unreachable proxy is caught while the form is still open. Each probe
does the cheapest real request the service offers (a fetch, a ``GET /user``, a
``me()``, a one-token completion) and reports ``ok`` plus the HTTP status and
elapsed time; a failure carries the error message with every configured
secret redacted.

Probes live next to the clients they exercise: core services here, and each
integration exposes ``test_connection`` on its registered class
(``progress.integrations.<name>.connectivity``). A section without a probe is
absent from :func:`connection_test_sections`, and the editor hides the button.

Notification channels are deliberately out of scope: ``POST
/api/v1/config/notifications/test`` already drives every enabled channel end
to end, and a Feishu webhook can only be verified by posting to it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import time
from typing import Any
from urllib.parse import urlparse

import aiohttp
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent

from progress.cli.ai.agent import _resolve_model, build_model_string
from progress.cli.git.github import create_github_client
from progress.cli.reports.markpost import MarkpostClient
from progress.config.root import AnalysisConfig, CoreConfig, GitHubConfig, MarkpostConfig
from progress.integrations.registry import discover_integrations
from progress.observability import scrub_secrets

#: Wall-clock budget for one probe. HTTP probes must answer well inside it;
#: the AI probe allows a model round-trip.
PROBE_TIMEOUT_SECONDS: float = 15.0
AI_PROBE_TIMEOUT_SECONDS: float = 30.0

HTTP_OK = 200
GITHUB_API_URL: str = "https://api.github.com"
AI_PROBE_PROMPT: str = "Reply with the single word: ok"


class ConnectionTestResult(BaseModel):
    """One probed endpoint's outcome.

    ``url`` never carries credentials: a secret embedded in the configured
    value (a MarkPost post key) is replaced before the probe runs.
    ``status_code`` is the HTTP status when the probe reached an HTTP
    endpoint, ``None`` for a protocol-level probe (an AI completion).
    """

    model_config = ConfigDict(extra="forbid")
    target: str
    url: str
    ok: bool
    status_code: int | None = None
    elapsed_ms: int = Field(ge=0)
    error: str | None = None


@dataclass(frozen=True)
class ConnectionContext:
    """What a probe may use: the shared HTTP session and the effective core config."""

    session: aiohttp.ClientSession
    core: CoreConfig


async def probe(
    target: str,
    url: str,
    run: Callable[[], Awaitable[int | None]],
    *,
    secrets: tuple[str, ...] = (),
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> ConnectionTestResult:
    """Run one probe under ``timeout`` and turn its outcome into a result.

    ``run`` returns the HTTP status (or ``None`` for a non-HTTP probe) on
    success and raises on failure; the exception text is what the user sees,
    with every non-empty value in ``secrets`` replaced by ``[REDACTED]``.
    """

    started = time.monotonic()
    try:
        status = await asyncio.wait_for(run(), timeout=timeout)
    except TimeoutError:
        return ConnectionTestResult(
            target=target,
            url=url,
            ok=False,
            elapsed_ms=_elapsed_ms(started),
            error=f"timed out after {timeout:g}s",
        )
    except Exception as e:
        return ConnectionTestResult(
            target=target,
            url=url,
            ok=False,
            elapsed_ms=_elapsed_ms(started),
            error=_redact(str(e) or type(e).__name__, secrets),
        )
    return ConnectionTestResult(target=target, url=url, ok=True, status_code=status, elapsed_ms=_elapsed_ms(started))


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    redacted = str(scrub_secrets(text))
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


async def run_connection_test(section: str, model: BaseModel, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Probe every external service ``section`` configures, concurrently.

    ``model`` is the section payload validated against its Pydantic model; for
    ``core`` it is the very :class:`CoreConfig` the probes read, otherwise the
    core config in ``ctx`` supplies shared credentials (the GitHub token and
    proxy). A section without a probe yields ``[]``.
    """
    if isinstance(model, CoreConfig):
        return await test_core_connection(model, ctx)
    integration_cls = discover_integrations().get(section)
    test = getattr(integration_cls, "test_connection", None)
    if test is None:
        return []
    return await test(model, ctx)


def connection_test_sections() -> list[str]:
    """Every section whose payload :func:`run_connection_test` knows how to probe."""
    return ["core", *sorted(name for name, cls in discover_integrations().items() if hasattr(cls, "test_connection"))]


async def test_core_connection(core: CoreConfig, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Probe GitHub, the AI provider and MarkPost — only the ones configured."""
    runs: list[Awaitable[ConnectionTestResult]] = []
    if core.github.gh_token.get_secret_value():
        runs.append(probe_github(core.github, ctx))
    if core.analysis.provider and core.analysis.model:
        runs.append(probe_ai(core.analysis))
    if core.markpost.enabled and core.markpost.url.get_secret_value():
        runs.append(probe_markpost(core.markpost))
    return list(await asyncio.gather(*runs))


async def probe_github(github: GitHubConfig, ctx: ConnectionContext) -> ConnectionTestResult:
    """``GET /user`` with the configured token: proves token, proxy and reachability together."""

    async def run() -> int:
        client = await create_github_client(
            ctx.session,
            oauth_token=github.gh_token.get_secret_value(),
            proxy=github.proxy or None,
        )
        await client.get_authenticated_user()
        return HTTP_OK

    return await probe("GitHub", GITHUB_API_URL, run, secrets=(github.gh_token.get_secret_value(),))


async def probe_ai(analysis: AnalysisConfig) -> ConnectionTestResult:
    """One minimal completion through the production model construction path."""
    api_key = analysis.api_key.get_secret_value()
    model_string = build_model_string(analysis)
    if model_string is None:
        raise ValueError("analysis.provider and analysis.model are both required to probe the AI provider")
    url = analysis.base_url or model_string

    async def run() -> None:
        model = _resolve_model(model_string, api_key or None, analysis.base_url or None)
        agent: Agent[Any, Any] = Agent(model=model, output_type=str)
        await agent.run(AI_PROBE_PROMPT)

    return await probe(f"AI ({model_string})", url, run, secrets=(api_key,), timeout=AI_PROBE_TIMEOUT_SECONDS)


async def probe_markpost(markpost: MarkpostConfig) -> ConnectionTestResult:
    """The SDK's ``health()`` call against the configured instance.

    The displayed URL is scheme + host only; the path is the post key.
    """
    full_url = markpost.url.get_secret_value()
    parsed = urlparse(full_url)
    display_url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""

    async def run() -> None:
        await MarkpostClient(markpost).health()

    return await probe("MarkPost", display_url, run, secrets=(full_url, parsed.path.strip("/")))


__all__ = [
    "AI_PROBE_TIMEOUT_SECONDS",
    "HTTP_OK",
    "PROBE_TIMEOUT_SECONDS",
    "ConnectionContext",
    "ConnectionTestResult",
    "connection_test_sections",
    "probe",
    "run_connection_test",
    "test_core_connection",
]
