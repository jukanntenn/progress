"""Component tests for the V2EX API client.

pytest-httpserver serves the JSON endpoints; ``base_url`` points at it. Covers:
- a list tab, the latest list and a node each hit their own endpoint
- 403 → ProgressException, NOT retried (ban signal); a Cloudflare challenge and
  the API's own error message are quoted
- 503 / 429 → ExternalServiceException, retried via retry_async
- a non-JSON body (a challenge page served as 200) → ProgressException
- per-request ``proxy=`` kwarg propagation (mirrors ProxiedGitHubAPI)
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from werkzeug.wrappers import Response

from progress.errors import ExternalServiceException, ProgressException
from progress.integrations.v2ex import client as v2ex_client
from progress.integrations.v2ex.client import V2EX_USER_AGENT, V2exClient

if TYPE_CHECKING:
    from pytest_httpserver import HTTPServer

JOBS_ITEMS = [
    {
        "id": 100,
        "title": "Rust backend, remote.",
        "url": "https://www.v2ex.com/t/100",
        "content": "rust",
        "content_rendered": "<p>rust body</p>",
        "replies": 0,
        "created": 1786000000,
        "last_reply_by": "",
        "member": {"username": "user_001"},
        "node": {"name": "jobs", "title": "酷工作"},
        "deleted": 0,
    }
]
JOBS_JSON = json.dumps(JOBS_ITEMS)


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


def _client(session: aiohttp.ClientSession, httpserver: HTTPServer, *, proxy: str | None = None) -> V2exClient:
    return V2exClient(session, httpserver.url_for("").rstrip("/"), proxy)


def _fast_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch retry_async to zero-delay so retry tests don't sleep."""
    real = v2ex_client.retry_async

    async def _fast(func, *args, **kwargs):
        return await real(func, *args, initial_delay=0, max_delay=0, **kwargs)

    monkeypatch.setattr(v2ex_client, "retry_async", _fast)


def _json(items: Any) -> Response:
    return Response(json.dumps(items), status=200, content_type="application/json")


