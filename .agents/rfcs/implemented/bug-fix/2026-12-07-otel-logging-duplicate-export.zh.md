# RFC: OTLP 日志仅经 `OtelLogHandler` 导出

Status: implemented

[English](2026-12-07-otel-logging-duplicate-export.md) | 中文

## Problem

在 OTLP 模式下，尽管 `OtelLogHandler` 只发送 `INFO` 及以上的记录，每条 `INFO` 及以上日志仍到达 collector 两次，每条 `DEBUG` 记录也都离开了主机。`progress.observability.logging.OtelLogHandler` 导出其中一份（`severity_text="WARNING"`，事件字符串作为 body，标量字段作为属性）；挂在 root logger 上、级别为 `NOTSET` 的 `opentelemetry.instrumentation.logging.handler.LoggingHandler` 导出另一份（`severity_text="WARN"`，整个 `event_dict` 的 repr 作为 body），并连同每条 `DEBUG` 记录一起发出。生产环境的一次查询显示：每条 `WARNING` 日志出现两次，`ERROR` 计数翻倍，远端日志存储每天多出约 95,000 行 `DEBUG`。

`setup_telemetry()` 中的 `LoggingInstrumentor(inject_trace_context=True).instrument()` 一行最初取自 [spec 04](../../../../specs/redesign/04-observability.md) 的自动插桩（Auto-instrumentation）清单，它带有两个缺陷：

1. `BaseInstrumentor.__new__` 忽略构造参数，因此 `inject_trace_context=True` 从未传到 `_instrument(**kwargs)`，没有任何标准库 `LogRecord` 收到过 `otelTraceID` / `otelSpanID`。`progress.log` 与控制台中的 `trace_id` / `span_id` 来自 `src/progress/observability/logging.py` 里的 structlog processor `inject_trace_context`，`ProcessorFormatter(foreign_pre_chain=...)` 把它同时应用于 structlog 记录与标准库记录。
2. `opentelemetry-instrumentation-logging` 0.66b0 默认开启 `enable_log_auto_instrumentation`，因此 `_instrument()` 在 root logger 上、`OtelLogHandler` 旁边又挂了一个 `NOTSET` 级的 `LoggingHandler`。

## Decision

`setup_telemetry()` 不安装任何日志 instrumentor，`opentelemetry-instrumentation-logging` 也不是依赖项。`OtelLogHandler` 是 root logger 上通往 OTel 日志信号的唯一桥：只发送 `INFO` 及以上，并通过 `emit(..., context=get_current())` 附带实时的 trace 上下文。structlog processor `inject_trace_context` 是文件与控制台 sink 上 `trace_id` / `span_id` 的唯一来源。[docs/observability.md](../../../../docs/observability.zh.md) 的日志关联一节指明了这个 processor；桥本身的设计归 [OTLP 可观测性接线](../architecture/2026-10-04-otlp-observability-wiring.zh.md) RFC 负责。

## Testing

`tests/component/test_observability_wiring.py::test_otlp_mode_exports_each_signal_once` 在一个全新的解释器里以 OTLP 模式启动生产组合树（根目录 `conftest.py` 的 autouse 桩影响不到它），并把每个 OTLP exporter 换成内存 exporter。测试断言：`OtelLogHandler(level=INFO)` 是 root logger 上唯一的 OTel 日志 handler；structlog 与标准库发出的每条 `INFO` / `WARNING` / `ERROR` 记录只导出一次，并带有当前活跃 span 的 `trace_id` / `span_id`；没有任何 `DEBUG` 记录被导出；`progress.log` 保留 `DEBUG` 行且携带相同的关联 id。

## Alternatives considered

**保留 instrumentor，把参数改传给 `instrument()`：`LoggingInstrumentor().instrument(inject_trace_context=True, enable_log_auto_instrumentation=False)`。** 败因：代码库中没有任何代码读取标准库 `LogRecord` 上的 `otelTraceID`、`otelSpanID`、`otelTraceSampled` 或 `otelServiceName`，该包安装的记录工厂没有服务任何读取方；而只要漏掉一个参数，它的默认 handler 就会再次复制这条日志流。

**改用 SDK 的 `LoggingHandler` 而不是 `OtelLogHandler` 导出。** 败因：structlog 把处理后的 `event_dict` 放在 `record.msg` 中，SDK 的 handler 会把它整体字符串化成 body；`OtelLogHandler` 则把事件映射为 body、标量字段映射为属性。

## Consequences

- 每条 `INFO` / `WARNING` / `ERROR` 记录只到达 collector 一次，并使用其 OTel severity 名称（`WARN`、`FATAL`）；没有任何 `DEBUG` 记录被导出。
- [可观测性是一个由遥测行接线的调用点 API](../architecture/2026-12-14-observability-single-wiring-point.zh.md)负责 severity 名称与在文件模式下同样生效的桥；[遥测密钥在每个 sink 以及 git 错误源头脱敏](2026-12-14-telemetry-secret-redaction.zh.md)负责该 handler 所做的脱敏。
- 进程不安装全局 `LogRecord` 工厂，运行时依赖少一个。
- 放弃的东西：标准库 `LogRecord` 上的 `otelTraceID` / `otelSpanID` 属性，但没有代码读取它们。在任意 exporter 模式下，文件与控制台 sink 上的 trace id 都来自 structlog 事件字典里的 `trace_id` / `span_id`。
