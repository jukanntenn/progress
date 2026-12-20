"""Unit tests for the verify_build Ansible module, the gate proving a deployment runs the expected build."""

from __future__ import annotations

import io
from typing import Any

import pytest

from tests.unit.ansible._library import FakeAnsibleModule, invoke, load_library_module, refused, served

EXPECTED = "v0.0.1-387-g419073d"
URL = "http://host"
VERSION_URL = "http://host/api/v1/version"


@pytest.fixture(scope="module")
def verify_build() -> Any:
    return load_library_module("verify_build")


class TestCheckBuild:
    def test_matching_build_passes(self, verify_build):
        exited = invoke(verify_build, served({"build": EXPECTED}), url=URL, build=EXPECTED)
        assert exited.failed is False
        assert exited.result == {
            "changed": False,
            "msg": f"build matches: {EXPECTED}",
            "url": VERSION_URL,
            "build": EXPECTED,
        }

    def test_other_build_fails_naming_both(self, verify_build):
        exited = invoke(verify_build, served({"build": "v0.0.1-380-g0000000"}), url=URL, build=EXPECTED)
        assert exited.failed is True
        assert exited.result == {
            "msg": "build mismatch: expected v0.0.1-387-g419073d, running v0.0.1-380-g0000000",
            "url": VERSION_URL,
            "build": "v0.0.1-380-g0000000",
        }

    def test_response_without_a_build_field_reads_as_undefined(self, verify_build):
        exited = invoke(verify_build, served({"name": "progress", "version": "0.0.1"}), url=URL, build=EXPECTED)
        assert exited.failed is True
        assert exited.result["msg"] == "build mismatch: expected v0.0.1-387-g419073d, running undefined"

    def test_unreachable_version_endpoint_fails(self, verify_build):
        exited = invoke(verify_build, refused(-1, "Connection failure: refused"), url=URL, build=EXPECTED)
        assert exited.failed is True
        assert exited.result["msg"] == "version endpoint unreachable: Connection failure: refused"

    def test_error_status_fails_naming_the_status(self, verify_build):
        exited = invoke(verify_build, refused(502, "Bad Gateway"), url=URL, build=EXPECTED)
        assert exited.failed is True
        assert exited.result["msg"] == "version endpoint unreachable: HTTP 502: Bad Gateway"

    def test_non_json_body_fails(self, verify_build):
        exited = invoke(
            verify_build, (io.BytesIO(b"<html>upstream down</html>"), {"status": 200}), url=URL, build=EXPECTED
        )
        assert exited.failed is True
        assert exited.result["msg"].startswith("version endpoint returned an unusable body: ")

    def test_queries_the_version_endpoint_of_the_given_url(self, verify_build):
        invoke(verify_build, served({"build": EXPECTED}), url=URL, build=EXPECTED, timeout=3)
        assert FakeAnsibleModule.request == (VERSION_URL, 3)

    def test_timeout_defaults_to_ten_seconds(self, verify_build):
        invoke(verify_build, served({"build": EXPECTED}), url=URL, build=EXPECTED)
        assert FakeAnsibleModule.request == (VERSION_URL, 10)


class TestModuleContract:
    def test_declares_its_arguments(self, verify_build):
        invoke(verify_build, served({"build": EXPECTED}), url=URL, build=EXPECTED)
        assert FakeAnsibleModule.argument_spec == {
            "url": {"type": "str", "required": True},
            "build": {"type": "str", "required": True},
            "timeout": {"type": "int", "default": 10},
        }

    def test_supports_check_mode(self, verify_build):
        invoke(verify_build, served({"build": EXPECTED}), url=URL, build=EXPECTED)
        assert FakeAnsibleModule.supports_check_mode is True
