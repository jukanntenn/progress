# 配置

[English](config.md) | 中文

Progress 按所有者把配置分成零交集的两类：部署者持有的基础设施配置放在只读的 `config.toml`，其余一切可由用户编辑的配置放在数据库 `config` 表，经 Web UI 或 API 编辑。两类永不重叠，因此一次部署不会覆盖用户的修改，Web UI 也碰不到基础设施——冲突在结构上不可能发生，无需字段级归属仲裁或 `managed_by` 元数据。这一模型背后的设计决策与被否掉的方案记录在[配置整合 RFC](../.agents/rfcs/implemented/process/2026-11-30-config-documentation-consolidation.zh.md)。

## 配置如何拆分

| 类别 | 归属 | 存储 | 挂载 | 内容 |
|---|---|---|---|---|
| **Ansible** | 部署者 | `config.toml` | 只读文件 | 仅 `state_home` |
| **核心 Web** | Web UI / 用户 | 数据库 `config` 表（`section="core"`） | 数据库（可写） | language、timezone、github、analysis、markpost、notification、observability、web、auth、schedule |
| **插件** | Web UI / 用户 | 数据库 `config` 表（`section=<plugin>`） | 数据库（可写） | 各集成自己的配置（`repo`、`changelog`、`proposal`、`feed`、`v2ex`） |

`state_home` 是唯一的基础设施键：所有运行时产物的根目录。其余路径全部由代码从它派生，不可配置：

| 派生路径 | 规则 |
|---|---|
| 数据库 | `<state_home>/progress.db` |
| 日志目录 | `<state_home>/logs/` |
| git 仓库 | `<state_home>/repos/` |
| 可观测性导出 | `<state_home>/observability/` |
| 插件 | `<state_home>/plugins/` |
| 组合补丁 | `<state_home>/composition/user.patch.toml` |

## 两个文件

### `config.toml`（Ansible 类）

**仅**承载 `state_home`，在 Docker 中以只读方式挂载：

```toml
state_home = "data"
```

环境变量 `PROGRESS_STATE_HOME` 覆盖该文件的值。

### `config.db.toml`（数据库种子，Web 类）

