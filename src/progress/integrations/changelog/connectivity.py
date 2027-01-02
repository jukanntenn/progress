"""Connection test for the ``changelog`` section: one fetch per enabled tracker.

Each tracker is fetched exactly the way a run fetches it (same client
function, headers, decoding and per-tracker proxy) but once, under the probe
timeout, so a 404, a proxy that cannot reach the host or an empty page
surfaces while the form is still open.
"""

from __future__ import annotations

import asyncio

from progress.config.connectivity import ConnectionContext, ConnectionTestResult, probe
from progress.errors import ProgressException
from progress.integrations.changelog.config import ChangelogIntegrationConfig, ChangelogItemConfig
from progress.integrations.changelog.fetch import fetch_changelog


async def test_connection(cfg: ChangelogIntegrationConfig, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Probe every enabled tracker concurrently; disabled trackers are not fetched."""
    runs = [_probe_tracker(item, ctx) for item in cfg.trackers if item.enabled]
    return list(await asyncio.gather(*runs))


async def _probe_tracker(item: ChangelogItemConfig, ctx: ConnectionContext) -> ConnectionTestResult:
    async def run() -> int:
        status, text = await fetch_changelog(ctx.session, item.url, proxy=item.proxy or None)
        if not text.strip():
            raise ProgressException("response body is empty")
        return status

    return await probe(item.name, item.url, run)


__all__ = ["test_connection"]
