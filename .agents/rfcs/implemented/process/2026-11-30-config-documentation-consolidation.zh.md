# RFC: 配置文档整合进 docs/config；示例文件由 schema 生成

Status: implemented

[English](2026-11-30-config-documentation-consolidation.md) | 中文

## Problem

配置系统的设计写了两遍——spec 02（`specs/redesign/02-config-system.md`，权威设计契约）与 `docs/config.md`/`docs/config.zh.md`（用户参考）——两者彼此漂移，也都漂移于代码。`docs/config` 记载了模型中从未存在的 repo lookback 字段（`max_reenabled_lookback_commits`、`reenabled_stale_days`）、已退役的 changelog 解析器枚举（`html_chinese_version`）、加载器并未兑现的 env 优先级声明（已由[优先级 RFC](../bug-fix/2026-11-30-config-env-precedence.zh.md) 修复），以及随每次模型变更而腐烂的手写字段目录。spec 02 则带着一张取值已错的代码常量表（`GIT_TIMEOUT`）、一个从未构建的 `validate_feature_availability()` 助手，以及缺失一半已上线字段的配置清单（`auth`、`schedule`、`github.proxy`、`analysis.base_url`、`feed`、`v2ex`）。改任何配置键都要在四处手写目录里同步。

## Decision

**文档只有一个家。** `docs/config.md` + `docs/config.zh.md` 承载配置系统的设计与行为；spec 02 文件退役为指向它的占位存根，`00-overview.md` 索引行标注退役。文档陈述的设计——两类所有者拆分、零配置降级、明文机密往返、内部字段保护——仍是记录在案的契约，即使实现暂时滞后；差距记入 Deferred，而不是在行文里悄悄改口。

**字段目录归模型所有。** `scripts/export_config_examples.py` 从 Pydantic 配置模型渲染 `config.example.toml` 与 `config.example.db.toml`：默认值、必填示例条目取 `Field(examples=...)`、注释来自 description、机密/枚举/取值范围提示来自 schema；每次渲染都会回读并对照同一批模型校验后才写出，且渲染是确定性的。已提交的示例是生成产物——绝不手工编辑。`--check` 把它们与 schema 比对，漂移即退出码 1。

**行文不再复述字段。** 合并后的文档把优先级、种子、调度语义链接到行为，把键与值指向生成的示例；模型变更之后只需重跑生成器。

## Testing

`tests/unit/scripts/test_export_config_examples.py` 钉住渲染契约：section 覆盖（core 加每个已注册集成）、Ansible 文件仅含 `state_home`、两份渲染都对照现行模型校验、确定性、必填字段无 examples 时拒绝、以及文件缺失/一致/漂移三种情况下 `--check` 的退出码。其中一个测试对已提交的仓库根目录运行 `--check`，模型变更而未重新生成示例时 pytest 直接失败。

## Deferred

记录在案而未在此修复的已知差距：

- 容器导出的是 `CONFIG_FILE`（Dockerfile、s6 run 脚本），而应用读取 `PROGRESS_CONFIG`，官方镜像里挂载的 `config.toml` 被静默忽略；修复涉及 `docker/Dockerfile` 与部署文档。
- `schedule.cron` 写入时不校验，坏存量值会让 serve 树启动崩溃（`CroniterBadCronError` → `BootError`）；feed section 使用的 `CronExpression` 校验器同样应该把守全局字段。
- `markpost.enabled=true` 而 `url` 为空，文档说是降级加警告，实际是在发布时抛 `ProgressException`，按运行错误上报（并上报 Bugsink）。
- `config.toml` 走完整 `CoreConfig` 校验，Web 类平铺键会被接受，违背"仅 Ansible 类"的契约。
- `specs/integrations/changelog.md` 仍列出已退役的 `html_chinese_version` 解析器枚举；本次未整合各集成 spec。
- `docker/docker-compose.yml` 的快速开始让用户把 `config.example.db.toml` 改名为 `config.toml`——照做会校验失败。
- `--check` 尚未接入 `scripts/check_drift.py`/CI；上面的 pytest 语料测试已强制同一不变量，但接入 drift 作业能在推送前暴露漂移。
- cron 表达式按进程本地时区求值（`TZ`，镜像固定为 `UTC`），而非 `core.timezone`；`timezone` 字段的描述仍声称它驱动调度。
- 零配置的 AI 门槛只检查 `analysis.provider` 与 `analysis.model`；`api_key` 为空不会禁用 AI 分析，与文档写的 provider/api-key 条件不符。
- `POST /api/v1/config/reload`、`GET|PUT /api/v1/config/language` 与 `POST /api/v1/config/notifications/test` 在 `docs/` 下没有任何文档。
- 过时的代码内文档字符串：`seed_from_file`（引用不存在的 `_validate_section`，声称 core 不经校验直接透传）、`ConfigSectionResponse` 与 `LanguageUpdateRequest`（仍描述掩码机密）。
- `docs/deployment.md` 仍按已退役的 supercronic cron 路径描述 `PROGRESS_SCHEDULE_CRON`。
- CLI 命令的 `--config` 默认为 `config.toml`，文件缺失时退出码 2；零配置路径（无配置文件）只能经 ASGI 入口到达。

## Alternatives considered

**保留两份文档，靠评审同步。** 败因：靠评审同步正是产生本次所修漂移的原因——重复的设计行文加四份与模型脱节的手写字段目录。

**直接从 schema 生成文档本身。** 败因：行文需要叙事（优先级、种子语义、降级行为），不是渲染出来的字段转储；示例文件才是用户真正复制的产物，而且把字段转储挡在双语文档之外，也就挡在了配对门禁"代码块逐字节一致"的契约之外。

**退役 `docs/config`，让 spec 作唯一载体。** 败因：spec 树是设计契约，受仓库的 spec 编辑规则约束且非双语；面向用户的配置指引属于 `docs/`，由配对契约保证英文与中文同等权威。

## Consequences

- 每类配置事实只有一个家：文档拥有设计与行为，模型拥有字段，生成器拥有示例，RFC 拥有决策。
- 字段目录不再可能静默腐烂：模型变更而未重新生成示例会让 pytest 失败。
- spec 02 不再声称它并不维护的权威；读者直接落到一份当前语言下的现行文档。
