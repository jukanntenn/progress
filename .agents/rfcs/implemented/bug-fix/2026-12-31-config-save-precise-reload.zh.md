# RFC: A config save restarts only the rows that read what changed

Status: implemented

[English](2026-12-31-config-save-precise-reload.md) | 中文

## Problem

从 Web UI 保存任意配置段在每个已部署环境里都要耗时数秒：`PUT /api/v1/config/{section}` 在生产环境 14 天内平均 7.3 s（p50 6.7 s，最差一次 11.7 s），staging 为 4.4 s，而 trace 显示整个耗时都在处理器内部。处理器写入该行后运行 composer 的 L0 重载，这次重载会重启每一个注入 `config` 的行——serve 树十七行中的十三行——内核的依赖级联再把重启放大到这些行的依赖者。一次保存在开发机上重跑了 54 次 fiber 加载；在生产环境里每个请求把调度器 re-arm 约 25 次。每次重启都重复一遍会阻塞事件循环的工作：遥测行刷写各自的 SDK 缓冲（同步的 OTLP 导出，外加一次到 Bugsink 的 HTTPS 往返，带一次新的 DNS 查询和 TLS 握手），共享的 HTTP 会话被关闭再重开，structlog handler 被重建，FastAPI 被重新插桩，每个集成都重读自己的配置段。保存插件段根本不改变 `CoreConfig`，却照样付出全部代价。同一条路径上还有两处开销：`discover_integrations()` 每次调用都重新扫描所有已安装发行版的 entry point——每次保存两次，`GET /api/v1/config` 每个插件段一次，该路由在生产环境平均 1.3 s；而级联会在 `scheduled-run` 的 fiber 已经在卸载时仍把 `integration/registry-changed` 投递给它的监听器，于是每次保存还经后台错误处理器往 Bugsink 推送一个 `AttributeError`（「cannot get required service "integrations" in inactive context」）——这不可见，因为该路径不写任何日志行。三台主机都是 Celeron J3160，它把每一项同步开销放大数倍。

## Decision

### 行声明自己读取的配置

`Entry`——以及它变成的 `Row`——携带 `config_keys`：其插件从 `ctx.config` 读取的顶层 `CoreConfig` 字段。`None`（第三方行与 `_py` 行的默认值）表示任何 core 变更都重启它；`()` 表示它什么都不读，注入 `config` 只为排序。每个内置行都声明自己读取什么：`i18n` → `language`；`http` 与 `git-proxy` → `github`；`notifications` → `notification` 与 `timezone`；`scheduled-run` → `schedule`；`auth` → `auth`；`integrations` → `github` 与 `analysis`，即其实例在 `setup` 中读取的字段；`ai`、`scheduler` 与 `runner` → 无；遥测行 → `state_home` 与 `observability`。`webserver` 行有意不声明：它把整个 `CoreConfig` 发布到 `app.state.cfg`，因此任何 core 变更都重启它。

### 声明会被检查

`entries_to_rows` 拒绝不是 `CoreConfig` 字段的声明键——拼错的键永远匹配不到任何东西，该行会静默地再也看不到它为之声明的变更——错误因此在组合时失败。两个 drift 测试让内置声明保持诚实：每个内置的注入 config 的行都声明自己的字段（`webserver` 是有记录的例外），且其 `apply` 不读取任何未声明的字段；内置集成在 `setup` 中保存 `ctx.config` 并在运行时读取，它们只读取 `integrations` 行替它们声明的字段（`state_home` 豁免，它在进程生命周期内固定不变）。

### L0 只重启观察到变更的行

`Composer.reload_config(section=…)` 重新合并分层配置，原位替换 `config` 实现内部的值（提供者身份不变，因此所有 epoch 都不变），并且只在行声明的某个字段在旧值与合并值之间不同时才重启该注入 `config` 的行——未声明的行则比较整个模型。`put_section` 传入它写入的段，语言切换器也一样：`PUT /api/v1/config/language` 过去为了躲开重载而原位修补 `app.state.cfg`，让 `i18n` 行停在旧的 locale 上；现在它和其他 core 保存走同一条路。保存插件段不触碰 `CoreConfig`，因此没有行重启，只有该集成自己的 fiber 重跑；它的 `setup` 读取新配置段，它发出的 registry 事件让调度器 re-arm 两次：移除一次、加入一次。手动的 `POST /api/v1/config/reload` 不传段，因此把每一行与旧值比较：什么都没变的重载什么都不重启。这正是[内核架构 RFC](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) 规定的行级精准重载；实现曾停留在「所有注入 config 的行」。

### entry point 扫描被缓存

`discover_integrations()` 只扫描一次 `importlib.metadata.entry_points`，结果一直复用直到 `invalidate_entry_points()`。`Composer.recompose()`——插件安装的激活点——负责让缓存失效；失败的扫描不缓存，下一次调用会重试。`reset_registry()` 仍为测试清空一切。

