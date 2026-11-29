# RFC: the CLI help reference is generated from the Typer app

Status: implemented

English | [中文](2026-11-30-generated-cli-help.zh.md)

## Problem

The `progress` CLI's surface — commands, arguments, options, defaults — was discoverable only by reading `src/progress/cli/main.py` and `cli/users.py` or by running `--help` against a live install. The documents that mention commands hand-quote fragments (`docs/users.md`, `docs/development.md`, the README), and no page collects the whole. Hand-maintained reference pages rot with every CLI change — the repo already runs a drift-check aggregator precisely because hand-maintained artifacts rot — and the reference was still unwritten ([#41](https://github.com/jukanntenn/progress/issues/41)).

Any generated reference must also fit the corpus rules: every document under `docs/` is a maintained English/Chinese pair under the [bilingual pairing contract](../../../../docs/i18n/README.md), and CI must reject a stale artifact through the same aggregator that guards `web/openapi.json` and the `.pot` catalog — `scripts/check_drift.py`, whose contract is non-destructive regenerate-and-diff.

## Decision

`docs/cli-help.md` and `docs/cli-help.zh.md` are generated artifacts, produced by `scripts/export_cli_help.py` and kept fresh by the drift gate.

### The generator renders each command's real --help

The script walks the command tree obtained from `typer.main.get_command(app)` — the same Typer-to-click conversion the `progress` console script performs — so commands are discovered, not enumerated: the root app, the `users` and `plugin` sub-apps, and every future group or command appear without script changes. Each node renders its real `--help` output at 80 columns with color disabled (`typer.rich_utils.MAX_WIDTH` / `COLOR_SYSTEM`, saved and restored around the render), is rstripped, and lands in a fenced `text` block under a `## <command path>` heading, parents before children. The page therefore equals the terminal byte for byte; a Typer or rich upgrade surfaces as a regeneration diff, which is the contract working as intended. Typer 0.27 vendors click (`typer._click`), so the external `click` package's classes no longer recognize Typer commands — the walk dispatches on `typer.core.TyperGroup` and types nodes as `typer._click.core.Command`.

### The pair stays inside the bilingual contract

The generator writes both sides in full: the help body is the CLI's own English output and is identical in both languages, while the title, language switcher, and intro are the only localized lines. The pairing manifest needs no `generated` entry because the generator emits the English switcher itself. After regenerating:

```bash
uv run python scripts/export_cli_help.py
hdsh pairing record docs/cli-help.md
```

### The drift gate owns freshness

`scripts/check_drift.py` gained an eighth check, `cli-help drift`: regenerate both pages into a temp directory and fail on any difference from the committed pair — the same non-destructive regenerate-and-diff contract as the other checks, run by CI and prek through the identical command. Hand-restated inventories of the checks were removed rather than updated: `docs/development.md` now points at the script's `CHECKS` list, `docs/ci-cd.md`'s stale `scripts/doc_sync.py` references were corrected to the `hdsh` gates, and root `AGENTS.md`'s command list stopped enumerating the checks. Entry links from `docs/architecture.md` (the CLI row of the components table) and `docs/users.md` (the `progress users` line) route readers to the page.

## Testing

`tests/unit/scripts/test_export_cli_help.py` pins the walk (every command reachable through nested sub-apps, parents first), determinism under a hostile environment (`FORCE_COLOR`, `COLUMNS` — still fixed width, no ANSI, no trailing whitespace), render-setting restoration, the pair structure (reciprocal switchers, identical bodies, exactly one trailing newline), and export idempotence (unchanged sides are not rewritten). The drift check was verified red against a stale pair and green after regeneration.

## Alternatives considered

**A hand-written CLI reference page.** Lost: the page would rot with every CLI change; the pairing gate can diff bytes mechanically but cannot infer that prose still matches the app.

**A third-party docs generator.** The typer-cli repository is gone from GitHub and Typer's own documentation currently ships no CLI-reference generator; any external renderer would emit its own Markdown layout rather than the terminal's `--help` output, with no knowledge of the bilingual-pair or drift-check contract.

**Structured Markdown tables per command.** Lost: a second rendering layer to maintain against Typer's evolving parameter model, with unmapped attributes silently vanishing from the page; "the page equals `--help`" is the stronger and cheaper contract.

**An English-only page excluded from pairing.** Lost: every in-scope document is a bilingual pair, and exempting one page would break corpus uniformity for near-zero savings — the body is identical anyway; only the intro is translated.

## Consequences

- CLI changes fail CI until the pair is regenerated (one export command plus one pairing record); the doc can no longer rot silently, and reviewers see CLI-surface changes as explicit doc diffs.
- The page is an exhaustive lookup reference by construction and deliberately carries no tutorial prose; how-to content stays in the cookbook and the owning guides.
- The drift-check inventory is stated only in `scripts/check_drift.py`'s `CHECKS` list, removing the hand-maintained count from every document that restated it.
- This and the database-schema generator ([#40](https://github.com/jukanntenn/progress/issues/40)) share one convention — a `scripts/export_*.py` writes both language sides, the drift aggregator diffs them — and a shared extraction waits for a third user.
