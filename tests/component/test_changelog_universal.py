"""Component tests for the UniversalChangelogParser.

Verifies the deterministic-first chain and the AI fallback that learns a
reusable rule:
1. learned_rule path: a persisted rule parses without calling AI and bumps
   rule_success_count.
2. AI fallback: when deterministic strategies fail, the AI agent is invoked;
   if it returns a deterministic_rule, the rule is persisted and the second
   parse skips the AI call entirely.
"""

from __future__ import annotations

import re
from unittest.mock import AsyncMock, patch

from progress.config.root import AnalysisConfig, CoreConfig
from progress.integrations.changelog.models import ChangelogTracker
from progress.integrations.changelog.parsers import ChangelogRule, ChangelogVersion
from progress.integrations.changelog.tracker import (
    ChangelogStructureAnalysis,
    UniversalChangelogParser,
)

_MD = """# Changelog

## [1.2.0] - 2026-01-01

- feature a

## [1.1.0] - 2025-12-01

- feature b
"""

_IRREGULAR_HTML = """<html><body>
<div class="version">Release 9.9.9</div>
<div class="notes">big rewrite notes</div>
</body></html>
"""


def _tracker(*, parser_type: str = "auto", learned_rule: str | None = None) -> ChangelogTracker:
    row = ChangelogTracker(name="t", url="https://x", parser_type=parser_type, enabled=True)
    # learned_rule is a tortoise Field descriptor; bypass the descriptor via __dict__.
    object.__setattr__(row, "learned_rule", learned_rule)
    row.rule_success_count = 0
    # stub the async save() so the parser's `await tracker.save()` is a no-op
    save_mock: AsyncMock = AsyncMock()
    row.save = save_mock  # type: ignore[method-assign]
    # expose the mock for assertion via attribute on the row instance
    object.__setattr__(row, "_save_mock", save_mock)
    return row


async def test_built_in_markdown_strategy_matches_without_ai() -> None:
    parser = UniversalChangelogParser(cfg=None)
    row = _tracker(parser_type="auto")
    versions = await parser.parse(_MD, "https://x", row)
    assert [v.version for v in versions] == ["1.2.0", "1.1.0"]
    assert row.learned_rule is None
    save_mock: AsyncMock = object.__getattribute__(row, "_save_mock")
    save_mock.assert_not_awaited()  # no rule learned for built-in success


async def test_learned_rule_path_skips_ai_and_increments_count() -> None:
    rule = ChangelogRule(version_selector=None, version_pattern=r"\[(?P<version>\d+\.\d+\.\d+)\]")
    row = _tracker(learned_rule=rule.model_dump_json())
    parser = UniversalChangelogParser(cfg=None)
    versions = await parser.parse(_MD, "https://x", row)
    assert [v.version for v in versions] == ["1.2.0", "1.1.0"]
    assert row.rule_success_count == 1
    save_mock = object.__getattribute__(row, "_save_mock")
    save_mock.assert_awaited()  # rule success counter persisted


async def test_ai_fallback_persists_learned_rule_and_skips_ai_second_time() -> None:
    cfg = CoreConfig(analysis=AnalysisConfig(provider="x", model="m"))
    parser = UniversalChangelogParser(cfg=cfg)

    ai_output = ChangelogStructureAnalysis(
        deterministic_rule=ChangelogRule(
            version_selector="div.version",
            version_pattern=r"Release (?P<version>\d+\.\d+\.\d+)",
            body_selector="div.notes",
        ),
        versions=[],
    )
    with patch(
        "progress.integrations.changelog.tracker.run_extraction",
        new=AsyncMock(return_value=ai_output),
    ) as run_mock:
        row = _tracker(parser_type="html_generic")
        # First parse: html_generic strategy fails (no h1-h4 with version), AI runs,
        # learns the rule, persists it.
        versions = await parser.parse(_IRREGULAR_HTML, "https://x", row)
        assert run_mock.await_count == 1
        assert versions[0].version == "9.9.9"
        assert "big rewrite notes" in versions[0].description
        assert row.learned_rule is not None
        assert row.rule_success_count == 1

        # Second parse: learned_rule path now matches → AI is NOT called again.
        row2 = _tracker(learned_rule=row.learned_rule, parser_type="html_generic")
        versions2 = await parser.parse(_IRREGULAR_HTML, "https://x", row2)
        assert run_mock.await_count == 1  # unchanged
        assert versions2[0].version == "9.9.9"
        assert row2.rule_success_count == 1


async def test_ai_unavailable_returns_empty_when_no_deterministic_path() -> None:
    # cfg=None → build_model_string returns None → AI short-circuits to empty.
    parser = UniversalChangelogParser(cfg=None)
    row = _tracker(parser_type="html_generic")
    versions = await parser.parse(_IRREGULAR_HTML, "https://x", row)
    assert versions == []


