# Monitoring runbook (Grafana · Uptime Kuma · degradation)

English | [中文](monitoring.zh.md)

This is the operational companion to [`observability.md`](./observability.md): where telemetry is queried, which layer owns which alert, and how to verify the fallback works. One fault, one owner — no signal is watched in two places at the same layer.

## The stack and where to look

| Signal | Store | Grafana datasource | Query entry |
|---|---|---|---|
| metrics | VictoriaMetrics (`victoriametrics:8428`, NAS) | `victoria-metrics` (PromQL/MetricsQL) | dashboards + Explore |
| logs | VictoriaLogs (`victorialogs:9428`, NAS) | `victoria-logs` (LogsQL) | dashboards (embedded log panels) + Explore |
| traces | Jaeger v2 (`jaeger:16686`, NAS) | `jaeger` | log line → "View trace in Jaeger" link, or Explore |

All three are fronted by one `otelcol-contrib` on the NAS (`192.168.5.57:4318`, bearer-token admission, fail-closed). Grafana lives at `http://192.168.5.57:3000/` (LAN) / `https://grafana.bytehome.fun/` (WAN). Daily use: **Dashboards → progress folder → pick a board → time range (top right) + env dropdown (top left)**. Explore is for ad-hoc investigation only. Scripts and agents can query the stores' HTTP APIs directly (VictoriaMetrics `/api/v1/query`, VictoriaLogs `/select/logsql/query`, Jaeger `/api/traces`).

Environment separation is a single dashboard set with an `env` variable over the standard `deployment.environment.name` attribute — never a copy per environment. The VictoriaLogs datasource carries a derived-field link (`trace_id` → Jaeger), so logs and traces cross-navigate everywhere, dashboards included.

## Dashboards (folder `progress`, provisioned from this repository)

| Dashboard | Answers |
|---|---|
| progress Overview | Is the service healthy and delivering? Run outcomes, reports and notifications delivered, API health, hours since the last successful run against the expected gap, WARN and ERROR logs |
| progress HTTP | Is the UI/API serving well? Requests, p95 latency, and status codes per route — SQLite contention during runs shows up here |
| progress Pipeline & Integrations | Did the core workload do its job? Integration outcomes and durations, AI and git dependency health, silent failures, notifications per channel, integration ERROR logs |
| progress Runtime & Telemetry | Is the process and the telemetry pipeline itself OK? Memory, CPU, threads, anchor-series freshness, ERROR logs |

The dashboards and the alert rules are files in this repository: the tree under `devops/ansible/files/grafana/provisioning/` is the only place they are edited, and the Grafana UI is read-only for them. Where an alert goes is not in it: the contact point and the notification policy are the platform's, one of each for every project on the instance. [Changing Grafana assets](#changing-grafana-assets) is the procedure; [Grafana assets are owned, verified, and pushed from this repository](../.agents/rfcs/implemented/process/2026-12-06-grafana-assets-in-repo.md) records the decision.

## Alert ownership

| Layer | Owner | Signals |
|---|---|---|
| Edge/origin availability | **Uptime Kuma** (`192.168.5.50:3001`) | web UI probe, `/readyz` probe (DB-aware), pipeline heartbeat (push: scheduler liveness) |
| Host resources | **Beszel** (pre-existing, out of scope here) | disk/memory/CPU/agent-down |
| App, business, pipeline, telemetry pipeline | **Grafana-managed alerting** (folder `progress`, groups `progress-pipeline` and `progress-runtime`, 1m) | the alerts below |

Only production has alert rules. Staging writes to the same stores and its dashboards work through the `env` variable, but nothing pages for it. No rule names a receiver — delivery is the platform's, the same for every project — and each rule links to the panel below; the queries and the thresholds live only in [`progress-rules.yaml`](../devops/ansible/files/grafana/provisioning/alerting/progress-rules.yaml). What a signal must look like before it pages is recorded in [Alerts split liveness from run outcomes](../.agents/rfcs/implemented/architecture/2026-12-25-alerts-split-liveness-from-outcomes.md).

