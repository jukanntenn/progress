# RFC: 采用 cordis-meta 作为 kernel，只保留 progress 的组合层

Status: implemented

[English](2026-12-05-adopt-cordis-meta-kernel.md) | 中文

## Problem

`progress.kernel` 最初是 cordis 语义的手写 Python 移植：服务存储、fiber settle 引擎、事件分发器，以及 isolate/intercept 作用域机制。[kernel 架构 RFC](2026-08-31-cordis-kernel-plugin-architecture.zh.md) 早已点明其代价——自维护的基础设施，其 epoch、effect 与 inertia 的重入性确实微妙——而这份移植在无人对照的地方偏离了参考实现：`inject` 只决定激活顺序、从不门控访问，settle 循环按挂载顺序串行激活 fiber，这是一种背后没有任何契约的顺序，调用方却逐渐依赖上了它。[cordis-meta](https://github.com/jukanntenn/cordis-meta) 把这份移植作为受维护的依赖发布：对 cordis core 保持结构对应的移植，上游测试套件翻译为 pytest（215 个用例），仅依赖 `typing-extensions`。同一套语义的两份独立维护的移植不可能同时保持正确；必须去掉一份。

## Decision

`cordis-meta` 就是 kernel。`src/progress/kernel/` 是其上的组合层：对 cordis 的 `Context`、`Fiber`、`RegistryService`、`ReflectService`、`EventsService` 与 `LoggerService` 的薄子类，只添加 progress 所钉住的部分；外加从一开始就不是引擎的模块——类型化服务键、事件 catalog、组合条目、TOML 补丁层。手写引擎被删除：服务存储、settle 引擎、事件分发器、disposable 列表与 awaitable 辅助函数、从未被任何代码捕获的 `KernelError`/`FiberError` 体系，以及 kernel 自己的 `ValidationError`。

组合层添加的内容，每一项都有测试或运行时调用点钉住：

- **类型化服务键。** `Definition` 子类为服务命名，使 `ctx.get(Definition)`、`ctx.has(Definition)` 与 `ctx.provide(Definition, value)` 按类型解析；cordis 只有字符串名。同一 isolate 作用域内的第二个提供者抛出 `DuplicateServiceError`。
- **显性失败的根。** cordis 对根上未解析的访问返回 `None`（JavaScript 的 `undefined`），这会让 `hasattr(ctx, name)` 对任何名字都为真；progress 的根改为抛出 `ServiceNotFound(AttributeError)`。
- **事件 catalog。** cordis 把事件的派发模式交给 TypeScript 声明合并；`declare_event` 与 `catalog` 在运行时承载它，派发未声明的事件或模式不符都会显性失败。cordis 自己的 `internal/*` 事件不进 catalog。
- **插件代码所依赖的事件承诺。** `await ctx.emit(...)` 与 waterfall 监听器内的 `await next()` 合法（cordis 的 `emit` 不返回值，其 `next()` 返回裸结果）；waterfall 可省略核心动作；emit 模式监听器的失败进入后台错误处理器，而不是作为无人取回的任务异常泄漏。`bail` 仍是 serial 的否决别名。
- **`ctx.effect(disposer)`。** cordis 的 `ctx.effect(body)` 接受一个返回其 disposer 的 body；progress 直接登记该可调用对象。cordis 的形式仍可通过 `ctx.fiber.effect(body)` 使用。
- **pydantic 插件配置。** 插件的 `Config` model 以 Standard Schema（`~standard`）暴露，由 cordis 自己的 `internal/config` 管线校验；`None` 配置得到 model 的默认值。
- **树操作。** `Fiber.settle_tree()` 等到子树中没有 fiber 处于加载或卸载中；`walk()` 按挂载顺序深度优先列出子树的插件 fiber；`diagnostics()` 指名 pending fiber 精确缺失的服务与失败 fiber 的错误；`boot()` 与 `assert_active()` 把这些变成 `BootError`。
- **挂载语法糖。** `ctx.plugin(plugin, config, name=…, inject=…)` 把三种插件形式——携带 `name`/`inject`/`Config` 的函数、映射、或实例可定义 `start`/`stop` 的类——规范化为单一组件；插件级的 `isolate` 映射通过 `ctx.isolate` 完成挂载。
- **kernel 日志。** cordis 的 logger 只在内存中缓冲；根 logger 导出到 stdlib logging，使 fiber 加载与 disposer 失败得以显现。

语义来自 cordis，其中五项是可观察的变化：

- **`inject` 门控访问。** 插件只能读它 inject 的服务；对其余服务 cordis 抛出 `AttributeError: cannot get property "x" without inject`。`ctx.get(name)` 仍是不做校验的查找。通知渠道插件声明 `http` 与 `notifications`。
- **fiber 并发激活，由各自的 inject 驱动。** 不再有 settle 轮次，挂载顺序不意味着激活顺序。读取了未 inject 服务的行在 boot 时显性失败（`row 'x': _py expression … failed: config`），而不是只在恰好挂载在其依赖之后时才成立。
- **L2 替换即 `registry.replace`。** 插件的每个 fiber 迁移到替代者并保留配置；新插件激活失败的 fiber 保持 FAILED，`PluginReloader.replace` 返回 `False`。不回滚到先前的插件。
- **根的销毁即 cordis 的根重启。** `await ctx.fiber.dispose()` 卸载根下挂载的每个 fiber；根本身存活，可以承载一棵新树。
- **emit 模式的监听器立即启动。** cordis 在 `emit` 内把监听器运行到它的第一个挂起点。

依赖声明为 `cordis-meta>=0.1.0rc1` 并锁定。该库是候选发布版，其 README 保留变更 API 的权利，因此升级时要重跑 kernel 测试。组合层读取以下 cordis 内部成员，它们就是此类升级的核对清单：`Context.__init__`（照抄一份，以便构造的是 progress 子类）与 `_access`（为显性失败的根而覆写）、`_props`/`_parent`/`_root`/`_isolate`/`_intercept` 槽位，以及根 fiber 的 `_disposables`；`RegistryService.use`（cordis 构造它自己的 `Fiber` 且不提供工厂钩子，因此把返回的 fiber——布局相同、行为有增加——原地改型）及其 `_create` 与 `_internal`，还有 `Runtime` dataclass 的字段；`ReflectService._get_impl` 及 `store` 与 `props`；`Fiber._store`/`_check_impl`/`_error`/`inertia`/`await_()`；`EventsService._resolve`/`emit`/`waterfall`；`LoggerService.exporter`/`exporters`/`_sn_exporter`；`cordis.utils.resolved`；`cordis.service.merge_intercept`；以及根标记 `fiber.runtime is None`。

## Alternatives considered

**保留手写 kernel，只借用 cordis-meta 的测试。** 落选原因：同一套语义的两份移植意味着每个上游修复都要手工重新移植，而 settle 引擎的异步重入性恰恰是维护一个上游所为了解决的部分。

**直接使用 cordis-meta，把运行时与 kernel 测试重写为它的调用约定。** 落选原因：测试钉住的是运行时所依据的组合 API——`boot`/`Entry`、类型化键、catalog、`settle_tree`——而 progress 的这些契约在 cordis 中没有等价物，重写只会拿能用的代码去换没有的。组合层就是把 cordis 提供的一切都交还给 cordis 之后剩下的部分。

**让每个 fiber 的加载等待在它之前挂载的 fiber，以保住依赖顺序的行。** 落选原因：它重建了本决策所移除的 settle 轮次，把 cordis 的并发激活串行化，并把一条声明不足的行变成隐式的顺序依赖。有两个 `_py` 测试行读 `ctx.config` 却声明 `inject=[]`；它们能通过只是因为 settle 循环按挂载顺序串行激活 fiber。它们声明 `inject=["config"]`，这正是其用例名——求值发生在注入之后——一直以来的含义。

**派生 cordis 的 `waterfall`，让 `next()` 返回可等待对象。** 落选原因：cordis 自己的 `internal/update` 与 `internal/config` 监听器消费的是裸结果。在注册处包装 progress 的监听器，则 kernel 的派发保持原样。

## Consequences

- 引擎不再由 progress 维护：`progress.kernel` 从 1562 行降到 1025 行，承载引擎的文件（context、fiber、reflect、events、utils、errors、包入口，以及现在的 registry）从 1177 行降到 663 行，剩下的每个成员都有测试或运行时调用点支撑。
- 后端测试套件保持 1297 个通过。唯一的测试改动是那两个 `_py` 行声明了它们所读取的注入；运行时的改动是渠道插件的 inject、`Composer` 通过 `ctx.plugin(..., inject=…)` 挂载、`PluginReloader` 委托给 `registry.replace`，以及删除那些用来断言依赖已解析的死读取。
- cordis 的模型即契约：`inject` 既决定顺序也授权访问，激活是并发的，声明不足的插件在 boot 时显性失败并指名其行。`compose_base` 中的列表顺序只说明挂载什么；只有 `inject` 说明谁等待谁。
- cordis-meta 升级可能经由上面列出的任一内部成员破坏组合层；`tests/unit/kernel/`、`tests/unit/runtime/` 与编排类 component 测试是绊线，锁文件固定已验证的版本。
- 以 cordis 的 body 形式调用 `ctx.effect(body)` 的 cordis 原生插件，在 progress context 上会把 body 登记为它的 disposer；它必须改调 `ctx.fiber.effect(body)`。
- L2 开发监视器在激活失败后不恢复先前的插件；失败的 fiber 可通过 `progress inspect` 看到，下一次文件变更会再次替换它。
