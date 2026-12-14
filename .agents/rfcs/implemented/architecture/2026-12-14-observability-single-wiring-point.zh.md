# RFC: 可观测性是一个由遥测行接线的调用点 API

Status: implemented

[English](2026-12-14-observability-single-wiring-point.md) | 中文

## Problem

两套生命周期实现着同一份启动逻辑。`observability` 包里的 `setup_observability()` 在生产中没有任何调用方；`runtime/telemetry.py` 里的遥测行才是真实路径，并为它把 `sentry_sdk.init` 与异常捕获辅助函数又各写了一遍。唯一带真实接线的测试跑的却是没人用的那一套，所以生产环境的启动顺序无人检查：日志在其他后端之后才配置，后端的启动告警——Bugsink DSN 为空、初始化失败——从未到达日志 sink。

这个包还带着一些框架本来就提供、或者根本没有调用方的代码：span 上手写的异常记录与 status（把每次失败都记了两遍）、为 resource 环境变量手写的解析器（在 URL 编码的值上与 SDK 的解析结果不一致，OTel resource 与 Bugsink 标签因此可能给同一次部署标上不同环境）、包在 FastAPI instrumentor 外面的幂等保护、一个控制台渲染器、两张级别到 severity 的映射表、一个进程退出时的关闭钩子、一条从 `record_business_event` 绕回自身模块的 hub 路径、一个没有任何地方发射的 waterfall 事件与一个策略列表，以及 `@observed` 装饰器。

## Decision

**一个调用点 API。** `progress.observability.__all__` 即 `report_severe`、`observe_span`、`mark_span_outcome`、`record_business_event`、`observe_gauge`、`instrument_fastapi_app` 与 `scrub_secrets`。`progress.runtime.telemetry` 是包外唯一导入后端 setup 函数的模块，而各行是唯一的生命周期：`telemetry`、`telemetry-logfile`、`telemetry-otel`、`telemetry-bugsink`，其中 `telemetry-logfile` 在 `compose_base` 里排各后端之首。每个后端是一个模块——`telemetry.py`、`logging.py`、`bugsink.py`——并且只有这个包导入 `opentelemetry`：调度器 gauge 经 `observe_gauge` 注册到 `progress` meter，changelog 解析 span 经 `observe_span` 创建。

**用框架默认行为取代手写的等价物。** span 通过 `start_as_current_span` 记录自身的异常与 ERROR status。标识类环境变量经 SDK 的 `OTELResourceDetector` 读取。日志 severity 是记录级别对应的 `SeverityNumber` 名称——`WARNING` → `WARN`、`CRITICAL` → `FATAL`，即 [OTel 日志数据模型](https://opentelemetry.io/docs/specs/otel/logs/data-model/#displaying-severity)的展示名称。控制台由 `structlog.dev.ConsoleRenderer(colors=False)` 渲染。每个 provider 在进程退出时自行关闭。

**日志信号与追踪、指标对称。** 文件模式经 `FileLogExporter` 写 `logs.jsonl`，因此 `OtelLogHandler` 在每种模式下都生效；`progress.log` 仍是 DEBUG 的去处与崩溃通道。

**hub 是一个 sink 注册表。** `record_business_event` 自己写 OTel 计数器，只写一次，属性已脱敏，并把同一份 payload 传给注册在 `ctx.telemetry` 上的 sink。sink 在被注销时被 flush，若到 hub 释放时仍注册着，也在那时被 flush：fiber 按逆序卸载，所以 sink 所属的行先于 hub 行结束。

已移除：`setup_observability` 与 `shutdown_observability`、`@observed`、`TelemetryHub.emit` 与 `telemetry/scrub` waterfall、脱敏策略、hub 那个绕回 OTel 的 sink、模块级的 OTel logger getter，以及显式的 `atexit` 关闭。

## Testing

`tests/component/test_observability_wiring.py` 在一个全新的解释器里通过 `compose_serve` 启动生产 serve 树——一次经过已插桩应用的 HTTP 请求、指标辅助函数与 git 克隆路径——OTLP 模式下使用内存 exporter，文件模式下读取实际写出的 JSON-Lines 文件。它断言：root logger 上只有一个 `OtelLogHandler`；每条记录只导出一次并带 trace id；名称为 `WARN`/`FATAL`；失败的 span 上只有一个 exception 事件；计数器与 gauge 均已记录；`progress.log` 中有 DSN 为空的告警；标识取自 `OTEL_SERVICE_NAME` 与 `OTEL_RESOURCE_ATTRIBUTES`。`tests/unit/test_observability_metrics.py` 把这些辅助函数绑到带内存导出的本地 provider 上，`tests/unit/test_observability_wiring.py` 固定 `effective_environment` 与 resource 在 URL 编码的值上结果一致。

## Alternatives considered

**保留 `setup_observability` 作为入口，让各行去调用它。** 败因：各行是逐个释放的，已释放的后端在进程继续服务期间只能 flush，所以一个函数无法拥有它们的生命周期；放在各行旁边，它只是把各行又复制了一遍。

**导入 SDK 的 `std_to_otel`。** 败因：它位于私有模块 `opentelemetry.sdk._logs._internal`；五个标准级别用一张表即可映射到公开的 `SeverityNumber` 名称，未知级别回落到 `UNSPECIFIED`。

**因为 spec 04 点名了 `@observed` 而保留它。** 败因：它逐行重复 `observe_span`，且没有调用方。spec 04 仍然写着这个装饰器；修订 spec 是其所有者的编辑。

**按 spec 04 的描述，让 `OtelLogHandler` 在 OTLP 模式之外保持空操作。** 败因：`FileLogExporter` 就在已锁定的 `opentelemetry-exporter-otlp-json-file` 里，而对称的路径去掉了模式分支，也去掉了空操作所需的模块级 logger getter。

**把四个遥测行合并成一个。** 败因：entry id 是冻结的契约，补丁层按 id 定位。

**让业务事件经一个写 OTel 计数器的 hub sink 走**，即[内核架构](2026-08-31-cordis-kernel-plugin-architecture.zh.md)落地的形态。败因：在没有注册其他 sink 的情况下，它是一条从 `record_business_event` 经函数内导入绕回自身模块的环；一个只做扇出的注册表不需要这个环，并保住了扩展点。

## Consequences

- 可观测性包与遥测行合计 837 行，比本决策之前少 346 行，并且只有一个接线点。因为日志最先配置，后端的启动告警会到达日志 sink。
- 文件模式把日志写两份，`progress.log` 与 `logs.jsonl`；现有的 `logrotate` 配方两者都覆盖。
- 控制台日志行的级别为小写定宽（`[warning  ]`）。远端 severity 文本是 `WARN` 与 `FATAL`：仓库里的仪表盘与告警规则匹配的是 `WARN.*` 与 `ERROR`，不受影响；按 `WARNING` 或 `CRITICAL` 写的已存查询则会受影响。
- `progress.changelog.parse` 还会记录一个时长直方图与一个失败计数器，调度器 gauge 归在 `progress` 插桩 scope 下，而不是 `progress.scheduler`。
- [OTLP 日志仅经 `OtelLogHandler` 导出](../bug-fix/2026-12-07-otel-logging-duplicate-export.zh.md)与 [OTLP 可观测性接线](2026-10-04-otlp-observability-wiring.zh.md)保有自己的决策；本 RFC 负责 severity 名称、解析器机制与日志文件 exporter。[遥测密钥在每个 sink 以及 git 错误源头脱敏](../bug-fix/2026-12-14-telemetry-secret-redaction.zh.md)负责脱敏。
