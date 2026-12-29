# RFC: One Bugsink event per failure and none for a format probe

Status: implemented

English | [中文](2026-12-29-one-bugsink-event-per-failure.zh.md)

## Problem

The severe-exception policy exempts probes and multi-format tries: a catch that belongs to the normal business-logic chain does not call `report_severe`. Two sites broke that rule on every scheduled run.

`UniversalChangelogParser.parse` reported the `ChangelogParseException` that `parse_markdown_heading` raises on an HTML page — the probe that says "not my format" — while the next strategy, `html_generic`, went on to parse that page. Every tracker whose changelog is HTML produced one Bugsink issue per run (`PROGRESS-6`, `PROGRESS-STAGING-6`), each event carrying the whole page as a frame local: six events in three days on each deployment, close to a megabyte apiece, for a tracker that worked.

The v2ex tracker, on a forbidden tab fetch, both called `report_severe` and logged at ERROR. The logging integration captures an ERROR record as a second event, so one failure opened two issues (`PROGRESS-1`, `PROGRESS-2`) per run, and the log's "possible ban" was a guess: the response carries `Cf-Mitigated: challenge`, a Cloudflare managed challenge served to the client, with the same answer on a direct connection and through the proxy.

## Decision

A `ChangelogParseException` raised inside the parse chain is a miss, not an error. The learned rule, each built-in strategy, and the AI-proposed rule all handle it as the outcome an empty result already has: a span event and the `progress.changelog.strategy_failed` business event with reason `no_match` (`no_versions_matched` for the learned rule), then the chain moves on. An exception of any other type — a corrupt stored rule, an invalid regex, a parser defect — is still reported through `report_severe`.

A forbidden v2ex fetch is logged at WARNING like every other external failure; the exception captured by `report_severe` is the one event. `V2exClient` names the cause when the response carries `Cf-Mitigated: challenge`: the exception reads `v2ex fetch tab jobs failed: HTTP 403 (cloudflare challenge)`, so the log line and the Bugsink issue say what the headers said.

## Verification

`tests/component/test_changelog_universal.py::TestProbeMissesAreNotSevere` replays a server-rendered release page through the real chain — the markdown strategy raises, `html_generic` returns the versions, `report_severe` is never called — and pins the miss and the reported error on each of the other two rule applications: a learned rule that no longer matches against a corrupt stored rule, an AI-proposed rule that does not apply against one carrying an invalid regex. `tests/component/test_v2ex_integration.py::test_forbidden_tab_fetch_reaches_bugsink_once` serves a 403 with the Cloudflare header and asserts one captured exception, no ERROR record, and one WARNING; `tests/component/test_v2ex_client.py` pins the message with and without the header.

## Alternatives considered

**Report once after every strategy has failed.** It lost: the chain's last resort, the AI-supplied versions, is a normal outcome, and "no strategy matched" is already the `strategy_failed` business event and the `changelog.path` span attribute — the span carries the trail, Bugsink does not need it.

**Make the strategies return an empty list instead of raising.** It lost: `parse_markdown_heading` and `apply_rule` raise to tell "no structure at all" from "structure without a version", and the unit tests pin that contract; the distinction never changes what the caller does, so the caller-side reading is the smaller change.

**Keep the ERROR log and drop `report_severe` for the forbidden fetch.** It lost: a log record carries a message, the captured exception carries the response headers and locals that tell a Cloudflare challenge from an IP ban.

## Consequences

- An HTML changelog tracker no longer opens a Bugsink issue on every run; the probe trail stays in the span events and the business events.
- The external failures the policy still reports — a dead changelog URL, a removed repository, a down Miniflux — keep producing one issue per run each. That is the policy working: the triage of this Bugsink set traced each of them to a configuration or infrastructure cause.
- The renamed v2ex message opens a new issue for the forbidden fetch instead of regressing `PROGRESS-1` and `PROGRESS-2`, which stop receiving events.
