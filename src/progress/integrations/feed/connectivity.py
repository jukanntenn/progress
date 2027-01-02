"""Connection test for the ``feed`` section: one authenticated ``me()`` against Miniflux.

An empty ``base_url`` disables the integration (zero config), so there is
nothing to probe and the section reports no targets.
"""

from __future__ import annotations

from progress.config.connectivity import HTTP_OK, ConnectionContext, ConnectionTestResult, probe
from progress.integrations.feed.client import MinifluxClient
from progress.integrations.feed.config import FeedIntegrationConfig


async def test_connection(cfg: FeedIntegrationConfig, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Prove the base URL and API key together; a wrong key is a 401, not a timeout."""
    if not cfg.base_url:
        return []
    api_key = cfg.api_key.get_secret_value()

    async def run() -> int:
        client = MinifluxClient(cfg.base_url, api_key)
        try:
            await client.me()
        finally:
            await client.close()
        return HTTP_OK

    return [await probe("Miniflux", cfg.base_url, run, secrets=(api_key,))]


__all__ = ["test_connection"]
