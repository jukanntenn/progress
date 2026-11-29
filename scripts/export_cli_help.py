#!/usr/bin/env python3
"""Export the CLI help reference from the Typer app.

``docs/cli-help.md`` and its Chinese pair ``docs/cli-help.zh.md`` are
generated artifacts: this script walks the Typer command tree through
``typer.main.get_command`` — the same conversion the ``progress`` entry
point performs — and renders every command's real ``--help`` output at a
fixed width under a heading, so the page shows exactly what the terminal
shows. Never edit the pair by hand; regenerate it after a CLI change:

    uv run python scripts/export_cli_help.py

``scripts/check_drift.py`` regenerates both files to a temp directory and
fails when the committed pair differs. The help text is the CLI's own
English output and identical in both languages; only the title and the
intro are localized. After regenerating, re-record the pair with
``hdsh pairing record docs/cli-help.md``.

Usage:
    uv run python scripts/export_cli_help.py [--output-dir docs]
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
import contextlib
import io
from pathlib import Path

from typer._click.core import Command
from typer.core import TyperGroup
import typer.main
import typer.rich_utils

from progress.cli.main import app

PROGRAM = "progress"
WIDTH = 80
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs"
OUTPUTS = {"en": "cli-help.md", "zh": "cli-help.zh.md"}
type SECTION = tuple[str, str]
type NODE = Command

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "title": "CLI help",
        "switcher": "English | [中文](cli-help.zh.md)",
        "intro": (
            "Every command, argument, and option of the `progress` CLI, exactly as `--help` prints it. "
            "The page is generated from the Typer app by "
            "[`scripts/export_cli_help.py`](../scripts/export_cli_help.py), "
            "so do not edit it by hand: after a CLI change, regenerate it with `uv run python scripts/export_cli_help.py`."
        ),
    },
    "zh": {
        "title": "CLI 帮助",
        "switcher": "[English](cli-help.md) | 中文",
        "intro": (
            "`progress` CLI 的每一个命令、参数与选项，与 `--help` 的输出逐字一致。"
            "本页由 [`scripts/export_cli_help.py`](../scripts/export_cli_help.py) 从 Typer 应用生成，"
            "请勿手工编辑：CLI 变更后运行 `uv run python scripts/export_cli_help.py` 重新生成。"
        ),
    },
}


def _render_help(command: NODE, path: str) -> str:
    settings = typer.rich_utils
    previous = (settings.MAX_WIDTH, settings.COLOR_SYSTEM)
    settings.MAX_WIDTH = WIDTH
    settings.COLOR_SYSTEM = None
    try:
        with (
            command.make_context(path, [], resilient_parsing=True) as ctx,
            contextlib.redirect_stdout(io.StringIO()) as buffer,
        ):
            command.get_help(ctx)
    finally:
        settings.MAX_WIDTH, settings.COLOR_SYSTEM = previous
    stripped = (line.rstrip() for line in buffer.getvalue().splitlines())
    return "\n".join(stripped).strip("\n")


def _walk(command: NODE, path: str) -> Iterator[tuple[str, NODE]]:
    yield path, command
    if isinstance(command, TyperGroup):
        with command.make_context(path, [], resilient_parsing=True) as ctx:
            for name in command.list_commands(ctx):
                subcommand = command.get_command(ctx, name)
                if subcommand is not None:
                    yield from _walk(subcommand, f"{path} {name}")


def collect_help() -> tuple[SECTION, ...]:
    """Render ``--help`` for every command in the tree, each parent ahead of its children."""
    root = typer.main.get_command(app)
    return tuple((path, _render_help(command, path)) for path, command in _walk(root, PROGRAM))


def render(sections: tuple[SECTION, ...], lang: str) -> str:
    """Render the help page for ``lang`` (``en`` or ``zh``)."""
    labels = LABELS[lang]
    lines = [f"# {labels['title']}", "", labels["switcher"], "", labels["intro"], ""]
    for path, help_text in sections:
        lines += [f"## `{path}`", "", "```text", help_text, "```", ""]
    return "\n".join(lines)


def export(output_dir: Path) -> tuple[Path, ...]:
    """Write each language version into ``output_dir`` when its content changed; return the paths written."""
    sections = collect_help()
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for lang, filename in OUTPUTS.items():
        path = output_dir / filename
        content = render(sections, lang)
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8")
            written.append(path)
    return tuple(written)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory that receives cli-help.md and cli-help.zh.md (default: docs/).",
    )
    args = parser.parse_args()
    written = export(args.output_dir)
    for path in written:
        print(f"CLI help written to {path}")
    if not written:
        print("CLI help pair is up to date.")
    else:
        print(f"Re-record the pair: hdsh pairing record {args.output_dir / OUTPUTS['en']}")


if __name__ == "__main__":
    main()
