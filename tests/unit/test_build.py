"""Unit tests for docker/build.py: tag resolution, the version and clean-tree gates, the native build command, and per-tag push sequencing."""

from __future__ import annotations

from argparse import Namespace
from collections.abc import Mapping
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from docker.build import (
    DEFAULT_REGISTRY,
    DEFAULT_TAG,
    IMAGE_NAME,
    ensure_clean_tree,
    main,
    push_images,
    resolve_tags,
    resolve_version,
)
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VERSION = "v0.0.1-387-g419073d"
Result = subprocess.CompletedProcess[str]


def ok(stdout: str = "") -> Result:
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")


def fails(stderr: str = "") -> Result:
    return subprocess.CompletedProcess([], 128, stdout="", stderr=stderr)


ALL_OK = {
    ("docker", "info"): ok(),
    ("git", "describe"): ok(f"{VERSION}\n"),
    ("git", "status"): ok(),
    ("docker", "build"): ok(),
    ("docker", "push"): ok(),
}


class FakeSubprocess:
    """Stand-in for ``subprocess.run`` that answers each command by its first two words.

    A key maps to the result of every matching call. An unlisted command raises KeyError so an unexpected call fails loudly.
    """

    def __init__(self, results: Mapping[tuple[str, str], Result]) -> None:
        self.results = results
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kwargs: object) -> Result:
        self.calls.append(cmd)
        result = self.results[(cmd[0], cmd[1])]
        if kwargs.get("check") and result.returncode != 0:
            raise subprocess.CalledProcessError(result.returncode, cmd)
        return result


def _make_args(**kwargs):
    defaults = {"tags": []}
    defaults.update(kwargs)
    return Namespace(**defaults)


@pytest.fixture(autouse=True)
def _no_real_subprocess():
    with patch("subprocess.run", side_effect=AssertionError("unpatched subprocess.run")):
        yield


def run_main(argv: list[str], fake: FakeSubprocess) -> None:
    with patch.object(sys, "argv", ["build.py", *argv]), patch("subprocess.run", fake):
        main()


def commands(fake: FakeSubprocess, *prefix: str) -> list[list[str]]:
    return [cmd for cmd in fake.calls if cmd[: len(prefix)] == list(prefix)]


def build_command(fake: FakeSubprocess) -> list[str]:
    return commands(fake, "docker", "build")[0]


def tags_of(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, part in enumerate(cmd) if part == "--tag"]


class TestResolveTags:
    def test_default_tag_is_main(self):
        assert resolve_tags(_make_args()) == [DEFAULT_TAG]

    def test_user_tags_appended_after_main(self):
        assert resolve_tags(_make_args(tags=["v1.0.0"])) == ["main", "v1.0.0"]

    def test_main_always_included_even_if_user_omits(self):
        assert resolve_tags(_make_args(tags=["20260813"])) == ["main", "20260813"]

    def test_duplicates_removed(self):
        assert resolve_tags(_make_args(tags=["main", "main", "v1.0.0"])) == ["main", "v1.0.0"]


class TestResolveVersion:
    def test_returns_describe_output_verbatim(self):
        fake = FakeSubprocess({("git", "describe"): ok(f"{VERSION}\n")})
        with patch("subprocess.run", fake):
            assert resolve_version(Path("/repo")) == VERSION

    def test_runs_describe_at_the_repository_root(self):
        fake = FakeSubprocess({("git", "describe"): ok(VERSION)})
        with patch("subprocess.run", fake):
            resolve_version(Path("/repo"))
        assert fake.calls == [["git", "describe", "--tags", "--always"]]

    def test_unresolvable_version_exits_2_with_gits_own_error(self, caplog):
        fake = FakeSubprocess({("git", "describe"): fails("fatal: Not a valid object name HEAD")})
        with patch("subprocess.run", fake), pytest.raises(SystemExit) as exc_info:
            resolve_version(Path("/repo"))
        assert exc_info.value.code == 2
        assert "Failed to compute the image version string." in caplog.text
        assert "fatal: Not a valid object name HEAD" in caplog.text

    def test_empty_output_exits_2(self):
        fake = FakeSubprocess({("git", "describe"): ok()})
        with patch("subprocess.run", fake), pytest.raises(SystemExit) as exc_info:
            resolve_version(Path("/repo"))
        assert exc_info.value.code == 2


