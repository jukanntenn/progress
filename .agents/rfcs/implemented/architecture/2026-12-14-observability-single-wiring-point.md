# RFC: Observability is one call-site API wired by the telemetry rows

Status: implemented

English | [中文](2026-12-14-observability-single-wiring-point.zh.md)

## Problem

Two lifecycles implemented the same startup. `setup_observability()` in the `observability` package had no production caller; the telemetry rows in `runtime/telemetry.py` were the real path, with `sentry_sdk.init` and the exception-capture helper each written a second time for it. The only test with real wiring exercised the unused one, so the production order went unchecked: logging was configured after the other backends, and a backend's startup warning — an empty Bugsink DSN, a failed init — never reached the log sinks.

The package also carried code the frameworks already provide, or code with no caller: manual exception recording and status on spans (which recorded each failure twice), a hand-written parser for the resource env vars (which disagreed with the SDK's on URL-encoded values, so the OTel resource and the Bugsink tag could label one deploy differently), an idempotency guard around the FastAPI instrumentor, a console renderer, two level-to-severity tables, a process-exit shutdown hook, a hub path from `record_business_event` back into its own module, a waterfall event and a policy list nothing emitted to, and the `@observed` decorator.

## Decision

**One call-site API.** `progress.observability.__all__` is `report_severe`, `observe_span`, `mark_span_outcome`, `record_business_event`, `observe_gauge`, `instrument_fastapi_app` and `scrub_secrets`. `progress.runtime.telemetry` is the only module outside the package that imports the backend setup functions, and the rows are the only lifecycle: `telemetry`, `telemetry-logfile`, `telemetry-otel`, `telemetry-bugsink`, with `telemetry-logfile` first among the backends in `compose_base`. Each backend is one module — `telemetry.py`, `logging.py`, `bugsink.py` — and only the package imports `opentelemetry`: the scheduler gauges register through `observe_gauge` on the `progress` meter and the changelog parse span through `observe_span`.

**Framework defaults stand in for hand-written equivalents.** A span records its exception and ERROR status through `start_as_current_span`. Identity env vars are read through the SDK's `OTELResourceDetector`. Log severity is the `SeverityNumber` name of the record's level — `WARNING` → `WARN`, `CRITICAL` → `FATAL`, the display names of the [OTel log data model](https://opentelemetry.io/docs/specs/otel/logs/data-model/#displaying-severity). `structlog.dev.ConsoleRenderer(colors=False)` renders the console. Each provider shuts itself down at process exit.

**The logs signal is symmetric with traces and metrics.** File mode writes `logs.jsonl` through `FileLogExporter`, so `OtelLogHandler` is live in every mode; `progress.log` stays the DEBUG sink and the crash channel.

**The hub is a sink registry.** `record_business_event` writes the OTel counter itself, once, with redacted attributes, and passes the same payload to the sinks registered on `ctx.telemetry`. A sink is flushed when it is unregistered and, if still registered, when the hub is disposed: fibers unload in reverse order, so a sink's owning row is gone before the hub row.

Removed: `setup_observability` and `shutdown_observability`, `@observed`, `TelemetryHub.emit` and the `telemetry/scrub` waterfall, scrub policies, the hub's OTel loop-back sink, the module-global OTel logger getter and the explicit `atexit` shutdown.

## Testing

`tests/component/test_observability_wiring.py` boots the production serve tree through `compose_serve` in a fresh interpreter — an HTTP request through the instrumented app, the metric helpers and the git clone path — in OTLP mode with in-memory exporters and in file mode against the written JSON-Lines files. It asserts one `OtelLogHandler` on the root logger, one export per record with its trace ids, the `WARN`/`FATAL` names, one exception event on a failing span, the counters and gauges recorded, the empty-DSN warning in `progress.log`, and the identity taken from `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES`. `tests/unit/test_observability_metrics.py` binds the helpers to local providers with in-memory export, and `tests/unit/test_observability_wiring.py` pins that `effective_environment` and the resource agree on a URL-encoded value.

## Alternatives considered

**Keep `setup_observability` as the entry point and have the rows call it.** It lost: the rows are disposed one by one, and a disposed backend may only flush while the process keeps serving, so one function cannot own their lifecycles; beside the rows it only duplicated them.

**Import the SDK's `std_to_otel`.** It lost: it lives in `opentelemetry.sdk._logs._internal`, a private module; the five standard levels map to public `SeverityNumber` names in one table, and an unknown level falls back to `UNSPECIFIED`.

**Keep `@observed` because spec 04 names it.** It lost: it repeated `observe_span` line for line and had no caller. Spec 04 still shows the decorator; revising the spec is its owner's edit.

**Keep `OtelLogHandler` a no-op outside OTLP mode, as spec 04 describes.** It lost: `FileLogExporter` ships in the pinned `opentelemetry-exporter-otlp-json-file`, and a symmetric path removes the mode branch and the module-global logger getter that the no-op needed.

**Merge the four telemetry rows into one.** It lost: entry ids are a frozen contract that patch layers target by id.

**Route business events through a hub sink that writes the OTel counter**, the shape the [kernel architecture](2026-08-31-cordis-kernel-plugin-architecture.md) shipped. It lost: with no other sink registered it was a loop from `record_business_event` into its own module through a function-local import; a registry that only fans out needs no loop and keeps the extension point.

## Consequences

- The observability package and the telemetry rows together are 837 lines, 346 fewer than before this decision, with one wiring point. A backend's startup warning lands in the log sinks because logging is configured first.
- File mode writes logs twice, `progress.log` and `logs.jsonl`; the existing `logrotate` recipe covers both.
- Console lines carry a lowercase, padded level (`[warning  ]`). Remote severity text is `WARN` and `FATAL`: the shipped dashboards and alert rules match `WARN.*` and `ERROR` and are unaffected, and a stored query written against `WARNING` or `CRITICAL` is not.
- `progress.changelog.parse` also records a duration histogram and a failure counter, and the scheduler gauges sit under the `progress` instrumentation scope instead of `progress.scheduler`.
- [OTLP logs are exported through `OtelLogHandler` only](../bug-fix/2026-12-07-otel-logging-duplicate-export.md) and [the OTLP wiring](2026-10-04-otlp-observability-wiring.md) keep their decisions; this RFC owns the severity names, the resolver mechanism and the logs file exporter. [Telemetry secrets are redacted at every sink and at the git error source](../bug-fix/2026-12-14-telemetry-secret-redaction.md) owns redaction.
