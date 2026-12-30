"""Kuma liveness push path: real localhost HTTP."""

from __future__ import annotations

from typing import Any

from aiohttp import test_utils, web

from progress.observability import scrub_secrets
from progress.runtime.scheduled_run import build_kuma_push_url, push_run_heartbeat


class _Recorder:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[dict[str, Any]] = []

    async def handle(self, request: web.Request) -> web.Response:
        self.requests.append(
            {
                "path": request.path,
                "query": dict(request.query),
            }
        )
        return web.Response(status=self.status)


async def _serve(recorder: _Recorder) -> test_utils.TestServer:
    app = web.Application()
    app.router.add_route("*", "/api/push/{key}", recorder.handle)
    return test_utils.TestServer(app)


async def test_push_alive_round_trip():
    recorder = _Recorder()
    server = await _serve(recorder)
    async with server:
        base = str(server.make_url("/api/push/test-key"))
        ok = await push_run_heartbeat(base, alive=True, message="run ok", retention=2400)
        assert ok is True
        (request,) = recorder.requests
        assert request["query"]["status"] == "up"
        assert request["query"]["msg"] == "run ok"
        assert request["query"]["ping"] == "2400"


async def test_push_down_heartbeat():
    recorder = _Recorder()
    server = await _serve(recorder)
    async with server:
        base = str(server.make_url("/api/push/test-key"))
        ok = await push_run_heartbeat(base, alive=False, message="boom", retention=60)
        assert ok is True
        (request,) = recorder.requests
        assert request["query"]["status"] == "down"


async def test_push_server_error_is_non_fatal():
    recorder = _Recorder(status=500)
    server = await _serve(recorder)
    async with server:
        base = str(server.make_url("/api/push/test-key"))
        ok = await push_run_heartbeat(base, alive=True, message="x", retention=60)
        assert ok is False  # reported as not-delivered, never raised


async def test_push_unreachable_is_non_fatal():
    ok = await push_run_heartbeat("http://127.0.0.1:1/api/push/none", alive=True, message="x", retention=60)
    assert ok is False


async def test_push_url_is_registered_for_redaction():
    recorder = _Recorder()
    server = await _serve(recorder)
    async with server:
        base = str(server.make_url("/api/push/push-token-1234"))
        origin = str(server.make_url("/")).rstrip("/")
        await push_run_heartbeat(base, alive=True, message="x", retention=60)
    assert scrub_secrets(f"GET {base}?status=up") == f"GET {origin}/api/push/[REDACTED]?status=up"
    assert scrub_secrets("push-token-1234") == "[REDACTED]"


async def test_url_builder_matches_pushed_params():
    url = build_kuma_push_url("http://k/api/push/k", alive=True, message="a b&c", retention=30)
    assert "msg=a+b%26c" in url