### 重启不再阻塞事件循环

遥测行经 `asyncio.to_thread` 刷写，SDK 的网络往返因此运行在工作线程上；`instrument_fastapi_app` 先检查插桩器自己的标记再插桩，去掉了每次保存都会记录的「already instrumented」告警；`_rearm` 在读取 DB 之后重新检查 closed 标志，因此在 fiber 卸载期间到达的 registry 事件是 [re-arm RFC](2026-10-10-scheduled-run-registry-rearm.zh.md) 承诺的空操作。

## Verification

`tests/component/test_live_recomposition.py` 在一棵 spy 树上驱动 `reload_config`：语言变更重启声明 `language` 的行和未声明的行，既不重启声明 `github` 的行，也不重启声明什么都不读的行；未变的 core 配置什么都不重启并返回 `False`；保存插件段只重启 `integration-<section>`，未知段返回 `False`。`tests/component/test_config.py::TestLiveReloadPrecision` 在真实 serve 树上经 `PUT` 复现前两项断言，`TestLanguage::test_put_applies_the_language_through_the_live_reload` 把语言路由钉在同样的两行上。`tests/unit/runtime/test_config_keys.py` 覆盖声明：未知键让组合失败，内置行与内置集成不读取任何未声明的字段。`tests/unit/test_integration_registry.py` 统计跨调用以及失效之后的扫描次数，并确认失败的扫描会重试；`test_recompose_invalidates_the_entry_point_scan` 固定失效点。`tests/unit/runtime/test_scheduled_run.py::test_registry_change_during_teardown_is_a_no_op` 把一次 re-arm 扣在它的 DB 读取里，卸载该 fiber，再放行，断言后台错误处理器什么都没看到——修复之前它捕获的正是生产环境的 `AttributeError`。`test_backend_flush_leaves_the_event_loop` 固定刷写所在的线程。在带 OTLP 与 Bugsink sink 的开发机上，一次保存从 54 次 fiber 加载降到 1 次（插件段）、2 次（`core.language`）或 5 次（`core.timezone`，notifications 的级联），`GET /api/v1/config` 从约 50 ms 降到约 11 ms。

## Alternatives considered

**继续重启所有注入 config 的行，只让每次重启变便宜。** 落选：级联本身就是慢 CPU 每次保存都要付出的代价（25 次调度器 re-arm、五次集成 setup、每次若干 DB 读取），而把每次重启都变便宜之后，树的保存时间仍随行数增长。

**不声明、而是推导每行读取什么——在 `ctx.config` 外包一层记录代理。** 落选：实例在 `setup` 中把配置保存在 `self._cfg` 并在运行时读取，那里没有 apply 时的代理在看着，因此正确性仍然依赖声明，而失效形态变成了静默的陈旧读取。

**按配置段而非按 `CoreConfig` 字段重启。** 落选：`CoreConfig` 就是一个段，按段粒度在任何 core 编辑上都会重启一切——又回到风暴。

**经 `provide` 发布新值，让 epoch 级联去重启消费者。** 落选：级联就是风暴。原位替换保持提供者身份稳定，composer 才得以挑出要重启的行。

**修 DNS 路径，重载保持原样。** 生产环境那波保存里唯一一次 11.7 s 的离群值，是 `bugsink.lan.bytehome.fun` 的一次解析失败（`EAI_AGAIN`，urllib3 做了重试）恰好撞上一次刷写阻塞了事件循环。落选：解析器健康时的稳态保存已经是 7 s，而离开事件循环的刷写无论解析器出什么事都拉不长一次保存。

## Consequences

一次保存的成本现在取决于被编辑的字段：插件段重启一个 fiber，`core.language` 重启两个，普通保存不再触碰遥测、HTTP 会话或调度器行——因此保存内部不再运行任何 OTLP 导出、Bugsink 握手、会话重开或 FastAPI 重新插桩。每个配置路由都不再重扫 site-packages，这也去掉了 `GET /api/v1/config` 的主要开销。读取新字段的行必须声明它：拼错的键在组合时失败，drift 测试能抓住内置行的 `apply` 或内置集成里的未声明读取，而藏在 `apply` 所调用的辅助函数里的读取则超出它们的范围——内置行已在上文逐一列出，对其他所有人来说未声明的默认值是安全的方向。编辑 `core.timezone` 或 `core.notification` 仍会经 `runner` 与 `scheduled-run` 级联，因为它们注入 notifications 服务；这是内核的契约，代价是几毫秒。部署之后，被捕获的 `AttributeError` 会从 Bugsink 消失，这也是判断修复已落地的方法：`scheduled-run` 不再出现新的 `inactive context` 事件。
