"""Component tests pairing the verify_build Ansible module with the live /api/v1/version response it judges."""

from __future__ import annotations

from typing import Any

import pytest

from tests.unit.ansible._library import invoke, load_library_module, served


@pytest.fixture(scope="module")
def verify_build() -> Any:
    return load_library_module("verify_build")


class TestCheckBuildAgainstLiveResponse:
    async def test_accepts_the_build_the_deployed_app_reports(self, client, monkeypatch, verify_build):
        build = "v0.0.1-387-g419073d"
        monkeypatch.setenv("VERSION", build)
        body = (await client.get("/api/v1/version")).json()
        assert invoke(verify_build, served(body), url="http://host", build=build).failed is False

    async def test_rejects_a_response_from_another_build(self, client, monkeypatch, verify_build):
        monkeypatch.setenv("VERSION", "v0.0.1-387-g419073d")
        body = (await client.get("/api/v1/version")).json()
        assert invoke(verify_build, served(body), url="http://host", build="v0.0.1-380-g0000000").failed is True
