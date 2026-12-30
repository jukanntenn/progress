"""A production breadcrumb set, replayed through the Bugsink ``before_send`` hook.

The set mirrors the ``httplib`` breadcrumbs the sentry httpx integration
recorded for one scheduled run: the markpost publishing URL, the Feishu
webhook and the Uptime Kuma push URL each carry their token in the path and
left the process whole. The secrets below are shaped like the production
ones and registered the way production registers them — ``CoreConfig`` for
the webhook and the publishing URL, ``push_run_heartbeat`` for the
environment push URL.
"""

from __future__ import annotations

import json
from typing import Any

from aiohttp import test_utils, web
import httpx
import pytest
import sentry_sdk
from sentry_sdk.integrations.httpx import HttpxIntegration

from progress.config.root import CoreConfig
from progress.observability.bugsink import init_bugsink
from progress.observability.scrub import scrub_event
from progress.runtime.scheduled_run import push_run_heartbeat

MARKPOST_KEY = "mpk-9f8e7d6c5b4a39"
FEISHU_TOKEN = "3f2a9c1e-7b4d-4e8a-9c0d-5b6f7a8e9d10"
KUMA_TOKEN = "kUWa3xP9qR7mZ2vT"
SECRET_SEGMENTS = (MARKPOST_KEY, FEISHU_TOKEN, KUMA_TOKEN)
GITHUB_RELEASES = "https://api.github.com/repos/anthropics/claude-code/111364256/releases"
MINIFLUX_ENTRIES = "https://miniflux.example.com/v1/entries"


def _http(method: str, url: str, status: int, reason: str, query: str = "", level: str | None = None) -> dict[str, Any]:
    crumb: dict[str, Any] = {
        "timestamp": "2026-12-29T14:30:28.132497Z",
        "type": "http",
        "category": "httplib",
        "data": {
            "http.method": method,
            "http.response.status_code": status,
            "reason": reason,
            "url": url,
            "http.query": query,
            "http.fragment": "",
        },
    }
    if level:
        crumb["level"] = level
    return crumb


def _log(category: str, level: str, message: str) -> dict[str, Any]:
    return {
        "timestamp": "2026-12-29T14:30:28.001447Z",
        "type": "log",
        "category": category,
        "level": level,
        "message": message,
    }


def _core_config(markpost_url: str, feishu_url: str) -> CoreConfig:
    return CoreConfig.model_validate(
        {
            "markpost": {"url": markpost_url},
            "notification": {"channels": [{"type": "feishu", "webhook_url": feishu_url}]},
        }
    )


def _http_crumbs(event: Any) -> list[dict[str, Any]]:
    return [crumb["data"] for crumb in event["breadcrumbs"]["values"] if crumb["type"] == "http"]


def _assert_no_secret_segment_survives(event: Any) -> None:
    dumped = json.dumps(event)
    for segment in SECRET_SEGMENTS:
        assert segment not in dumped


