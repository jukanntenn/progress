# RFC: Alerts split liveness from run outcomes

Status: implemented

English | [中文](2026-12-25-alerts-split-liveness-from-outcomes.zh.md)

## Problem

Production paged on every scheduled run with the same failures, twice per run: the Uptime Kuma heartbeat pushed `status=down` whenever a run ended with a non-zero exit code, and Grafana's "Pipeline run failed" and "Integration failed" fired together for one event. A pipeline with a persistently failing source therefore read as an outage in both systems, every day, and a single transient failure such as one upstream 502 paged as loudly as a broken one. The one alert meant to catch a scheduler that stopped firing, "Pipeline silent", could not fire in production at all: it compared `progress.pipeline.last_success_epoch` against the expected gap, the application creates that series on the first successful run only, and production had never completed a fully successful run. No rule required a failure to persist, so each rule's window alone decided what a page meant.

## Decision

### Kuma answers "is the scheduler alive", Grafana answers "did the run do its job"

The scheduled-run row pushes the Kuma heartbeat as a liveness signal. `status=up` means the scheduler fired and the run was carried out to completion, whatever its exit code; the exit code travels in the push message. `status=down` means the pipeline could not run as configured: the run stopped with exit code 2 (a `ConfigException`), or the coverage invariant found mounted integrations that no armed group schedules. The push is `push_run_heartbeat` and its flag is `alive`, so the name states the contract. Whether an integration succeeded is Grafana's signal alone — one fault, one owner, as the [monitoring runbook](../../../../docs/monitoring.md#alert-ownership) promises.

### "Pipeline silent" reads the store, not process memory

The scheduled-run row counts `progress.pipeline.run.completed` once per group run that finished, attributed with the group's `schedule` and `integrations` and the `exit_code`, and exports `progress.pipeline.armed_epoch`, the time this process first armed a schedule. The rule takes the age of the last completing 5-minute bucket from a seven-day subquery (`tlast_over_time`, a MetricsQL rollup that the platform's VictoriaMetrics datasource evaluates), so a restart cannot reset the signal and no earlier success is needed; a group with no completion in that history ages from `armed_epoch` instead. The window is unchanged at 1.5x the group's exported expected gap plus 30 minutes.

### One rule per outcome

"Integration failed" keeps its uid and fires only when every run of an integration in the last 26 hours failed, at least two of them, and the most recent one too: one failure that the next run repairs never pages, and a persistently failing integration notifies once per run instead of staying firing under the platform's four-hour repeat interval. "Pipeline run failed" is retired through `deleteRules`: exit code 1 is always some integration's failure, and that rule reported it a second time. "Pipeline run aborted" (critical) covers exit code 2. The other rules are unchanged.

## Alternatives considered

**Keep the verdict heartbeat and retune Grafana only.** Lost: the heartbeat was the noisiest signal in the audit — staging flipped twice a day between a successful feed group and a failing global group, and production's monitor had never been up — and no rule on the Grafana side touches it.

**Seed `last_success_epoch` with 0 at arm time and keep the rule.** Lost: every restart resets the series, and the rule would page critical within its window unless a run succeeded first; production runs twice a day, so each deploy would alert.

**Persist the last completion in the database and export it as a gauge.** Lost: the metric store already holds the completion history across restarts; a second durable copy is one more thing to keep consistent for a signal the store answers with one query.

**`for:` on every rule instead of new windows.** Lost: an instant query over a rolling window is true for the whole window, so `for:` only delays a notification; it cannot tell one failure from a persistent one.

**Silence the known failures at the platform, through mute timings or a per-project route.** Lost: the root policy and the contact points are the platform's, one for every project; a project that needs a silence to be bearable has a rule problem, not a routing problem.

## Consequences

- Kuma shows a pipeline whose integrations fail as up, because its monitors no longer judge outcomes; the verdict is read from the push message, and the Grafana rule is the only place a failing integration pages.
- A schedule slower than twice a day can hold fewer than two runs in the 26-hour window, so "Integration failed" then alerts only when two runs fall inside it.
- The silence rule depends on one MetricsQL function; a store without `tlast_over_time` needs the age expressed another way.
- [Grafana assets are owned, verified, and pushed from this repository](../process/2026-12-06-grafana-assets-in-repo.md) keeps the ownership decision and lists the rules as they stand; [OTLP observability wiring](2026-10-04-otlp-observability-wiring.md) keeps the transport.
- Staging keeps no Grafana rule: its failures are dashboard-only, and its heartbeat is green whenever its scheduler runs.

## Testing

`tests/unit/runtime/test_scheduled_run.py` fires the armed entry once against a stubbed runner and pins four outcomes: a clean run pushes `alive=True` and counts `exit_code="0"`; a failed run counts `exit_code="1"` and is still alive; a `ConfigException` counts `exit_code="2"` and pushes down; coverage drift pushes down and records both business events. `tests/component/test_kuma_push.py` exercises the push against a real localhost server. `tests/component/test_check_grafana_provisioning.py` pins that the static check reads the subquery and multi-selector shapes the rules use, and that a uid both declared and listed in `deleteRules` is named.
