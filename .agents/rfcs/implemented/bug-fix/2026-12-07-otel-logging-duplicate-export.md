# RFC: OTLP logs are exported through `OtelLogHandler` only

Status: implemented

English | [中文](2026-12-07-otel-logging-duplicate-export.zh.md)

## Problem

In OTLP mode every `INFO` and above record reached the collector twice and every `DEBUG` record left the host, although `OtelLogHandler` ships `INFO` and above only. `progress.observability.logging.OtelLogHandler` exported one copy (`severity_text="WARNING"`, the event string as body, scalar fields as attributes). `opentelemetry.instrumentation.logging.handler.LoggingHandler`, attached to the root logger at level `NOTSET`, exported the other (`severity_text="WARN"`, the whole `event_dict` repr as body) along with every `DEBUG` record. A production query showed each `WARNING` line twice, `ERROR` counts doubled, and about 95,000 `DEBUG` lines per day in the remote log store.

The line `LoggingInstrumentor(inject_trace_context=True).instrument()` in `setup_telemetry()`, taken from the original auto-instrumentation list of [spec 04](../../../../specs/redesign/04-observability.md), carried two defects:

1. `BaseInstrumentor.__new__` ignores constructor arguments, so `inject_trace_context=True` never reached `_instrument(**kwargs)` and no stdlib `LogRecord` received `otelTraceID` / `otelSpanID`. The `trace_id` / `span_id` in `progress.log` and on the console come from the structlog processor `inject_trace_context` in `src/progress/observability/logging.py`, which `ProcessorFormatter(foreign_pre_chain=...)` applies to structlog and stdlib records alike.
2. `opentelemetry-instrumentation-logging` 0.66b0 turns `enable_log_auto_instrumentation` on by default, so `_instrument()` attached its own `NOTSET` `LoggingHandler` to the root logger beside `OtelLogHandler`.

## Decision

`setup_telemetry()` installs no logging instrumentor, and `opentelemetry-instrumentation-logging` is not a dependency. `OtelLogHandler` is the only bridge to the OTel logs signal on the root logger: `INFO` and above, with the live trace context attached through `emit(..., context=get_current())`. The structlog processor `inject_trace_context` is the only source of `trace_id` / `span_id` on the file and console sinks. The log correlation section of [docs/observability.md](../../../../docs/observability.md) names that processor, and the [OTLP observability wiring](../architecture/2026-10-04-otlp-observability-wiring.md) RFC owns the bridge design.

## Testing

`tests/component/test_observability_wiring.py::test_otlp_mode_exports_each_signal_once` boots the production composition tree in OTLP mode inside a fresh interpreter, which the autouse stub in the root `conftest.py` does not reach, with an in-memory exporter behind each OTLP exporter. It asserts that `OtelLogHandler(level=INFO)` is the only OTel log handler on the root logger; that each structlog and stdlib `INFO` / `WARNING` / `ERROR` record is exported once with the active span's `trace_id` / `span_id`; that no `DEBUG` record is exported; and that `progress.log` keeps the `DEBUG` line with the same correlation ids.

## Alternatives considered

**Keep the instrumentor and pass the arguments to `instrument()`: `LoggingInstrumentor().instrument(inject_trace_context=True, enable_log_auto_instrumentation=False)`.** It lost: no code reads `otelTraceID`, `otelSpanID`, `otelTraceSampled`, or `otelServiceName` from stdlib `LogRecord`s, so the record factory the package installs serves no reader, and its default handler is one omitted argument away from duplicating the stream again.

**Export through the SDK's `LoggingHandler` instead of `OtelLogHandler`.** It lost: structlog passes the processed `event_dict` as `record.msg`, which the SDK handler stringifies into the whole body, where `OtelLogHandler` maps the event to the body and scalar fields to attributes.

## Consequences

- Each `INFO` / `WARNING` / `ERROR` record reaches the collector once under its OTel severity name (`WARN`, `FATAL`), and no `DEBUG` record is exported.
- [Observability is one call-site API wired by the telemetry rows](../architecture/2026-12-14-observability-single-wiring-point.md) owns the severity names and the bridge running in file mode; [Telemetry secrets are redacted at every sink and at the git error source](2026-12-14-telemetry-secret-redaction.md) owns the redaction the handler applies.
- The process installs no global `LogRecord` factory and carries one fewer runtime dependency.
- Given up: `otelTraceID` / `otelSpanID` attributes on stdlib `LogRecord`s, which no code reads. Trace ids on the file and console sinks come from `trace_id` / `span_id` in the structlog event dict, in every exporter mode.