class TestFetchTab:
    async def test_a_node_reads_its_topic_list(self, session: aiohttp.ClientSession, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/api/topics/show.json", query_string={"node_name": "jobs"}).respond_with_data(
            JOBS_JSON, content_type="application/json"
        )
        assert await _client(session, httpserver).fetch_tab("jobs") == JOBS_ITEMS

    async def test_hot_reads_the_hot_list(self, session: aiohttp.ClientSession, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/api/topics/hot.json").respond_with_response(_json(JOBS_ITEMS))
        assert await _client(session, httpserver).fetch_tab("hot") == JOBS_ITEMS

    async def test_all_reads_the_latest_list(self, session: aiohttp.ClientSession, httpserver: HTTPServer) -> None:
        httpserver.expect_request("/api/topics/latest.json").respond_with_response(_json(JOBS_ITEMS))
        assert await _client(session, httpserver).fetch_tab("all") == JOBS_ITEMS

    async def test_sends_browser_user_agent(self, session: aiohttp.ClientSession, httpserver: HTTPServer) -> None:
        seen: dict[str, Any] = {}

        def _handler(req):
            seen["ua"] = req.headers.get("User-Agent")
            seen["accept"] = req.headers.get("Accept")
            return _json(JOBS_ITEMS)

        httpserver.expect_request("/api/topics/hot.json").respond_with_handler(_handler)
        await _client(session, httpserver).fetch_tab("hot")
        assert seen["ua"] == V2EX_USER_AGENT
        assert seen["accept"] == "application/json"


class TestErrorHandling:
    async def test_403_raises_progress_exception_not_retried(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}

        def _handler(req):
            calls["n"] += 1

            return Response("forbidden", status=403)

        httpserver.expect_request("/api/topics/show.json").respond_with_handler(_handler)
        _fast_retry(monkeypatch)
        with pytest.raises(ProgressException) as caught:
            await _client(session, httpserver).fetch_tab("jobs")
        assert calls["n"] == 1  # 403 not retried
        assert str(caught.value) == "v2ex fetch tab jobs failed: HTTP 403"

    async def test_403_served_by_a_cloudflare_challenge_names_it(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        httpserver.expect_request("/api/topics/show.json").respond_with_data(
            "<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>",
            status=403,
            content_type="text/html; charset=UTF-8",
            headers={"Cf-Mitigated": "challenge", "Server": "cloudflare"},
        )
        _fast_retry(monkeypatch)
        with pytest.raises(ProgressException) as caught:
            await _client(session, httpserver).fetch_tab("jobs")
        assert str(caught.value) == "v2ex fetch tab jobs failed: HTTP 403 (cloudflare challenge)"

    async def test_unknown_node_quotes_the_api_message(
        self, session: aiohttp.ClientSession, httpserver: HTTPServer
    ) -> None:
        httpserver.expect_request("/api/topics/show.json").respond_with_response(
            Response(
                json.dumps({"status": "error", "message": "Object Not Found"}),
                status=404,
                content_type="application/json",
            )
        )
        with pytest.raises(ProgressException) as caught:
            await _client(session, httpserver).fetch_tab("no-such-node")
        assert str(caught.value) == "v2ex fetch tab no-such-node failed: HTTP 404 (Object Not Found)"

    async def test_challenge_page_served_as_200_is_not_retried(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}

        def _handler(req):
            calls["n"] += 1

            return Response("<!DOCTYPE html><html>Just a moment...</html>", status=200, content_type="text/html")

        httpserver.expect_request("/api/topics/hot.json").respond_with_handler(_handler)
        _fast_retry(monkeypatch)
        with pytest.raises(ProgressException) as caught:
            await _client(session, httpserver).fetch_tab("hot")
        assert calls["n"] == 1
        assert str(caught.value) == "v2ex fetch tab hot returned a non-JSON body (text/html)"

    async def test_json_error_object_is_not_a_list(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
    ) -> None:
        httpserver.expect_request("/api/topics/hot.json").respond_with_response(
            Response(
                json.dumps({"status": "error", "message": "Rate exceeded"}), status=200, content_type="application/json"
            )
        )
        with pytest.raises(ProgressException) as caught:
            await _client(session, httpserver).fetch_tab("hot")
        assert str(caught.value) == "v2ex fetch tab hot returned dict, expected a list"

    async def test_503_retried_then_raises(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}

        def _handler(req):
            calls["n"] += 1

            return Response("down", status=503)

        httpserver.expect_request("/api/topics/hot.json").respond_with_handler(_handler)
        _fast_retry(monkeypatch)
        with pytest.raises(ExternalServiceException):
            await _client(session, httpserver).fetch_tab("hot")
        assert calls["n"] > 1  # retried

    async def test_503_then_success(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}

        def _handler(req):
            calls["n"] += 1

            if calls["n"] < 3:
                return Response("down", status=503)
            return _json(JOBS_ITEMS)

        httpserver.expect_request("/api/topics/hot.json").respond_with_handler(_handler)
        _fast_retry(monkeypatch)
        items = await _client(session, httpserver).fetch_tab("hot")
        assert items == JOBS_ITEMS
        assert calls["n"] == 3

    async def test_429_retried(
        self,
        session: aiohttp.ClientSession,
        httpserver: HTTPServer,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = {"n": 0}

        def _handler(req):
            calls["n"] += 1

            return Response("rate", status=429) if calls["n"] == 1 else _json(JOBS_ITEMS)

        httpserver.expect_request("/api/topics/show.json").respond_with_handler(_handler)
        _fast_retry(monkeypatch)
        await _client(session, httpserver).fetch_tab("jobs")
        assert calls["n"] == 2


class _FakeResponse:
    def __init__(self) -> None:
        self.status = 200
        self.content_type = "application/json"
        self.headers: dict[str, str] = {}

    async def json(self, content_type=None) -> list[dict[str, Any]]:
        return []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _FakeSession:
    def __init__(self) -> None:
        self.captured: dict[str, Any] = {}

    def get(self, url, **kwargs):
        self.captured = {"url": url, **kwargs}
        return _FakeResponse()


class TestProxyPropagation:
    async def test_proxy_passed_per_request(self) -> None:
        fake = _FakeSession()
        client = V2exClient(fake, "http://example.com", "http://spy:8080")  # type: ignore[arg-type]  # ty:ignore[invalid-argument-type]
        await client.fetch_tab("jobs")
        assert fake.captured["proxy"] == "http://spy:8080"
        assert fake.captured["url"] == "http://example.com/api/topics/show.json"
        assert fake.captured["params"] == {"node_name": "jobs"}

    async def test_none_proxy_passed_through(self) -> None:
        fake = _FakeSession()
        client = V2exClient(fake, "http://example.com", None)  # type: ignore[arg-type]  # ty:ignore[invalid-argument-type]
        await client.fetch_tab("hot")
        assert fake.captured["proxy"] is None
        assert fake.captured["url"] == "http://example.com/api/topics/hot.json"
        assert fake.captured["params"] is None
