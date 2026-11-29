"""Component tests for the schema-doc drift check in ``scripts/check_drift.py``.

The check mirrors CI: it regenerates ``docs/database.md`` and its Chinese pair
through the real generator subprocess and diffs them against the committed
files. These tests pin both verdicts — green on the committed pair, red on a
stale English side or a failing generator.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest
from scripts import check_drift

if TYPE_CHECKING:
    from pytest import MonkeyPatch


@pytest.fixture
def docs_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "docs"


def test_committed_schema_docs_are_not_drifted() -> None:
    assert check_drift.check_database_doc_drift() == 0


def test_stale_english_side_fails_the_check(tmp_path: Path, monkeypatch: MonkeyPatch, docs_dir: Path) -> None:
    stale = (docs_dir / "database.md").read_text(encoding="utf-8").replace("`reports`", "`reports_renamed`")
    assert stale != (docs_dir / "database.md").read_text(encoding="utf-8")
    (tmp_path / "database.md").write_text(stale, encoding="utf-8")
    (tmp_path / "database.zh.md").write_text("# placeholder\n", encoding="utf-8")

    monkeypatch.setattr(check_drift, "DATABASE_DOC_DIR", tmp_path)
    assert check_drift.check_database_doc_drift() == 1


def test_generator_subprocess_failure_fails_the_check(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    failure = subprocess.CompletedProcess(args=[], returncode=3, stdout="", stderr="boom")
    monkeypatch.setattr(check_drift, "_run_captured", lambda cmd, **kw: failure)
    monkeypatch.setattr(check_drift, "DATABASE_DOC_DIR", tmp_path)
    assert check_drift.check_database_doc_drift() == 3
