"""Connection test for the ``v2ex`` section: fetch the first tracked tab page.

Goes through the run's own client (browser User-Agent, per-request GitHub
proxy), so a 403 ban signal, a proxy that cannot reach the site or a wrong
base URL surfaces while the form is still open. An empty ``base_url`` disables
the integration (zero config), so there is nothing to probe.
"""

from __future__ import annotations

from progress.config.connectivity import HTTP_OK, ConnectionContext, ConnectionTestResult, probe
from progress.integrations.v2ex.client import V2exClient
from progress.integrations.v2ex.config import V2exIntegrationConfig


async def test_connection(cfg: V2exIntegrationConfig, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Fetch the first configured tab once through the shared session."""
    if not cfg.base_url:
        return []
    tab = cfg.tabs[0]
    client = V2exClient(ctx.session, cfg.base_url, ctx.core.github.proxy or None)

    async def run() -> int:
        await client.fetch_tab(tab)
        return HTTP_OK

    return [await probe(f"V2EX · {tab}", f"{cfg.base_url.rstrip('/')}/?tab={tab}", run)]


__all__ = ["test_connection"]