种子文件与数据库 `config` 表的布局互为镜像：每个顶层表对应一条 `section` 记录。把它放在 `config.toml` 旁边；启动时会将其导入数据库（见[种子导入](#seed-import)）。

两份示例文件——[`config.example.toml`](../config.example.toml) 与 [`config.example.db.toml`](../config.example.db.toml)——由 `scripts/export_config_examples.py` 从 Pydantic 配置模型生成；模型是键、默认值、合法取值与逐字段注释的真源。复制 `config.example.db.toml` 作为起点，不要手工编辑示例：当已提交的示例与 schema 脱节时，`uv run python scripts/export_config_examples.py --check` 会失败。

<a id="seed-import"></a>

## 加载与优先级

启动时按 **env > 文件/数据库 > 代码默认值** 的优先级逐层叠加：

- `PROGRESS_*` 环境变量（前缀 `PROGRESS_`、嵌套分隔符 `__`）位于一切来源之上，在每条加载路径上覆盖叶子键：`PROGRESS_GITHUB__GH_TOKEN` 只覆盖该键，同级其余值不受影响。
- `config.toml` 提供 Ansible 类的键（`state_home`）。文件缺失、解析失败或校验不通过都会以友好报错拒绝启动。
- 数据库提供 Web 类的键，优先于种子。

只要 `config.db.toml` 与 `config.toml` 同处一个目录，每次启动都会执行种子导入：

- **优先级**：`DB > seed > code defaults`。种子只填充数据库尚不持有的键，因此 Web UI 上的修改在重启后依然保留；环境变量位于两者之上。
- **全部 section** 都会导入：`[core]` 加上各插件 section（`[repo]`、`[changelog]`、`[proposal]`、`[feed]`、`[v2ex]`）；每个集成从数据库读取自己的配置。
- **校验**：每个 section 按各自注册的 Pydantic 模型校验；校验失败的 section 会被记录日志并跳过，单个坏 section 不会中断整个导入。
- **生产环境**：运维者必须确保 `config.db.toml` **不**存在——数据库是唯一真源，`.gitignore` 已排除该文件。日常设置经 Web UI 或 `PUT /api/v1/config/{section}` 修改。
- **测试 / 首次部署**：放置 `config.db.toml` 即可完成初始配置，无需操作 Web UI。之后再编辑种子只会填充数据库仍缺失的键。

运行时失败降级而不崩溃：数据库/种子合并失败时保留文件值并记录告警；`GET /api/v1/config` 遇到损坏的数据库行返回 422，绝不返回部分数据。

## 编辑配置

- **Web UI**：*配置*页基于 JSON Schema（`GET /api/v1/config/schema`）渲染 RJSF 表单，并经 `PUT /api/v1/config/{section}` 写入。
- **API**：`GET /api/v1/config` 以 `{core, plugins}` 形状**明文**返回所有 section——机密字段携带真实值，Web UI 用 `type="password"` 输入框做了掩码。`PUT /api/v1/config/{section}` 用该 section 的 Pydantic 模型（`extra="forbid"`）校验载荷，并写入规范化后的明文。**载荷就是整个 section**：部分提交会把同级字段重置为默认值。校验失败返回 422，数据库保持原样。
- **连接测试**：指向外部服务的配置节（`core`、`changelog`、`feed`、`repo`、`v2ex`）在设置工具栏提供*测试连接*。`POST /api/v1/config/{section}/test` 按当前编辑中的载荷校验——不保存任何内容——并通过运行时使用的客户端对每个已配置服务探测一次，逐目标报告状态、耗时与错误。通知通道仍由*测试通知*覆盖；见[连接测试 RFC](../.agents/rfcs/implemented/feature/2027-01-02-config-connection-tests.zh.md)。
- **种子文件**：编辑 `config.db.toml` 后重启；启动时重新导入。

机密字段（`gh_token`、`api_key`、`password`、`webhook_url`、`dsn` 以及 markpost 的 `url`）都是 `pydantic.SecretStr`：以真实明文存入受信任的内部数据库，并由 API 原样返回。浏览器把它们渲染为带显示切换的密码输入框；不存在掩码哨兵值——提交什么，就存储什么。`SecretStr` 使序列化输出保持掩码（`**********`），日志与异常上报永不携带真实值。

系统内部字段（`state_home`、`auth.secret_key`、`auth.initial_admin_password`）不出现在可编辑 schema 中，也不出现在 API 响应中；写入时始终保留其数据库值。

<a id="scheduling"></a>

## 调度

`schedule` section 驱动进程内的定时流水线运行：

```toml
[core.schedule]
cron = "0 6 * * *"   # daily at 06:00 local time; empty disables scheduled runs
```

- cron 表达式由 serve 树上的 `scheduled-run` 行经 `ctx.scheduler`（croniter）求值：本地时间；逐条目互斥（上一次运行尚未结束时到来的触发会被跳过并给出警告）；不补跑错过的触发。
- 变更即时生效：通过 API 写入该 section 即可重载调度，无需重启（L0）。
- 容器的 `PROGRESS_SCHEDULE_CRON` 环境变量是 `schedule.cron` 为空时使用的兼容回退；调度在进程内运行。
- config schema 声明了 `schedule_cron` 字段的集成可以脱离全局节奏：存储值非空时，会布防一条只运行该集成的专属条目，且该集成从全局组中排除——覆盖是替换全局节奏，而非叠加。空值继承全局调度；无效的存储值以警告降级为继承全局。首个采用者是 `feed`。

## 零配置

每个可选功能在缺少前置条件时都会优雅降级，系统绝不会因此拒绝启动：

- 缺少 `github.gh_token` → GitHub 跟踪（release 与 owner 发现）禁用并告警。
- 缺少 `analysis.provider` / `api_key` → AI 分析禁用；报告回退为默认标题。
- `markpost.enabled=true` 但 `url` 为空 → MarkPost 发布禁用并告警。
- 没有启用的通知渠道 → 跳过分发。

## 插件配置

每个集成拥有自己的 `config` 表 section（以 `Integration.name` 为键）。键、默认值、合法取值与逐字段注释见生成的 [`config.example.db.toml`](../config.example.db.toml)；下文只讲字段清单无法表达的行为。

### `repo`（section `"repo"`）

跟踪 GitHub 仓库与 owner，做 commit 与 release 分析。仓库条目接受 `owner/repo`、HTTPS、SSH 三种 URL 并规范化为规范的 HTTPS 形式；`track_commits` 与 `track_releases` 按仓库切换两类分析。

### `changelog`（section `"changelog"`）

监视外部 changelog 页面，每个 tracker 一条。`parser_type` 选择解析器（`auto` 自动识别格式；`markdown_heading` 与 `html_generic` 显式指定），`proxy` 把该 tracker 的抓取路由到独立的 HTTP(S) 代理，与 `core.github.proxy` 互不相干。

### `proposal`（section `"proposal"`）

启用内置提案种类（`eip`、`erc`、`pep`、`rfc`、`dep`），每种映射到其上游仓库。

### `feed`（section `"feed"`）

连接 Miniflux 阅读器；`base_url` 为空即禁用该集成（零配置）。跟踪哪些 feed 完全取决于 Miniflux 订阅列表（数据源驱动），因此该 section 只承载连接设置；逐 feed 的去重水位线存放在 `feed_trackers` 状态表中。`schedule_cron` 仅覆盖该集成自身的调度（见[调度](#scheduling)）；无效值在写入时以 422 拒绝。

### `v2ex`（section `"v2ex"`）

通过 AI 兴趣过滤扫描 V2EX 板块；`interest_profile`（或 `base_url`）为空即禁用该集成。AI 的 provider、model 与 key 来自 `[core.analysis]`。

## 不进配置的部分

用户几乎不会改的调参项——超时、重试次数、截断阈值、数据库 pragma——以代码常量存在，不进配置。每个候选项只问一个问题：部署者真的需要在运行时改它吗？意图、凭据与业务输入属于配置；实现细节留在代码里，与它约束的行为同处一处。