class TestEnsureCleanTree:
    def test_clean_tree_passes(self):
        fake = FakeSubprocess({("git", "status"): ok()})
        with patch("subprocess.run", fake):
            assert ensure_clean_tree(Path("/repo")) is None

    def test_lists_untracked_files_individually(self):
        fake = FakeSubprocess({("git", "status"): ok()})
        with patch("subprocess.run", fake):
            ensure_clean_tree(Path("/repo"))
        assert fake.calls == [["git", "status", "--porcelain=v1", "--untracked-files=all"]]

    def test_dirty_tree_exits_2_naming_the_files(self, caplog):
        fake = FakeSubprocess({("git", "status"): ok(" M docker/build.py\n?? notes.md\n")})
        with patch("subprocess.run", fake), pytest.raises(SystemExit) as exc_info:
            ensure_clean_tree(Path("/repo"))
        assert exc_info.value.code == 2
        assert "The working tree is not clean" in caplog.text
        assert " M docker/build.py" in caplog.text
        assert "?? notes.md" in caplog.text

    def test_status_failure_exits_2(self, caplog):
        fake = FakeSubprocess({("git", "status"): fails("fatal: dubious ownership")})
        with patch("subprocess.run", fake), pytest.raises(SystemExit) as exc_info:
            ensure_clean_tree(Path("/repo"))
        assert exc_info.value.code == 2
        assert "fatal: dubious ownership" in caplog.text


