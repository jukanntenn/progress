"""Connection test for the ``repo`` section: resolve every tracked target through the GitHub API.

Each enabled repository is fetched with ``GET /repos/{owner}/{repo}`` and each
enabled owner's first page of repositories is requested — the same client,
token and proxy a run uses — so a typo'd ``owner/repo``, a private repo the
token cannot see or an unreachable proxy surfaces while the form is still
open. Nothing is cloned.
"""

from __future__ import annotations

import asyncio

from progress.cli.git.github import GitHubClient, create_github_client, parse_repo_url
from progress.config.connectivity import HTTP_OK, ConnectionContext, ConnectionTestResult, probe
from progress.integrations.repo.config import OwnerItemConfig, RepoIntegrationConfig, RepoItemConfig

GITHUB_URL: str = "https://github.com"
MISSING_TOKEN_ERROR: str = "core.github.gh_token is empty; the GitHub API cannot be reached without it"


async def test_connection(cfg: RepoIntegrationConfig, ctx: ConnectionContext) -> list[ConnectionTestResult]:
    """Probe enabled repositories and owners concurrently; disabled entries are skipped."""
    repos = [item for item in cfg.repos if item.enabled]
    owners = [item for item in cfg.owners if item.enabled]
    if not repos and not owners:
        return []
    token = ctx.core.github.gh_token.get_secret_value()
    if not token:
        return [
            ConnectionTestResult(target="GitHub", url=GITHUB_URL, ok=False, elapsed_ms=0, error=MISSING_TOKEN_ERROR)
        ]
    client = await create_github_client(ctx.session, oauth_token=token, proxy=ctx.core.github.proxy or None)
    runs = [*(probe_repository(client, item) for item in repos), *(probe_owner(client, owner) for owner in owners)]
    return list(await asyncio.gather(*runs))


async def probe_repository(client: GitHubClient, item: RepoItemConfig) -> ConnectionTestResult:
    async def run() -> int:
        await client.get_repository(parse_repo_url(item.url))
        return HTTP_OK

    return await probe(item.url, f"{GITHUB_URL}/{_slug(item.url)}", run)


async def probe_owner(client: GitHubClient, owner: OwnerItemConfig) -> ConnectionTestResult:
    async def run() -> int:
        async for _repository in client.list_owner_repos(owner.name, owner_type=owner.type):
            break
        return HTTP_OK

    return await probe(f"{owner.type} {owner.name}", f"{GITHUB_URL}/{owner.name}", run)


def _slug(url: str) -> str:
    try:
        return parse_repo_url(url).slug
    except ValueError:
        return url


__all__ = ["test_connection"]
