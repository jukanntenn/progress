"""Component tests for ``POST /api/v1/config/{section}/test`` (connection tests).

Drives the real app in-process (``app_client``): the submitted payload is
validated exactly like a save, nothing is persisted, and each configured
external service is probed once through the client a run uses. aiohttp-based
probes (GitHub, changelog, v2ex) are mocked at the request boundary with
``aioresponses`` or ``pytest-httpserver`` (never both in one test —
``aioresponses`` would intercept the local server too); the Miniflux client
(``requests``) targets the local ``pytest-httpserver``; the AI probe gets a
pydantic-ai ``TestModel`` so no request leaves the process.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from aioresponses import aioresponses
from pydantic_ai.models.test import TestModel
import pytest

from progress.config import connectivity
from progress.db import get_config

if TYPE_CHECKING:
    from httpx import AsyncClient
    from pytest_httpserver import HTTPServer

_RATELIMIT_HEADERS = {
    "x-ratelimit-limit": "5000",
    "x-ratelimit-remaining": "4999",
    "x-ratelimit-reset": "9999999999",
}


async def _test(client: AsyncClient, section: str, data: dict[str, Any]) -> Any:
    return await client.post(f"/api/v1/config/{section}/test", json={"data": data})


class TestSchemaAdvertisesTestableSections:
    async def test_every_probed_section_is_listed_and_proposal_is_not(self, client) -> None:
        body = (await client.get("/api/v1/config/schema")).json()
        assert body["connection_test_sections"] == ["core", "changelog", "feed", "repo", "v2ex"]
        assert set(body["connection_test_sections"]) <= set(body["schemas"])


class TestChangelogSection:
    async def test_reports_each_enabled_tracker(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/ok.md").respond_with_data("## [1.0.0]\n- x")
        httpserver.expect_request("/missing.md").respond_with_data("nope", status=404)
        resp = await _test(
            client,
            "changelog",
            {
                "trackers": [
                    {"name": "Fine", "url": httpserver.url_for("/ok.md")},
                    {"name": "Gone", "url": httpserver.url_for("/missing.md")},
                    {"name": "Off", "url": httpserver.url_for("/ok.md"), "enabled": False},
                ]
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["section"] == "changelog"
        assert body["summary"] == "partial_failure"
        assert [r["target"] for r in body["results"]] == ["Fine", "Gone"]
        fine, gone = body["results"]
        assert fine["ok"] is True
        assert fine["status_code"] == 200
        assert fine["error"] is None
        assert fine["url"] == httpserver.url_for("/ok.md")
        assert gone["ok"] is False
        assert "HTTP 404" in gone["error"]

    async def test_empty_body_is_a_failure(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/empty.md").respond_with_data("   ")
        body = (
            await _test(client, "changelog", {"trackers": [{"name": "Empty", "url": httpserver.url_for("/empty.md")}]})
        ).json()
        assert body["summary"] == "partial_failure"
        assert body["results"][0]["error"] == "response body is empty"

    async def test_per_tracker_proxy_is_honoured(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/ok.md").respond_with_data("## [1.0.0]\n- x")
        proxy = httpserver.url_for("")[:-1]
        data = {"trackers": [{"name": "ViaProxy", "url": "http://changelog.invalid/ok.md", "proxy": proxy}]}
        body = (await _test(client, "changelog", data)).json()
        assert body["summary"] == "ok"
        assert body["results"][0]["status_code"] == 200

    async def test_no_trackers_means_no_targets(self, client) -> None:
        body = (await _test(client, "changelog", {"trackers": []})).json()
        assert body == {"section": "changelog", "results": [], "summary": "no_targets"}

    async def test_invalid_payload_is_422_and_nothing_is_saved(self, client) -> None:
        before = await get_config("changelog")
        resp = await _test(
            client, "changelog", {"trackers": [{"name": "Bad", "url": "https://x", "proxy": "socks5://h:1"}]}
        )
        assert resp.status_code == 422
        assert "proxy must be an http:// or https:// URL" in resp.json()["error"]["message"]
        assert await get_config("changelog") == before

    async def test_a_good_payload_is_never_persisted(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/ok.md").respond_with_data("## [1.0.0]\n- x")
        before = await get_config("changelog")
        resp = await _test(client, "changelog", {"trackers": [{"name": "Fine", "url": httpserver.url_for("/ok.md")}]})
        assert resp.status_code == 200
        assert await get_config("changelog") == before


class TestOtherSections:
    async def test_unknown_section_is_422(self, client) -> None:
        resp = await _test(client, "nope", {})
        assert resp.status_code == 422
        assert "unknown config section" in resp.json()["error"]["message"]

    async def test_section_without_a_probe_reports_no_targets(self, client) -> None:
        body = (await _test(client, "proposal", {"trackers": []})).json()
        assert body["summary"] == "no_targets"

    async def test_feed_probes_miniflux_me(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/v1/me", headers={"X-Auth-Token": "good"}).respond_with_json({"username": "alice"})
        httpserver.expect_request("/v1/me", headers={"X-Auth-Token": "bad"}).respond_with_json(
            {"error_message": "invalid credentials"}, status=401
        )
        base = httpserver.url_for("")
        good = (await _test(client, "feed", {"base_url": base, "api_key": "good", "schedule_cron": ""})).json()
        assert good["summary"] == "ok"
        assert good["results"][0]["target"] == "Miniflux"
        bad = (await _test(client, "feed", {"base_url": base, "api_key": "bad", "schedule_cron": ""})).json()
        assert bad["summary"] == "partial_failure"
        assert "invalid credentials" in bad["results"][0]["error"]
        assert bad["results"][0]["url"] == base
        assert "bad" not in bad["results"][0]["error"]

    async def test_feed_without_base_url_has_nothing_to_probe(self, client) -> None:
        body = (await _test(client, "feed", {"base_url": "", "api_key": "", "schedule_cron": ""})).json()
        assert body["summary"] == "no_targets"

    async def test_v2ex_fetches_the_first_tab(self, client, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/", query_string="tab=hot").respond_with_data(
            "<html>ok</html>", content_type="text/html"
        )
        base = httpserver.url_for("")
        data = {"base_url": base, "interest_profile": "x", "tabs": ["hot"], "max_summaries": 8}
        body = (await _test(client, "v2ex", data)).json()
        assert body["summary"] == "ok"
        assert body["results"][0]["target"] == "V2EX · hot"

    async def test_repo_resolves_each_repository_through_github(self, client) -> None:
        saved = await client.put(
            "/api/v1/config/core",
            json={"data": {"github": {"gh_token": "ghp_test", "proxy": ""}, "auth": {"enabled": False}}},
        )
        assert saved.status_code == 200
        with aioresponses() as mocked:
            mocked.get(
                "https://api.github.com/user",
                payload={"login": "octocat"},
                headers=_RATELIMIT_HEADERS,
            )
            mocked.get(
                "https://api.github.com/repos/vitejs/vite",
                payload={"full_name": "vitejs/vite", "default_branch": "main"},
                headers=_RATELIMIT_HEADERS,
            )
            mocked.get(
                "https://api.github.com/repos/nobody/gone",
                status=404,
                payload={"message": "Not Found"},
                headers=_RATELIMIT_HEADERS,
            )
            resp = await _test(
                client,
                "repo",
                {"repos": [{"url": "vitejs/vite"}, {"url": "nobody/gone"}], "owners": []},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
        assert body["summary"] == "partial_failure"
        assert [(r["target"], r["ok"]) for r in body["results"]] == [("vitejs/vite", True), ("nobody/gone", False)]
        assert body["results"][0]["url"] == "https://github.com/vitejs/vite"
        assert "404" in body["results"][1]["error"]

    async def test_repo_without_github_token_says_so(self, client) -> None:
        body = (await _test(client, "repo", {"repos": [{"url": "vitejs/vite"}], "owners": []})).json()
        assert body["summary"] == "partial_failure"
        assert body["results"][0]["target"] == "GitHub"
        assert "gh_token is empty" in body["results"][0]["error"]


class TestCoreSection:
    async def test_nothing_configured_means_no_targets(self, client) -> None:
        body = (
            await _test(
                client,
                "core",
                {
                    "github": {"gh_token": "", "proxy": ""},
                    "analysis": {"provider": "", "model": "", "api_key": "", "base_url": ""},
                    "markpost": {"enabled": False, "url": ""},
                },
            )
        ).json()
        assert body["summary"] == "no_targets"

    async def test_github_token_validated_without_leaking(self, client) -> None:
        with aioresponses() as mocked:
            mocked.get("https://api.github.com/user", payload={"login": "octocat"}, headers=_RATELIMIT_HEADERS)
            mocked.get(
                "https://api.github.com/user",
                status=401,
                payload={"message": "Bad credentials"},
                headers=_RATELIMIT_HEADERS,
            )
            good = (await _test(client, "core", {"github": {"gh_token": "ghp_good", "proxy": ""}})).json()
            bad = (await _test(client, "core", {"github": {"gh_token": "ghp_bad", "proxy": ""}})).json()
        assert len(good["results"]) == 1
        assert good["results"][0]["ok"] is True
        assert good["results"][0]["target"] == "GitHub"
        assert good["results"][0]["url"] == "https://api.github.com"
        assert bad["summary"] == "partial_failure"
        assert "401" in bad["results"][0]["error"]
        assert "ghp_bad" not in bad["results"][0]["error"]

    async def test_ai_probe_runs_one_completion(self, client, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            connectivity, "_resolve_model", lambda *_args, **_kwargs: TestModel(custom_output_text="ok")
        )
        analysis = {"provider": "test", "model": "probe", "api_key": "sk-test", "base_url": ""}
        body = (await _test(client, "core", {"github": {"gh_token": "", "proxy": ""}, "analysis": analysis})).json()
        assert body["summary"] == "ok"
        (result,) = body["results"]
        assert result["target"] == "AI (test:probe)"
        assert result["status_code"] is None
        assert result["ok"] is True

    async def test_ai_probe_failure_redacts_the_api_key(self, client, monkeypatch: pytest.MonkeyPatch) -> None:
        class ExplodingAgent:
            def __init__(self, *, model: Any, output_type: Any) -> None:
                pass

            async def run(self, prompt: str) -> Any:
                raise RuntimeError("Incorrect API key provided: sk-leaky-key")

        monkeypatch.setattr(connectivity, "_resolve_model", lambda *_args, **_kwargs: object())
        monkeypatch.setattr(connectivity, "Agent", ExplodingAgent)
        analysis = {"provider": "openai", "model": "gpt", "api_key": "sk-leaky-key", "base_url": ""}
        body = (await _test(client, "core", {"github": {"gh_token": "", "proxy": ""}, "analysis": analysis})).json()
        (result,) = body["results"]
        assert result["ok"] is False
        assert result["error"] == "Incorrect API key provided: [REDACTED]"

    async def test_markpost_health_uses_the_sdk_client_and_hides_the_post_key(
        self, client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Any] = []

        class FakeAsyncMarkpost:
            def __init__(self, base_url: str, *, post_key: str | None = None) -> None:
                calls.append((base_url, post_key))

            async def __aenter__(self) -> Self:
                return self

            async def __aexit__(self, *_exc: object) -> None:
                return None

            async def health(self) -> str:
                return "ok"

        monkeypatch.setattr("progress.cli.reports.markpost.AsyncMarkpost", FakeAsyncMarkpost)
        markpost = {"enabled": True, "url": "https://markpost.example/secret-post-key", "max_batch_size": 1}
        body = (await _test(client, "core", {"github": {"gh_token": "", "proxy": ""}, "markpost": markpost})).json()
        assert calls == [("https://markpost.example", "secret-post-key")]
        (result,) = body["results"]
        assert result["ok"] is True
        assert result["url"] == "https://markpost.example"
        assert "secret-post-key" not in result["url"]

    async def test_invalid_core_payload_is_422(self, client) -> None:
        resp = await _test(client, "core", {"timezone": "Mars/Olympus_Mons"})
        assert resp.status_code == 422
        assert "Invalid timezone" in resp.json()["error"]["message"]