class TestBuildCommand:
    def test_local_build_tags_the_image_without_a_registry_prefix(self):
        fake = FakeSubprocess(ALL_OK)
        run_main([], fake)
        assert tags_of(build_command(fake)) == [f"{IMAGE_NAME}:{DEFAULT_TAG}"]

    def test_uses_the_native_engine_without_platform_or_output_flags(self):
        fake = FakeSubprocess(ALL_OK)
        run_main([], fake)
        cmd = build_command(fake)
        assert cmd[:2] == ["docker", "build"]
        for flag in ("buildx", "--platform", "--load", "--push", "--no-cache", "--progress"):
            assert flag not in cmd

    def test_build_arg_carries_the_version(self):
        fake = FakeSubprocess(ALL_OK)
        run_main([], fake)
        cmd = build_command(fake)
        assert cmd[cmd.index("--build-arg") + 1] == f"VERSION={VERSION}"

    def test_dockerfile_and_context_close_the_command(self):
        fake = FakeSubprocess(ALL_OK)
        run_main([], fake)
        cmd = build_command(fake)
        assert cmd[-3:] == ["-f", str(PROJECT_ROOT / "docker" / "Dockerfile"), str(PROJECT_ROOT)]

    def test_push_mode_prefixes_tags_with_the_default_registry(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--push"], fake)
        assert tags_of(build_command(fake)) == [f"{DEFAULT_REGISTRY}/{IMAGE_NAME}:{DEFAULT_TAG}"]

    def test_custom_registry_may_carry_a_namespace(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--push", "--registry", "registry.local:5000/team"], fake)
        assert tags_of(build_command(fake)) == [f"registry.local:5000/team/{IMAGE_NAME}:{DEFAULT_TAG}"]

    def test_user_tags_follow_main_deduplicated(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--tags", "v1.0.0", "main"], fake)
        assert tags_of(build_command(fake)) == [f"{IMAGE_NAME}:main", f"{IMAGE_NAME}:v1.0.0"]

    def test_no_cache_flag(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--no-cache"], fake)
        assert "--no-cache" in build_command(fake)

    def test_verbose_uses_plain_progress(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--verbose"], fake)
        cmd = build_command(fake)
        assert cmd[cmd.index("--progress") + 1] == "plain"

    @pytest.mark.parametrize("argv", [["--platform", "amd64"], ["--all-platforms"]])
    def test_platform_flags_are_rejected_before_any_subprocess(self, argv):
        fake = FakeSubprocess({})
        with pytest.raises(SystemExit) as exc_info:
            run_main(argv, fake)
        assert exc_info.value.code == 2
        assert fake.calls == []


class TestPush:
    def test_pushes_every_tag_in_order_after_the_build(self):
        fake = FakeSubprocess(ALL_OK)
        run_main(["--push", "--tags", "v1.0.0"], fake)
        pushes = commands(fake, "docker", "push")
        assert pushes == [
            ["docker", "push", f"{DEFAULT_REGISTRY}/{IMAGE_NAME}:{DEFAULT_TAG}"],
            ["docker", "push", f"{DEFAULT_REGISTRY}/{IMAGE_NAME}:v1.0.0"],
        ]
        assert fake.calls.index(build_command(fake)) < fake.calls.index(pushes[0])

    def test_local_build_pushes_nothing(self):
        fake = FakeSubprocess(ALL_OK)
        run_main([], fake)
        assert commands(fake, "docker", "push") == []

    def test_push_failure_exits_1_and_stops_at_the_failed_tag(self):
        fake = FakeSubprocess({("docker", "push"): fails("denied")})
        with patch("subprocess.run", fake), pytest.raises(SystemExit) as exc_info:
            push_images(["reg/progress:main", "reg/progress:v1.0.0", "reg/progress:v1.1.0"])
        assert exc_info.value.code == 1
        assert fake.calls == [["docker", "push", "reg/progress:main"]]

    def test_failed_push_leaves_the_build_alone(self):
        fake = FakeSubprocess({**ALL_OK, ("docker", "push"): fails("denied")})
        with pytest.raises(SystemExit) as exc_info:
            run_main(["--push"], fake)
        assert exc_info.value.code == 1
        assert len(commands(fake, "docker", "build")) == 1


class TestGates:
    def test_daemon_down_exits_2_before_touching_git(self):
        fake = FakeSubprocess({("docker", "info"): fails("Cannot connect to the Docker daemon")})
        with pytest.raises(SystemExit) as exc_info:
            run_main([], fake)
        assert exc_info.value.code == 2
        assert fake.calls == [["docker", "info"]]

    def test_version_resolves_before_the_clean_tree_check(self):
        fake = FakeSubprocess(
            {("docker", "info"): ok(), ("git", "describe"): fails("fatal: Not a valid object name HEAD")}
        )
        with pytest.raises(SystemExit) as exc_info:
            run_main([], fake)
        assert exc_info.value.code == 2
        assert fake.calls == [["docker", "info"], ["git", "describe", "--tags", "--always"]]

    def test_dirty_tree_exits_2_without_building(self):
        fake = FakeSubprocess({**ALL_OK, ("git", "status"): ok(" M docker/build.py\n")})
        with pytest.raises(SystemExit) as exc_info:
            run_main([], fake)
        assert exc_info.value.code == 2
        assert commands(fake, "docker", "build") == []

    def test_build_failure_exits_1_and_pushes_nothing(self):
        fake = FakeSubprocess({**ALL_OK, ("docker", "build"): fails("failed to solve")})
        with pytest.raises(SystemExit) as exc_info:
            run_main(["--push"], fake)
        assert exc_info.value.code == 1
        assert commands(fake, "docker", "push") == []


class TestDockerfileContract:
    def test_dockerfile_consumes_the_version_build_arg(self):
        dockerfile = (PROJECT_ROOT / "docker" / "Dockerfile").read_text()
        assert "ARG VERSION=" in dockerfile
        assert "VERSION=${VERSION}" in dockerfile
