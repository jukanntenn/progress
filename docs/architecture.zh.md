# progress 架构

[English](architecture.md) | 中文

改动源码树之前先读本文。它是代码库的有序地图——组件、边界、组合与流水线机制、以及新行为的归属；决策理由在链接的 RFC（决策记录）里。

## 这个包是什么

progress 是一个 GitHub 项目跟踪工具：追踪多仓库代码变更、对其运行 AI 分析，并为用户关注的开源项目生成进展报告（Web UI、RSS、通知）。运维者通过 `progress` CLI 按计划运行流水线，经 FastAPI 驱动的 SPA 阅读结果。

## 组件

| 组件 | 职责 | 公共接口 |
|---|---|---|
| `src/progress/config/` | 分层配置源 + 数据库种子合并；pydantic 模型在 `root.py` | `progress.config.CoreConfig` |
| `src/progress/db/` | Tortoise 模型与共享迁移 | `init_db` / `close_db` |
| `src/progress/kernel/` | `cordis-meta` 内核之上的组合层：类型化服务键、事件规格、带显性失败激活审计的 boot、补丁行 | `boot` / `Entry` / `root_context` |
| `src/progress/runtime/` | 应用自身的插件与组装：基础服务条目、流水线 runner、调度器、profile 层 | `compose_base` / `compose_serve` / `compose_users` |
| `src/progress/integrations/` | 业务插件，一包一集成（repo、changelog、proposal、feed、v2ex） | `@register("<name>")` |
| `src/progress/observability/` | OTel + structlog + Bugsink 各 sink，及其上的调用点 API | `report_severe` / `observe_span` / `record_business_event` |
| `src/progress/utils/` | 纯工具函数（http、模板、markdown、i18n、时区、文本） | — |
| `src/progress/cli/` | Typer 入口：run/serve/inspect/plugin/users 及报告、通知、AI、git | [`progress` 命令](cli-help.zh.md) |
| `src/progress/api/` | FastAPI 入口包（路由、认证、依赖、中间件） | `create_app` |
| `web/` | 消费 OpenAPI schema 的 React 19 + Vite SPA | HTTP `/api` |
| `docker/`、`devops/` | 双进程容器；ansible 部署 + Grafana provisioning | — |

## 组合模型

引擎是 `cordis-meta`：context、纤程（fiber，可逆的激活树）、服务存储和事件总线。`src/progress/kernel/` 承载 progress 在其上添加的部分：

- **类型化服务键** —— `service.py` 的 `Definition`/`Service`；提供方纤程达到 ACTIVE 后，能力以 `ctx.<name>` 被消费。
- **校验的事件规格** —— `events.py` 的 `declare_event(name, mode=...)`；触发一个从未声明的事件会显性失败。
- **Boot** —— `boot(entries)` 把每个 `Entry` 挂载为纤程，把树推进到不动点（`settle_tree`），随后 `assert_active` 在任一纤程未达 ACTIVE 时抛出 `BootError`，携带逐纤程诊断（状态；pending 纤程缺失的服务名）。退出时按逆序销毁树。部分启动永远不会静默通过。
- **补丁行** —— `patches.py` 的 `Row`/`Patch`/`PyExpr`：组合即数据，`config`/`disabled` 表达式针对合并后的配置求值。

`src/progress/runtime/` 是应用自身的插件层。`compose_base` 是排序知识的唯一真源，以服务依赖而非顺序代码表达：十三个条目（db、config、telemetry、telemetry-logfile、telemetry-otel、telemetry-bugsink、ai、i18n、git-proxy、auth、http、notifications、scheduler）。`compose_serve` 追加 API 外壳（integrations、runner、scheduled-run、webserver）；`compose_users` 只启动 db。条目 id 是冻结契约——补丁层按 id 定位行；设计决策见[内核 RFC](../.agents/rfcs/implemented/architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md)。

两个入口启动同一棵树。`progress run` 启动一次性流水线树（base + integrations + runner）跑一轮；API 的 ASGI lifespan 启动 `compose_serve`。CLI 入口 `cli/core.py` 是薄封装——`boot(rows)`，然后 `kctx.runner.run_once()`。

## 运行流水线

流水线是一个事件目录（`runtime/catalog.py`），由 runner 服务（`runtime/runner.py`）驱动；横切策略以监听器挂接，而非修改流水线代码：

