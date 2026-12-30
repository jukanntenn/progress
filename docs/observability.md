# Observability

English | [中文](observability.zh.md)

Progress ships three complementary observability channels:

- **OpenTelemetry** owns **traces**, **metrics**, and **logs**. Default mode writes all three signals as JSON-Lines files to `<state_home>/observability/` (`traces.jsonl` / `metrics.jsonl` / `logs.jsonl`). Set `OTEL_EXPORTER_OTLP_ENDPOINT` to ship all three signals to an OTLP collector instead (see `docs/observability-deploy.md`). In every mode INFO and above also go to the OTel logs signal, while the rotating `<state_home>/logs/progress.log` keeps every level as the crash channel.
- **Bugsink** (a self-hosted, Sentry-compatible server) receives **errors and crashes** only, via `sentry-sdk`. It does not ingest traces/metrics/sessions.
- **Availability monitoring** (Uptime Kuma probes + a run-outcome push heartbeat) is a separate layer, documented in `docs/monitoring.md`.

OTel signals are **always on** (sampling rate = 1.0, a code constant) — there is no `[observability.otel]` config section or `enabled` toggle. Bugsink is opt-in: configured via the DB-stored `[core.observability.bugsink]` section or the `PROGRESS_OBSERVABILITY__BUGSINK__*` environment variables, and disabled when the DSN is empty.

## Environment identity

`deployment.environment.name` resolves once per boot: the standard `OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=<env>` (and `OTEL_SERVICE_NAME`) environment variables win over the config default (`core.observability.bugsink.environment`, `"production"`). The resolved value feeds both the OTel resource and the Bugsink `environment` tag, so Grafana and Bugsink can never label one deploy differently. Container deploys inject identity via environment variables only — no config-schema changes.

## OTLP mode (remote telemetry)

```
OTEL_EXPORTER_OTLP_ENDPOINT=http://<otel-collector>:4318
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<token>
OTEL_EXPORTER_OTLP_COMPRESSION=gzip
OTEL_SERVICE_NAME=progress
OTEL_RESOURCE_ATTRIBUTES=deployment.environment.name=staging
```

(Variables above are read natively by the OTel SDK; the Ansible compose template injects the block only when endpoint+token are both defined — either missing means file mode, which is the deployment-level degradation path.)

With the endpoint set:

