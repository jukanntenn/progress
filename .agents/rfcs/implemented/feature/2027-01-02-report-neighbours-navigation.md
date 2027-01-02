# RFC: The report detail page walks the list with previous and next

Status: implemented

English | [中文](2027-01-02-report-neighbours-navigation.zh.md)

## Problem

The report detail page was a dead end. Reading a series — the runs of the past week, several changelog reports in a row — meant returning to the list between every report to find the next one, because the page offered only "Back to reports". The list itself has no filter, so the sequence a reader arrived from was always the same one: every report, newest first, paged.

## Decision

### Neighbours ship with the detail

`GET /api/v1/reports/{report_id}` returns `previous` and `next` as `ReportSummary` rows (no content): the two reports adjacent to the requested one in list order. The list query and both neighbour queries share `LIST_ORDER = ("-created_at", "-id")`; the `id` tie-break was added to the list so that reports sharing a `created_at` — previously in whatever order SQLite returned — are ordered the same way everywhere. `previous` is the row the list shows above the report (the nearest newer one, or the same timestamp with a higher id) and `next` the row below it; either is `null` at the ends of the list.

### Reader semantics follow the list

"Previous" and "next" mean the rows above and below in the list the reader came from — the meaning the list pager already has — not older and newer. Each navigation target shows the neighbour's title, report type and timestamp, so the direction is read off the card rather than guessed.

### Cards, compact buttons and keys

A footer navigation (`ReportNeighbours`) renders one card per side with the neighbour's title, type badge, date and a key hint; a missing side becomes a disabled placeholder ("No newer report" / "No older report") so the layout is stable at the ends of the list. The toolbar gains compact previous/next buttons for the top of a long report. `useReportNavigationKeys` binds `P` and `N`: plain letters, because arrows scroll the page and `Alt+Arrow` is browser history; ignored while a text field or editable element has focus, while an IME composition is in progress, with any modifier held, and on the side that has no neighbour. The page scrolls to the top whenever the report id changes, so neither the cards nor the keys leave the reader mid-document.

## Testing

`tests/component/test_reports.py` pins the API: the newest report has no previous and its next is the older one, the oldest the reverse, every link in a listing chains to exactly the rows above and below it, and two reports with the same `created_at` are listed by id and linked the same way. `web/src/components/ReportNeighbours.test.tsx` pins the cards (hrefs, titles, types, shortcut hint, placeholder for a missing side, untitled fallback) and `web/src/hooks/useReportNavigationKeys.test.tsx` pins the keys (navigation on `P`/`N`, no-op in a textarea or on a missing side, no-op with modifiers or during composition). `web/e2e/tests/report-navigation-and-connection-test.spec.ts` drives a real browser through seeded reports: card hrefs, toolbar buttons, clicking the next card, `P`/`N` round trips and the end-of-list guard.

## Alternatives considered

**Chronological semantics — "previous" is the older report.** The reading convention of blogs, but it would contradict the list pager in the same app, whose "Previous" page holds newer reports; the dates on the cards remove the ambiguity either way, so consistency with the pager wins.

**Scope the neighbours to the same `report_type`.** Tempting for reading one integration's reports in a row, but the list has no type filter, so there is no same-type sequence the reader has seen; a scope toggle belongs with a list filter, should one land.

**A separate `GET /reports/{id}/neighbours` endpoint.** One more round-trip per navigation for two small rows that the detail request can carry for free.

**Arrow keys for the shortcuts.** They scroll the page, and `Alt+Arrow` is browser back and forward. `J`/`K` share the IME problem every letter has and read as Vim only; `P`/`N` spell the action and match Gmail's conversation navigation.

**A sticky bar so the shortcuts are always in view.** It covers content on small screens and fights the sticky header; the footer cards and the toolbar buttons put one control at each end of a long report instead.

**Treat the `id` tie-break as a separate change.** Without it the neighbours of two same-timestamp reports would disagree with the list, which is the one thing this feature promises; it is part of the same decision.

## Consequences

- List order changes only for reports that share a `created_at`, which were previously unordered.
- Neighbours are computed when the detail is fetched; a report created between two visits shifts the sequence by one, as the list does.
- The keys are global on the detail page and undiscoverable without the hint line and tooltips; they are inert in forms, so the cost of not knowing them is a click.
- Two extra range queries on `created_at` run per detail fetch — negligible at the scale of a personal tracking instance, and the response stays one request.
