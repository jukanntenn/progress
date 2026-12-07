# RFC: Grafana assets are owned, verified, and pushed from this repository

Status: implemented

English | [中文](2026-12-06-grafana-assets-in-repo.zh.md)

## Problem

Progress's Grafana assets — four dashboards, twelve alert rules, and a contact point — were hand-off material on the observability NAS, outside every gate of this repository. Auditing them against Grafana 13.2.1's source and documentation showed what ungated configuration accumulates: panels queried series the application never emits, one alert ran a logs query against the metrics datasource, and most rules watched lazily created failure counters, whose absence means "healthy" and "never ran" alike. Staging's unstable pipelines paged continuously, one rule sat paused on a misdiagnosis, and each exported rule carried about forty lines of defaults, which made the files long, hard to read, and risky to edit.

The platform narrows what a fix can look like. Grafana's file provisioning has no dry run and reads every tenant's files in one pass: one malformed file logs `Failed to provision alerting` and stops Grafana at startup for all tenants, and the decoder (`pkg/services/provisioning/values/values.go`) drops unknown keys without a word. A tenant cannot hot-reload either — the reload endpoint is granted only to Grafana's server-admin role (`pkg/api/accesscontrol.go`), which no service-account token holds — so a tenant's alerting change applies at the next Grafana restart.

## Decision

The provisioning tree is the source of truth, in `devops/ansible/files/grafana/provisioning/`; `scripts/check_grafana_provisioning.py` proves it loads, and `devops/ansible/grafana.yml` pushes it.

### The tree holds only what this project owns

Four dashboards under one file provider, eight alert rules in two groups, and one email contact point. Every uid and name starts with `progress-`, because the shared org has no other isolation between tenants, and the tenant files use only `groups`, `deleteRules`, and `contactPoints` — `policies` and `resetPolicies` replace the org's whole routing tree. The provider keeps its name and folder so that it adopts the dashboards already stored, and sets `allowUiUpdates: false`: the UI is read-only and the repository decides.

### Rules alert on outcomes, for production only

Each rule watches an observable outcome — a failed run, a failed integration, a missed schedule, absent runtime metrics, HTTP 5xx, an ERROR log burst, a failed report notification — with `noDataState: OK`, so an untouched failure counter stays silent instead of paging on its absence. Every metrics selector carries `deployment.environment.name="production"`; staging has no alert rule at all and stays readable through the dashboards' `env` variable. Because provisioning never prunes, retired rules are listed in `deleteRules` by uid.

### The schema stays minimal

Rules use Grafana's simplified routing: a per-rule `notification_settings.receiver` replaces the platform's `service=progress` route, so routing lives next to the rule it routes. Defaults Grafana fills in are not written (`execErrState`, `intervalMs`, `maxDataPoints`), and YAML anchors hold the blocks every rule shares. Each rule links to its panel through the `__dashboardUid__` and `__panelId__` annotations and to the [monitoring runbook](../../../../docs/monitoring.md#triage-path).

### The check is the gate

`scripts/check_grafana_provisioning.py` compares one declared state at three levels. Static: schema keys against 13.2.1's structs, namespacing, production-only selectors, time ranges, panel and runbook links, and `$` in fields Grafana expands from its environment — run by CI through the component tests. Smoke: a throwaway Grafana container of the platform's own image boots on the tree and must load exactly the declared rules, dashboards, and contact point; the playbook runs it before writing anything. Live: after a restart, the same comparison against the platform, plus a wait until every rule has evaluated without error.

### Applying means a restart

The playbook gates, pushes one copy task per file, and by default stops there: dashboards are rescanned every 30 seconds, while alerting waits for the next Grafana restart. `-e grafana_restart=true` restarts the shared Grafana and, when a Viewer service-account token is vaulted as `grafana_api_token`, runs the live check. The token only reads; verification is skipped without it and the play says so.

## Testing

`tests/component/test_check_grafana_provisioning.py` pins the committed tree as clean, then one named finding per defect class — a typo in a setting, a missing time range, a selector without the production or the `service.name` matcher, a paused rule, `NoData`, a platform key in a tenant file, a foreign uid, a dangling panel link, a missing runbook anchor, a `$` Grafana would expand, an unknown receiver type, UI edits enabled, a renamed provider — the PromQL shapes the rules use, and the live comparison against a fake Grafana for every way loaded state can drift. The smoke container needs Docker and is exercised by the playbook, not by the suite.

## Alternatives considered

**Terraform, the Foundation SDK, or `gcx` as the management layer.** Lost: they write through Grafana's HTTP API, a second source of truth beside the platform's file provisioning, which overwrites API-made state at every startup; and the platform itself — compose, datasources, root policy — stays file-provisioned by its owner.

**Keeping the assets in the ops repository.** Lost: the rules encode application behavior — metric names, exit codes, the schedule-gap gauges — that changes with the code, and outside this repository nothing ties the two together; the audit is what that drift looks like.

**A dashboard generator as the source of truth.** Lost: it would add a build step and a drift check for four compact dashboards whose JSON is already the format Grafana consumes.

**Static checks alone.** Lost: they cannot show that Grafana boots on the tree, and the decoder's silent key-dropping and version-specific validation only surface at runtime; the smoke container takes about thirteen seconds.

**Applying through the HTTP provisioning API.** Lost: Grafana answers `alerting.provenanceMismatch` to any API write on a file-provisioned rule, so rules would split into two populations with different lifecycles.

## Consequences

- Only production alerts reach a mailbox. Failures on staging are visible on the dashboards but never page.
- A dashboard or rule change is a reviewed repository change gated three ways, at the price of two local requirements: Docker for the smoke container, and a restart of the shared Grafana to apply alerting immediately.
- The static check pins Grafana 13.2.1's provisioning schema, its receiver types, and the platform's datasource uids. A platform upgrade that adds keys extends those allow-lists in one place; the alternative is silent key-dropping, which is how the audit's defects stayed invisible.
- "Pipeline silent" cannot fire until the first successful run has exported `progress.pipeline.last_success_epoch`, because the application creates that series lazily. Closing the gap is an application change, not a rule change.
- Two cleanups stay with the platform owner: the duplicate `progress-alerts` block in the shared `contact-points.yaml` and the now dead `service=progress` route in `policies.yaml`. Both are harmless today — the shared block is identical, and provisioning applies the repository's file after it.
- [OTLP observability wiring](../architecture/2026-10-04-otlp-observability-wiring.md) keeps the producer side; its statement that Grafana provisioning lives outside this repository is superseded by this RFC.
