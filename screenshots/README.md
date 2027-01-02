# Acceptance evidence — feat/changelog-reading-ux

Local browser acceptance (Playwright + Chromium, 1440×900 @2x) against the dev
servers (`uv run fastapi dev` + `pnpm dev`) with a throwaway state home. The
changelog report below was produced by the real pipeline
(`core.run()`) from a local HTML changelog page; the other reports were seeded
around it to exercise previous/next. 21/21 DOM checks passed; the official
Playwright suite (21 tests) also passed against the production container.

| # | Screenshot | Shows |
|---|---|---|
| 01 | `01-changelog-report-structure.png` | Changelog report from an HTML source: tracker h2 → `### 5.4.0` → `####` categories, nested/ordered lists, inline code, links, table, fenced code; TOC lists the tracker and the version; previous/next cards at the bottom; toolbar chevrons at the top |
| 02 | `02-report-neighbours-footer.png` | Previous/next cards with title, type badge, date and the P / N key hints |
| 03 | `03-report-top-toolbar-shortcuts.png` | Newest report: compact previous/next buttons, "No newer report" placeholder |
| 04 | `04-reports-list.png` | The list order the cards walk (newest first) |
| 05 | `05-connection-test-dialog.png` | Settings › changelog › "Test connection": one row per tracker (HTTP 200, HTTP 404, network error), elapsed time, summary banner |
| 06 | `06-core-section-toolbar.png` | Core section toolbar with "Test Notifications" and "Test connection" |
| 07 | `07-changelog-report-zh.png` | 01 in the zh-Hans UI |
| 08 | `08-connection-test-dialog-zh.png` | 05 in the zh-Hans UI |