# PROGRESS-6: a server-rendered release page (zcode.z.ai/cn/changelog). The
# markdown strategy raises on it, html_generic then succeeds — the raise is a
# format probe, and every run shipped it to Bugsink as a severe error.
_RENDERED_RELEASE_HTML = """<!DOCTYPE html><html lang="cn"><head><title>ZCode 版本发布与更新</title>
<script src="/_next/static/chunks/main-app.js" async=""></script></head><body><main>
<article class="space-y-4"><h1>版本发布与更新</h1>
<h2 class="text-3xl">Release v4.2.3</h2><h2 class="group">新功能</h2><ul><li>会话操作支持撤销与重做</li></ul>
<h2 class="group">问题修复</h2><ul><li>修复 Windows 安装后文件默认打开方式被错误更改的问题</li></ul>
<h2 class="text-3xl">Release v4.2.1</h2><h2 class="group">新功能</h2><ul><li>工作流</li></ul>
</article></main></body></html>"""


class TestProbeMissesAreNotSevere:
    """A ``ChangelogParseException`` is a strategy saying "not my format": the
    chain moves on and nothing reaches Bugsink. Any other exception is a
    defect and is reported."""

    async def test_markdown_probe_miss_on_an_html_page_is_not_reported(self) -> None:
        parser = UniversalChangelogParser(cfg=None)
        with patch("progress.integrations.changelog.tracker.report_severe") as report:
            versions = await parser.parse(_RENDERED_RELEASE_HTML, "https://zcode.z.ai/cn/changelog", _tracker())
        report.assert_not_called()
        assert [v.version for v in versions] == ["4.2.3", "4.2.1"]
        assert "会话操作支持撤销与重做" in versions[0].description

    async def test_unexpected_strategy_error_is_reported(self) -> None:
        def _broken(_text: str) -> list[ChangelogVersion]:
            raise RuntimeError("parser bug")

        parser = UniversalChangelogParser(cfg=None)
        with (
            patch("progress.integrations.changelog.tracker._BUILTIN_STRATEGIES", {"html_generic": _broken}),
            patch("progress.integrations.changelog.tracker.report_severe") as report,
        ):
            versions = await parser.parse(_MD, "https://x", _tracker(parser_type="html_generic"))
        report.assert_called_once()
        assert isinstance(report.call_args.args[0], RuntimeError)
        assert versions == []

    async def test_learned_rule_that_no_longer_matches_is_not_reported(self) -> None:
        rule = ChangelogRule(version_selector="div.version", version_pattern=r"Release (?P<version>\d+)")
        parser = UniversalChangelogParser(cfg=None)
        with patch("progress.integrations.changelog.tracker.report_severe") as report:
            versions = await parser.parse(_MD, "https://x", _tracker(learned_rule=rule.model_dump_json()))
        report.assert_not_called()
        assert [v.version for v in versions] == ["1.2.0", "1.1.0"]

    async def test_corrupt_learned_rule_is_reported(self) -> None:
        parser = UniversalChangelogParser(cfg=None)
        with patch("progress.integrations.changelog.tracker.report_severe") as report:
            versions = await parser.parse(_MD, "https://x", _tracker(learned_rule="{not json"))
        report.assert_called_once()
        assert [v.version for v in versions] == ["1.2.0", "1.1.0"]

    async def test_ai_rule_that_does_not_apply_is_not_reported(self) -> None:
        cfg = CoreConfig(analysis=AnalysisConfig(provider="x", model="m"))
        parser = UniversalChangelogParser(cfg=cfg)
        ai_output = ChangelogStructureAnalysis(
            deterministic_rule=ChangelogRule(version_selector="span.nope", version_pattern=r"(?P<version>\d+)"),
            versions=[{"version": "7.7.7", "description": "from the ai"}],
        )
        with (
            patch(
                "progress.integrations.changelog.tracker.run_extraction",
                new=AsyncMock(return_value=ai_output),
            ),
            patch("progress.integrations.changelog.tracker.report_severe") as report,
        ):
            versions = await parser.parse(_MD, "https://x", _tracker(parser_type="html_generic"))
        report.assert_not_called()
        assert [(v.version, v.description) for v in versions] == [("7.7.7", "from the ai")]

    async def test_unexpected_error_applying_the_ai_rule_is_reported(self) -> None:
        cfg = CoreConfig(analysis=AnalysisConfig(provider="x", model="m"))
        parser = UniversalChangelogParser(cfg=cfg)
        ai_output = ChangelogStructureAnalysis(
            deterministic_rule=ChangelogRule(version_selector="h2", version_pattern=r"(?P<version>\d+"),
            versions=[{"version": "7.7.7", "description": "from the ai"}],
        )
        with (
            patch(
                "progress.integrations.changelog.tracker.run_extraction",
                new=AsyncMock(return_value=ai_output),
            ),
            patch("progress.integrations.changelog.tracker.report_severe") as report,
        ):
            versions = await parser.parse(_MD, "https://x", _tracker(parser_type="html_generic"))
        report.assert_called_once()
        assert isinstance(report.call_args.args[0], re.error)
        assert [(v.version, v.description) for v in versions] == [("7.7.7", "from the ai")]
