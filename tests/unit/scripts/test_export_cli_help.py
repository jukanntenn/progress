"""Unit tests for the CLI help exporter.

``scripts/export_cli_help.py`` generates ``docs/cli-help.md`` and its Chinese pair from the Typer app, so the CLI surface reads in one place instead of from the source or a live ``--help`` run. These tests pin what makes that page trustworthy: the walk reaches every command through nested sub-apps, the captured help stays deterministic whatever the environment holds (fixed width, no color, no trailing whitespace), both languages share one identical body with reciprocal switchers, and ``export`` rewrites only the sides whose content changed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.export_cli_help import LABELS, OUTPUTS, WIDTH, collect_help, export, render
import typer.rich_utils

PREAMBLE_LINES = 5


@pytest.fixture(scope="module")
def sections() -> tuple[tuple[str, str], ...]:
    return collect_help()


def _body(page: str) -> list[str]:
    return page.splitlines()[PREAMBLE_LINES:]


def _switcher(page: str) -> str:
    return page.splitlines()[2]


class TestCollectHelp:
    def test_walk_covers_the_whole_tree_with_parents_first(self, sections: tuple[tuple[str, str], ...]) -> None:
        paths = [path for path, _ in sections]
        assert paths[0] == "progress"
        assert "progress users create" in paths
        assert "progress plugin remove" in paths
        seen: set[str] = set()
        for path in paths:
            parent = path.rpartition(" ")[0]
            assert path == "progress" or parent in seen
            seen.add(path)

    def test_root_help_names_the_program(self, sections: tuple[tuple[str, str], ...]) -> None:
        assert dict(sections)["progress"].startswith(" Usage: progress [OPTIONS] COMMAND [ARGS]...")

    def test_help_is_plain_text_at_fixed_width(
        self,
        sections: tuple[tuple[str, str], ...],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("FORCE_COLOR", "1")
        monkeypatch.setenv("COLUMNS", "200")
        for path, help_text in collect_help():
            lines = help_text.splitlines()
            assert "\x1b" not in help_text, path
            assert all(line == line.rstrip() for line in lines), path
            assert max(map(len, lines)) <= WIDTH, path

    def test_rendering_restores_typer_render_settings(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(typer.rich_utils, "MAX_WIDTH", 120)
        monkeypatch.setattr(typer.rich_utils, "COLOR_SYSTEM", "truecolor")
        collect_help()
        assert typer.rich_utils.MAX_WIDTH == 120
        assert typer.rich_utils.COLOR_SYSTEM == "truecolor"


class TestRender:
    @pytest.mark.parametrize("lang", sorted(OUTPUTS))
    def test_page_opens_with_title_switcher_and_intro(self, sections: tuple[tuple[str, str], ...], lang: str) -> None:
        title, blank, switcher, _, intro, *_ = render(sections, lang).splitlines()
        assert title == f"# {LABELS[lang]['title']}"
        assert blank == ""
        assert switcher == LABELS[lang]["switcher"]
        assert intro == LABELS[lang]["intro"]

    def test_switchers_link_the_counterparts(self, sections: tuple[tuple[str, str], ...]) -> None:
        assert _switcher(render(sections, "en")) == f"English | [中文]({OUTPUTS['zh']})"
        assert _switcher(render(sections, "zh")) == f"[English]({OUTPUTS['en']}) | 中文"

    def test_body_is_identical_in_both_languages(self, sections: tuple[tuple[str, str], ...]) -> None:
        assert _body(render(sections, "en")) == _body(render(sections, "zh"))

    def test_every_command_gets_a_heading_and_a_text_block(self, sections: tuple[tuple[str, str], ...]) -> None:
        page = render(sections, "en")
        for path, help_text in sections:
            assert f"## `{path}`\n\n```text\n{help_text}\n```\n" in page

    @pytest.mark.parametrize("lang", sorted(OUTPUTS))
    def test_page_ends_with_exactly_one_newline(
        self,
        sections: tuple[tuple[str, str], ...],
        lang: str,
    ) -> None:
        page = render(sections, lang)
        assert page.endswith("\n")
        assert not page.endswith("\n\n")


class TestExport:
    def test_writes_both_sides_into_a_fresh_directory(self, tmp_path: Path) -> None:
        written = export(tmp_path)
        assert sorted(path.name for path in written) == sorted(OUTPUTS.values())
        sections = collect_help()
        for lang, filename in OUTPUTS.items():
            assert (tmp_path / filename).read_text(encoding="utf-8") == render(sections, lang)

    def test_unchanged_sides_are_left_alone(self, tmp_path: Path) -> None:
        export(tmp_path)
        assert export(tmp_path) == ()

    def test_only_the_stale_side_is_rewritten(self, tmp_path: Path) -> None:
        export(tmp_path)
        zh_path = tmp_path / OUTPUTS["zh"]
        zh_path.write_text(zh_path.read_text(encoding="utf-8") + "stale\n", encoding="utf-8")
        assert export(tmp_path) == (zh_path,)