| Alert | Severity | Where to look |
|---|---|---|
| Pipeline silent | critical | Overview, "Hours since last successful run vs expected gap" and "Failed runs": the scheduler has completed no run for 1.5x its expected gap plus 30m. Kuma's heartbeat reports a stopped scheduler sooner; this rule is the cross-check for when kuma itself is down |
| Pipeline run aborted | critical | Overview, "Failed runs", exit code 2: a configuration error stopped the run before any integration could do its job |
| Integration failed | warning | Pipeline & Integrations, "Integration outcomes" and the ERROR logs of the failing integration. Fires when every run of an integration in 26h failed, at least two: one failure the next run repairs stays on the dashboard |
| Pipeline degraded | warning | Pipeline & Integrations, "Silent failures by event": reports are still produced, and the `event` label names what was swallowed |
| Report notification failed | warning | Overview, "Notifications", by channel |
| Telemetry gap | critical | Runtime & Telemetry, "Telemetry freshness": the app → collector → store path is broken. Kuma's probes tell whether the app itself is up |
| HTTP 5xx | warning | progress HTTP, "5xx responses by route" |
| ERROR log burst | warning | Runtime & Telemetry, "Recent ERROR logs", then follow the trace link |

## Uptime Kuma monitors

One group per environment (`progress · staging`, `progress · production`), leaves with tags `env:` / `service:progress` / `layer:`:

| Monitor | Type | Meaning |
|---|---|---|
| `progress · stg · web ui (origin)` | HTTP GET `/` | Caddy + SPA + proxy chain reachable from outside |
| `progress · stg · readiness (origin)` | HTTP GET `/readyz` | same + database answers (`SELECT 1`) — both red = process/host, only this red = DB |
| `progress · stg · pipeline heartbeat (push)` | push | the serve process pushes after each scheduled run (msg, dynamic `ping` retention = 2× expected gap + 30m, capped 24h): `up` when the run was carried out whatever its exit code, `down` only when the pipeline could not run as configured. Whether a run succeeded is Grafana's signal (the table above); best-effort — kuma's silence detection is the backstop |

The push URL is a vault secret (`kuma_push_url`, bare URL — the app appends its own query string). `PROGRESS_KUMA_PUSH_URL` empty disables the push entirely.

Known structural risk, recorded as-is: kuma is single-instance on the oect host; if that host dies, availability monitoring is blind — the Grafana telemetry-gap rule and Beszel are the cross-check. Moving/doubling kuma is infrastructure evolution, not a progress concern.

<a id="changing-grafana-assets"></a>

## Changing Grafana assets

Dashboards and alert rules are Grafana file provisioning. The platform rescans dashboard files every 30 seconds and reloads the alerting tree when a file in it changes. One malformed file stops the shared Grafana for every project on it, so the repository gates the tree before anything is pushed.

1. Edit the tree under `devops/ansible/files/grafana/provisioning/`, then run `uv run python scripts/check_grafana_provisioning.py` for the static check: schema keys, production-only selectors, panel and runbook links. Provisioning never removes a rule, so a renamed or dropped rule stays loaded until its old uid is listed in `deleteRules`.
2. Push with `ansible-playbook devops/ansible/grafana.yml`. The play first starts a throwaway Grafana of the platform's own image on the tree and writes nothing that image does not load exactly; the dashboards are live within 30 seconds.
3. Nothing further to apply: the platform applies what was pushed — dashboards within 30 seconds, alert rules within about a minute — and its own log says what it refused. To compare the running instance with the tree by hand, run `uv run python scripts/check_grafana_provisioning.py --url http://<platform>:3000 --token-file <file> --require-healthy` with a Viewer service-account token the platform issues.

## Degradation drills (run after wiring changes)

1. **Collector outage** — on the NAS: `docker stop otelcol`. Expect: progress containers unaffected (no restart, no hang); `progress.log` keeps growing locally with SDK export failures at WARNING; `docker start otelcol` → telemetry resumes within minutes without restarting progress; the telemetry-gap alert fired and recovered.
2. **Mode fallback** — redeploy with `progress_otlp_token` unset: the compose guard drops the OTLP block and the app writes `data/observability/*.jsonl` again (file mode is the default, not a code path change).
3. **Heartbeat off** — deploy with an empty `kuma_push_url`: the scheduler logs once and skips pushes; no errors.
4. **Alert rule change** — after [changing a rule](#changing-grafana-assets), the playbook's smoke step proves Grafana loads the tree, and `--require-healthy` against the running instance reports every rule that fails to evaluate. An alert that should have fired but did not is a query or threshold problem in [`progress-rules.yaml`](../devops/ansible/files/grafana/provisioning/alerting/progress-rules.yaml), not a routing one: delivery is the platform's root policy, which treats every alert of a severity the same way.

<a id="triage-path"></a>

## Triage path

Symptom → panel → logs → trace: open the relevant dashboard, read the stat row (what), scan the embedded log panel (which component, the `event` field), click "View trace in Jaeger" on a suspicious line (why, per-span timing). Availability symptoms start in kuma instead. Errors with full stack traces are in Bugsink (`http://192.168.5.50:8770/`) regardless of the above — it is an independent fourth channel.