async def test_production_breadcrumb_set_leaves_with_the_secret_segments_hidden() -> None:
    markpost_url = f"https://markpost.example.com/{MARKPOST_KEY}"
    feishu_url = f"https://open.feishu.cn/open-apis/bot/v2/hook/{FEISHU_TOKEN}"
    kuma_url = f"http://127.0.0.1:1/api/push/{KUMA_TOKEN}"
    _core_config(markpost_url, feishu_url)
    await push_run_heartbeat(kuma_url, alive=True, message="scheduled run completed", retention=0)
    event: dict[str, Any] = {
        "breadcrumbs": {
            "values": [
                _log(
                    "progress.cli.reports.pipeline",
                    "info",
                    "report persisted: integration=repo report_type=repo_update",
                ),
                _http("POST", markpost_url, 502, "Bad Gateway", level="error"),
                _http("POST", markpost_url, 502, "Bad Gateway", level="error"),
                _log(
                    "progress.runtime.runner",
                    "warning",
                    f"report generation error for repo: POST {markpost_url} failed",
                ),
                _http("POST", feishu_url, 200, "OK"),
                _http("GET", kuma_url, 200, "OK", query="status=up&msg=scheduled+run+completed&ping=0"),
                _http(
                    "GET", MINIFLUX_ENTRIES, 502, "Bad Gateway", query="status=unread&order=published_at&direction=desc"
                ),
                _http("GET", "https://api.github.com/repos/miniflux/v2/releases", 200, "OK"),
                _http("GET", GITHUB_RELEASES, 200, "OK", query="page=2"),
            ]
        },
        "exception": [
            {"type": "ProgressException", "value": f"markpost upload failed: 502 Error: POST {markpost_url}"}
        ],
        "extra": {"push_url": kuma_url, "webhook": feishu_url},
    }

    out: dict[str, Any] = dict(scrub_event(event, {}))

    crumbs = _http_crumbs(out)
    assert [crumb["url"] for crumb in crumbs] == [
        "https://markpost.example.com/[REDACTED]",
        "https://markpost.example.com/[REDACTED]",
        "https://open.feishu.cn/open-apis/bot/v2/hook/[REDACTED]",
        "http://127.0.0.1:1/api/push/[REDACTED]",
        MINIFLUX_ENTRIES,
        "https://api.github.com/repos/miniflux/v2/releases",
        GITHUB_RELEASES,
    ]
    assert [crumb["http.query"] for crumb in crumbs] == [
        "",
        "",
        "",
        "status=up&msg=scheduled+run+completed&ping=0",
        "status=unread&order=published_at&direction=desc",
        "",
        "page=2",
    ]
    assert (
        out["exception"][0]["value"]
        == "markpost upload failed: 502 Error: POST https://markpost.example.com/[REDACTED]"
    )
    assert out["extra"] == {
        "push_url": "http://127.0.0.1:1/api/push/[REDACTED]",
        "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/[REDACTED]",
    }
    assert (
        out["breadcrumbs"]["values"][3]["message"]
        == "report generation error for repo: POST https://markpost.example.com/[REDACTED] failed"
    )
    _assert_no_secret_segment_survives(out)


async def test_live_httpx_breadcrumbs_leave_the_process_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []
    real_init = sentry_sdk.init

    def _init(**kwargs: Any) -> None:
        kwargs.update(
            transport=lambda envelope: captured.append(json.loads(envelope) if isinstance(envelope, str) else envelope),
            auto_enabling_integrations=False,
            default_integrations=False,
            integrations=[HttpxIntegration()],
        )
        real_init(**kwargs)

    monkeypatch.setattr(sentry_sdk, "init", _init)
    previous_client = sentry_sdk.get_client()
    init_bugsink("https://public@bugsink.example/1", "test", "0.0.0", "test")
    try:

        async def _bad_gateway(request: web.Request) -> web.Response:
            return web.Response(status=502, text="Bad Gateway")

        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", _bad_gateway)
        server = test_utils.TestServer(app)
        async with server:
            origin = str(server.make_url("/")).rstrip("/")
            markpost_url = f"{origin}/{MARKPOST_KEY}"
            feishu_url = f"{origin}/open-apis/bot/v2/hook/{FEISHU_TOKEN}"
            kuma_url = f"{origin}/api/push/{KUMA_TOKEN}"
            _core_config(markpost_url, feishu_url)
            await push_run_heartbeat(kuma_url, alive=True, message="run ok", retention=0)
            async with httpx.AsyncClient() as client:
                await client.post(markpost_url)
                await client.post(feishu_url)
                await client.get(kuma_url, params={"status": "up", "msg": "run ok"})
                await client.get(f"{origin}/repos/acme/app/releases", params={"page": "2"})
        sentry_sdk.capture_message("replay")
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(previous_client)

    (event,) = captured
    crumbs = _http_crumbs(event)
    assert [crumb["url"] for crumb in crumbs] == [
        f"{origin}/[REDACTED]",
        f"{origin}/open-apis/bot/v2/hook/[REDACTED]",
        f"{origin}/api/push/[REDACTED]",
        f"{origin}/repos/acme/app/releases",
    ]
    assert crumbs[-1]["http.query"] == "page=2"
    _assert_no_secret_segment_survives(event)
