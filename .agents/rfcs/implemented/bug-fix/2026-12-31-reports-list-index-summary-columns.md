# RFC: The reports list reads its page from an index instead of sorting every report body

Status: implemented

English | [中文](2026-12-31-reports-list-index-summary-columns.zh.md)

## Problem

`GET /api/v1/reports` averaged 3.0 s over 14 days in production (p50 2.0 s, p95 at the 10 s ceiling of the histogram) and 2.6 s on staging (p50 2.1 s, p95 4.6 s), while the detail route next to it answers in p50 0.11 s — the list alone is slow. The `reports` table held 3554 rows and 57 MB of `content` (1608 top-level reports with `repo_id IS NULL`, 43 MB of it, the largest single body 679 KB) and had no index beyond the rowid primary key. The list query, `WHERE repo_id IS NULL ORDER BY created_at DESC LIMIT 20`, was planned as `SCAN reports` plus `USE TEMP B-TREE FOR ORDER BY`: SQLite read every row to order the whole table, and because the ORM selected every column the sorter carried every report body to return twenty summaries that contain no `content` at all; the `COUNT(*)` for the same filter scanned the table a second time. Measured read-only on the production host with a warm page cache and nothing else running, the page query took 546–703 ms and the count 23 ms; under the live workload the endpoint's p50 was 2.0 s. The RSS feed's `ORDER BY created_at DESC LIMIT n` has the same shape and took 686–751 ms. It is the same class as the slow config saves: synchronous work a Celeron J3160 multiplies several times over, repeated on every visit of the reports page.

## Decision

### Two indexes on `reports`

`Report.Meta.indexes` declares `(repo_id, created_at)` and `(created_at)`; migration `0003_add_report_list_indexes` creates them. The first serves the list: `repo_id IS NULL` pins the leading column, so the index yields the top-level reports in `created_at` order, and both the count and the page are planned as `SEARCH … USING INDEX` — the count covering, the page as a walk plus twenty row lookups — with no sorter; a `report_type` filter walks the same index and keeps the plan. The second serves every "newest first" query without the `repo_id` constraint, which is the RSS feed. On the production data the page query went from 546–703 ms to under a millisecond, the count from 23 ms to under a millisecond, and the RSS query from 686–751 ms to 13 ms.

### The list fetches only what it shows

`_list_queryset` selects exactly `ReportSummary.model_fields` through `.only(…)`, so neither the sorter nor the row transfer touches `content`. The response model is the single source of truth for the columns: a field added to `ReportSummary` is fetched, and a field that is not a table column fails the list tests instead of quietly going unfetched. On its own, before any index existed, this cut the page query from 546–703 ms to 129–154 ms; the index removes the rest.

## Verification

`tests/component/test_reports.py` asserts that the list SQL's select list equals `ReportSummary.model_fields` and names no `content`; that `EXPLAIN QUERY PLAN` for the list, with and without a `report_type` filter, reports `USING INDEX` and no `TEMP B-TREE`; and that the newest-first query the RSS feed issues is planned the same way. With the migration file removed the three plan tests fail. The production numbers above come from a read-only, immutable open of the production database and from an in-memory copy of the table carrying the candidate indexes, so no index was created on the host; `scripts/migration.py drift` confirms the migration matches the model, and `docs/database.md` lists both indexes.

## Alternatives considered

**Select only the summary columns, no index.** It lost: the sorter still reads every row to order 3554 of them and the count still scans, so a page costs 130–150 ms on an idle host and grows with the table.

**A covering index with every summary column.** It lost: measured against the plain index it brought nothing — the page is already twenty row lookups — and the wider index costs writes for it.

**Cache the page in memory.** It lost: the list is slow because of what the query does, not because it is asked often (23 requests in 14 days), and a cache adds invalidation to keep correct for new reports, pagination and the type filter.

**Store a content excerpt column.** It lost: a schema change for a benefit `.only(…)` already gives — the list needs no part of `content`.

## Consequences

The reports page reads an index range and twenty rows instead of sorting 57 MB, its count reads a covering index instead of scanning, and the RSS feed reads the newest entries in index order instead of sorting the table. Reports are written a few times a day, so the two indexes cost nothing noticeable on write. The migration is applied by `init_db` at startup, a one-time build over 3554 rows on the production host. The list's p95 on the Grafana API tab is the number to compare against the 10 s recorded over the last 14 days after the deploy.