| 事件 | 模式 | 含义 |
|---|---|---|
| `run/started` | emit | 运行开始；payload 给出集成名单 |
| `integration/pre-run` | waterfall | 策略可否决（`vetoed`）单个集成 |
| `integration/post-run` | parallel | 单个集成的运行结果就绪 |
| `integration/registry-changed` | emit | 注册表成员变化（插件增删）；消费方重推导状态 |
| `report/assemble` | waterfall | 单个集成的报告组装（AI 标题/摘要、词数预算、i18n 在此挂接）；策略可变换或拒绝 section |
| `report/generated` | emit | 落库、MarkPost 发布、RSS 生成在此监听 |
| `notification/build` | serial | 目标集成是唯一作者：从自己的 `RunResult` 与报告输出填充累加器 payload |
| `notification/dispatch` | parallel | 各渠道发送；并发派发互不排斥 |
| `run/completed` | emit | 最终 `RunOutcome`（退出码 0/1/2，`cli/outcome.py`） |

触发粒度是流式：integration/report/notification 三族事件随每个主体完成即触发，先完成的集成先出报告、先派发。屏障式消费（对全部内容做摘要）是一个累积式策略监听器，而非 runner 模式。

## 集成协议

`src/progress/integrations/base.py` 定义五个职责严格的生命周期钩子：`setup`（接收共享依赖）、`sync`（配置 → 状态调和，不发生外部抓取）、`run`（拉取外部数据、对状态做 diff、AI 分析、落库）、`build_notification`（创作本集成的聚合通知；默认实现不产出）、`teardown`。`RunResult` 携带两个消费方不同的通道：`reports` 进入报告流水线（聚合渲染、AI 标题/摘要、落库、可选 MarkPost 发布）；`events` 是业务记录（快照、检查点、可观测性），永不派发到通知渠道。

注册经 `@register("<name>")` 加 `importlib.metadata` entry_points 发现（group `progress.integrations`），第三方包无需改动核心即可注册。每个集成是自包含包：`config.py`（pydantic，`extra="forbid"`）、`models.py`、`tracker.py`，以及自己的 `migrations/`、`templates/`、`locales/`、`prompts/`。

## 调度与热重载

调度在进程内运行。调度器条目（croniter）随基础树发布；scheduled-run 消费者按数据库配置的 `core.schedule.cron` 把其触发转为流水线运行（`PROGRESS_SCHEDULE_CRON` 是容器兼容回退）。容器以 all-in-one profile 跑单个 API 进程——没有外部 cron 守护。

组合无需重启即可变更，分四层（`runtime/composition.py`、`dev_reload.py`、`plugin_install.py`）：L0 `reload_config` 重新合并分层配置，只重启读取了发生变更的 `CoreConfig` 字段的行（每行声明所读字段；保存插件段只重启对应集成）；L1 `recompose` 重读补丁层并做事务性 diff——重激活失败即回滚；L2 是开发态模块热替换（`progress serve --dev-plugin-watch`）；L3 是第三方插件安装（`progress plugin add`，uv 装入 `<state_home>/plugins/`，激活即一次 recompose）。内置 profile 层（`runtime/profiles/`：base、run、serve、all-in-one）与用户补丁（`<state_home>/composition/user.patch.toml`）只调整结构——`disabled`/`inject`——因为业务配置存于数据库配置命名空间。

## 命名规则

领域动词是 `run`、`sync`、`setup`、`teardown`、`dispatch`、`analyze`——不用 `check`、`process`、`handle`。结果类型以 `Outcome`、`Result`、`Payload`、`Event` 结尾；创作通知的钩子是 `build_notification`。用户不会改的调优值是领域模块常量（`GIT_TIMEOUT`、`HTTP_TIMEOUT`、`AI_RETRIES`、`MAX_INCREMENTAL_COMMITS`）——不进配置，也不设共享 `consts.py`。

## 新行为的归属

新集成为 `src/progress/integrations/<name>/` 下的自包含包，经 `@register` 注册；新配置项从 `src/progress/config/root.py`（或集成自身的 `config.py`）的 pydantic 模型开始，随后重新生成 OpenAPI 契约与示例 TOML。新模型放 `src/progress/db/models/`（或集成自己的）并附迁移；新 HTTP 路由放 `src/progress/api/routes/`；集成的报告模板在它自己的 `templates/`，聚合流水线模板在 `src/progress/cli/reports/templates/reports/`；新通知渠道放 `src/progress/cli/notifications/channels/`；新流水线策略做成事件目录上的监听器。Agent 工作流指引放 `.agents/skills/`，决策理由按 [RFC 规则](../.agents/rfcs/README.zh.md)放 `.agents/rfcs/`。文档放置规则见[文档标准](AGENTS.md)，配对契约见[双语文档契约](i18n/README.zh.md)。

贡献者入口见 [development.zh.md](development.zh.md)。
