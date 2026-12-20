"""Component tests pairing scripts/check_deploy.py with the live /api/v1/version response it judges."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_deploy.py"


@pytest.fixture(scope="module")
def check_deploy():
    spec = importlib.util.spec_from_file_location("check_deploy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCheckBuildAgainstLiveResponse:
    async def test_accepts_the_build_the_deployed_app_reports(self, client, monkeypatch, check_deploy):
        build = "v0.0.1-387-g419073d"
        monkeypatch.setenv("VERSION", build)
        body = (await client.get("/api/v1/version")).json()
        with patch.object(check_deploy, "fetch_json", return_value=body):
            assert check_deploy.check_build("http://host", build, 1.0)[0] is True

    async def test_rejects_a_response_from_another_build(self, client, monkeypatch, check_deploy):
        monkeypatch.setenv("VERSION", "v0.0.1-387-g419073d")
        body = (await client.get("/api/v1/version")).json()
        with patch.object(check_deploy, "fetch_json", return_value=body):
            assert check_deploy.check_build("http://host", "v0.0.1-380-g0000000", 1.0)[0] is False