- **Traces/metrics** export over OTLP HTTP (60-second metric cadence, batched spans). No local JSONL is written.
- **Logs** are bridged by `OtelLogHandler`: a stdlib handler that forwards each record exactly once — severity from the level under its OTel name (`WARNING` → `WARN`, `CRITICAL` → `FATAL`), the event name as body, remaining scalar fields as attributes, live trace context attached natively (VictoriaLogs exposes `trace_id` as the Jaeger link field). DEBUG stays in `progress.log`; the rotating file keeps everything, collector outage or not.
- **Runtime metrics** from `opentelemetry-instrumentation-system-metrics` (process memory/CPU/threads, system gauges) provide an always-on anchor series — the "telemetry gap" alert watches it to catch a broken app→collector→store path.
- **Scheduler gauges** export the run cadence per schedule group (attributes: the group's cron and its member integrations): `progress.schedule.expected_max_gap_seconds` (computed from each group's cron at arm time) and `progress.pipeline.last_success_epoch`. Alert windows divide by the exported gap, so changing `schedule.cron` — or an integration's `schedule_cron` override — retunes alerting automatically; query by the group attributes instead of assuming a single pipeline cadence.
- `PROGRESS_KUMA_PUSH_URL` (optional) makes the in-process scheduler push a liveness heartbeat to an Uptime Kuma push monitor after each scheduled run, with a per-push retention derived from the expected gap: `up` when the run was carried out whatever its exit code (which travels in the message), `down` only when the pipeline could not run as configured. Run outcomes are alerting's job, not kuma's. Empty → no push; a failed push is logged and swallowed (kuma's silence detection is the backstop).

## File mode (default / fallback)

Bugsink is a Web-class config field (DB `config` table, `section="core"`):

```toml
[core.observability.bugsink]
dsn = "http://<public-key>@<host>:<port>/<project-id>"  # empty → disabled + warning
environment = "production"
```

Environment overrides (used by Docker / `docker-compose`):

```
PROGRESS_OBSERVABILITY__BUGSINK__DSN=http://<key>@192.168.5.50:8770/<project-id>
PROGRESS_OBSERVABILITY__BUGSINK__ENVIRONMENT=production
```

## Where telemetry comes from

The telemetry rows in `src/progress/runtime/telemetry.py` (`telemetry`, `telemetry-logfile`, `telemetry-otel`, `telemetry-bugsink`) are part of `compose_base()`: the CLI `run` command and the API server boot them through the composition tree. Logging is configured first, so a backend's startup warning — an empty Bugsink DSN, a failed init — lands in the log sinks.

- **Auto-instrumented:** FastAPI requests (API only), SQLite (covers tortoise), outbound `aiohttp` HTTP calls (covers gidgethub).
- **Manual spans** (`observe_span`): `progress.run` (the run root), `progress.integration.<name>` (per integration), `progress.git.op` (each git subprocess), `progress.ai.call` (AI extraction), `progress.changelog.parse`, `v2ex.classify`, `v2ex.summarize`. Each also records a `<name>.duration` histogram and a `<name>.failures` counter.
- **Business events** (`record_business_event`): `progress.run.started`, `progress.run.completed`, `progress.integration.run`, `progress.repos.checked`, `progress.git.diff_decided`, `progress.git.diff_failed`, `progress.releases.truncated`, `progress.changelog.sync`, `progress.markpost.published`, and more.

Cross-signal correlation relies on the OTel `trace_id` (no explicit run_id): every span in one `core.run()` shares the same trace, and `structlog` injects `trace_id`/`span_id` into each log record so logs join traces seamlessly.

## Output format

### `traces.jsonl`

Standard OTLP JSON-file format — one resource-spans object per export flush. Each `scopeSpans[].spans[]` entry is a span with `name`, `kind`, `traceId`, `spanId`, `parentSpanId`, `startTimeUnixNano`, `endTimeUnixNano`, `attributes`, and `status` (`code` `2` is an error). A span with no `parentSpanId` is a trace root.

### `metrics.jsonl`

Standard OTLP JSON-file format — `resourceMetrics[].scopeMetrics[].metrics[]`, each metric with `name` and `sum`/`histogram` data points carrying values and attributes (e.g. `{"status":"success"}`, `{"repo":"foo/bar"}`). Exported every 60 seconds by the periodic metric reader, plus a final flush on shutdown.

### `logs.jsonl`

Standard OTLP JSON-file format — `resourceLogs[].scopeLogs[].logRecords[]`, each record with `severityText`, `severityNumber`, `body`, `attributes`, and the `traceId`/`spanId` of the span it was emitted in, when there was one.

## Querying with jq

```bash
# Every span, trimmed to the essentials
jq -c '.resourceSpans[].scopeSpans[].spans[] | {name, trace: .traceId, span: .spanId, parent: .parentSpanId}' data/observability/traces.jsonl

# Reconstruct one trace by id
jq -c '.resourceSpans[].scopeSpans[].spans[] | select(.traceId=="d43854b45b94ab91fee0463fe92a72c7")' data/observability/traces.jsonl

# Failed git ops
jq -c '.resourceSpans[].scopeSpans[].spans[] | select(.name=="progress.git.op" and .status.code==2)' data/observability/traces.jsonl

# Latest metrics frame, business events only
tail -n 1 data/observability/metrics.jsonl | jq '.resourceMetrics[].scopeMetrics[].metrics[] | select(.name | startswith("progress."))'
```

For slow operations, subtract `startTimeUnixNano` from `endTimeUnixNano` (nanoseconds). The `progress.git.op.duration` / `progress.ai.call.duration` histograms in `metrics.jsonl` give latency distributions directly.

## Log correlation

The `inject_trace_context` structlog processor injects `trace_id` / `span_id` into every log record (structlog and stdlib alike), so each line in `data/logs/progress.log` carries the trace it belongs to:

```
{"event": "repo miniflux/v2: processing (branch=main)", "level": "info", "timestamp": "2026-12-14 07:31:53", "trace_id": "c8f3830dec80b6ab228909b1ff3a7089", "span_id": "a4ecbacccb611328"}
```

Grab the `trace_id` from a log line and reconstruct the full trace from `traces.jsonl` with the jq snippet above.

<a id="secret-redaction"></a>
## Secret redaction

Every sink redacts secrets before data leaves the process. The value of a field whose name is a secret key becomes `[REDACTED]`: the sentry-sdk denylist plus `webhook_url` and `dsn`, and any name containing `token`, `secret`, `password`, `api_key` or `apikey`. Credentials (`user:password@`) are stripped from URLs wherever they appear in a string, including inside a longer message, and so is a credential carried inside a string value: an `Authorization` header or header-list entry, a `Bearer` token (percent-encoded included), or a `token=` / `api_key=` / `secret=` / `password=` assignment. One set of rules covers the file and console log sinks, the OTel logs signal, the attributes passed to `observe_span` and `record_business_event`, and Bugsink events.

Configured secrets are registered when their configuration is read and hidden wherever their value appears, a token in a URL path included: a webhook, push or publishing URL leaves as `https://host/api/push/[REDACTED]`, its origin, public path and query string kept. Registration covers `CoreConfig` (`SecretStr` fields, reloads included), the DB config sections (by key name) and the Kuma push URL from `PROGRESS_KUMA_PUSH_URL`; a value shorter than eight characters is not registered.

The authenticated clone URL relies on this: its token is stripped from every error message that quotes it, and the clone itself logs only the destination.

```
{"event": "clone attempt 1/3 failed for acme/app: git clone https://github.com/acme/app.git failed (exit=128); retrying in 3.0s", "level": "warning", "timestamp": "2026-12-14 07:31:53", "trace_id": "c8f3830dec80b6ab228909b1ff3a7089", "span_id": "a4ecbacccb611328"}
```

A span records the exception it escapes with verbatim, so an exception message is not redacted on that path: code that builds a message from a credential-bearing value redacts it where the message is built, as `_run_git` does for git errors.

## Bugsink setup

1. Create a project in your Bugsink instance and copy its DSN (`http://<key>@<host>:<port>/<project-id>`).
2. Set `core.observability.bugsink.dsn` via the Web UI, or `PROGRESS_OBSERVABILITY__BUGSINK__DSN` in the container environment.
3. Errors and unhandled exceptions now flow to Bugsink, tagged with `environment`, `release` (`progress@<version>`), and `component` (`cli` / `api`). A `before_send` hook redacts each event before it leaves the process ([Secret redaction](#secret-redaction)).

Note: Bugsink only ingests Sentry `event` items. Performance transactions, sessions, and client reports are disabled (`traces_sample_rate=0`, `auto_session_tracking=False`, `send_default_pii=False`) — traces, metrics and logs stay with OpenTelemetry.

## Notes and follow-ups

- **Retention:** in file mode the telemetry JSONL grows without bound (the file exporter appends, with no built-in rotation). Manage with an external `logrotate` (see `docs/observability-deploy.md` for a `copytruncate` recipe targeting `<state_home>/observability/*.jsonl`). In OTLP mode retention belongs to the remote stores; only the rotated `progress.log` accumulates locally.
- **Remote querying** (dashboards, Explore, alert routing) lives in `docs/monitoring.md`; deployment wiring for the collector/token in `docs/observability-deploy.md`.
