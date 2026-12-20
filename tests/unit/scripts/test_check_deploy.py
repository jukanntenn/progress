"""Unit tests for the build check in scripts/check_deploy.py, the gate proving a deployment runs the expected image."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_deploy.py"
EXPECTED = "v0.0.1-387-g419073d"


@pytest.fixture(scope="module")
def check_deploy():
    spec = importlib.util.spec_from_file_location("check_deploy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCheckBuild:
    def test_matching_build_passes(self, check_deploy):
        with patch.object(check_deploy, "fetch_json", return_value={"build": EXPECTED}):
            assert check_deploy.check_build("http://host", EXPECTED, 1.0) == (True, f"build matches: {EXPECTED}")

    def test_other_build_fails_naming_both(self, check_deploy):
        with patch.object(check_deploy, "fetch_json", return_value={"build": "v0.0.1-380-g0000000"}):
            assert check_deploy.check_build("http://host", EXPECTED, 1.0) == (
                False,
                "build mismatch: expected v0.0.1-387-g419073d, running v0.0.1-380-g0000000",
            )

    def test_response_without_a_build_field_reads_as_undefined(self, check_deploy):
        with patch.object(check_deploy, "fetch_json", return_value={"name": "progress", "version": "0.0.1"}):
            assert check_deploy.check_build("http://host", EXPECTED, 1.0) == (
                False,
                "build mismatch: expected v0.0.1-387-g419073d, running undefined",
            )

    def test_unreachable_version_endpoint_fails(self, check_deploy):
        with patch.object(check_deploy, "fetch_json", return_value=None):
            assert check_deploy.check_build("http://host", EXPECTED, 1.0) == (False, "version endpoint unreachable")
