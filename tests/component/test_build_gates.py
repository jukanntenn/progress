"""Component tests for docker/build.py's git gates against real repositories: the version string is git's describe output verbatim, and only a fully committed tree builds."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

from docker.build import ensure_clean_tree, resolve_version
import pytest

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        text=True,
        check=True,
    )


def new_repo(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-q")
    git(path, "commit", "--allow-empty", "-q", "-m", "one")
    return path


class TestResolveVersion:
    def test_untagged_commit_reports_the_abbreviated_sha(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        version = resolve_version(repo)
        assert re.fullmatch(r"[0-9a-f]{7,40}", version)
        assert git(repo, "rev-parse", "HEAD").stdout.strip().startswith(version)

    def test_tagged_commit_reports_the_tag_name(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        git(repo, "tag", "v0.1.0")
        assert resolve_version(repo) == "v0.1.0"

    def test_commit_after_a_tag_reports_tag_distance_and_sha(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        git(repo, "tag", "v0.1.0")
        git(repo, "commit", "--allow-empty", "-q", "-m", "two")
        version = resolve_version(repo)
        assert re.fullmatch(r"v0\.1\.0-1-g[0-9a-f]{7,40}", version)
        assert git(repo, "rev-parse", "HEAD").stdout.strip().startswith(version.rsplit("-g", 1)[1])

    def test_directory_outside_a_repository_exits_2(self, tmp_path, caplog):
        plain = tmp_path / "plain"
        plain.mkdir()
        assert subprocess.run(["git", "describe", "--tags", "--always"], cwd=plain, capture_output=True).returncode != 0
        with pytest.raises(SystemExit) as exc_info:
            resolve_version(plain)
        assert exc_info.value.code == 2
        assert "Failed to compute the image version string." in caplog.text

    def test_repository_without_commits_exits_2(self, tmp_path, caplog):
        empty = tmp_path / "empty"
        empty.mkdir()
        git(empty, "init", "-q")
        assert subprocess.run(["git", "describe", "--tags", "--always"], cwd=empty, capture_output=True).returncode != 0
        with pytest.raises(SystemExit) as exc_info:
            resolve_version(empty)
        assert exc_info.value.code == 2
        assert "Failed to compute the image version string." in caplog.text


class TestEnsureCleanTree:
    def test_committed_tree_passes(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        assert ensure_clean_tree(repo) is None

    def test_modified_file_refuses(self, tmp_path, caplog):
        repo = new_repo(tmp_path / "repo")
        tracked = repo / "tracked.txt"
        tracked.write_text("one")
        git(repo, "add", "tracked.txt")
        git(repo, "commit", "-q", "-m", "two")
        tracked.write_text("two")
        with pytest.raises(SystemExit) as exc_info:
            ensure_clean_tree(repo)
        assert exc_info.value.code == 2
        assert "The working tree is not clean" in caplog.text
        assert "M tracked.txt" in caplog.text

    def test_untracked_file_refuses_even_inside_an_untracked_directory(self, tmp_path, caplog):
        repo = new_repo(tmp_path / "repo")
        nested = repo / "newdir" / "sub"
        nested.mkdir(parents=True)
        (nested / "file.txt").write_text("x")
        with pytest.raises(SystemExit) as exc_info:
            ensure_clean_tree(repo)
        assert exc_info.value.code == 2
        assert "newdir/sub/file.txt" in caplog.text

    def test_ignored_file_passes(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text("scratch/\n")
        git(repo, "add", ".gitignore")
        git(repo, "commit", "-q", "-m", "two")
        scratch = repo / "scratch"
        scratch.mkdir()
        (scratch / "note.txt").write_text("x")
        assert ensure_clean_tree(repo) is None

    def test_committing_restores_the_build(self, tmp_path):
        repo = new_repo(tmp_path / "repo")
        tracked = repo / "tracked.txt"
        tracked.write_text("one")
        git(repo, "add", "tracked.txt")
        git(repo, "commit", "-q", "-m", "two")
        tracked.write_text("two")
        with pytest.raises(SystemExit):
            ensure_clean_tree(repo)
        git(repo, "add", "tracked.txt")
        git(repo, "commit", "-q", "-m", "three")
        assert ensure_clean_tree(repo) is None
