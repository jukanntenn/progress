# RFC: Retire the redesign specs tree

Status: implemented

[English](2026-12-26-retire-the-redesign-specs.md) | 中文

## Problem

`specs/` 曾承载 redesign 的实现前设计契约——`redesign/00-17` 外加每个集成一篇——写于代码存在之前。此后每一篇 spec 都已落地，其内容也沿 [RFC（决策记录）契约](../../README.zh.md)早已划定的界线分了家：系统*是什么*归 `docs/` 与源码，*为何如此*归 `.agents/rfcs/`。这棵树于是成了无人认领的第三份副本。它游离于所有文档门禁之外——只有中文、没有预算、链接无人检查——并在代码继续演进之处漂移：API 规范要求无应用层认证，而认证子系统常驻；CLI 规范描述的是一个厚 `cli/core.py`，而它已是运行时 runner 之上的薄封装；容器规范仍在跑 supercronic；集成协议长出了第五个钩子。约六百行注释、docstring、模板与测试名称以 spec 的编号、章节、功能或任务代码作为权威引用，于是这些过时文本恰恰也是代码所指向的东西。

## Decision

这棵树被删除，本记录即其去向。现状由 [architecture.zh.md](../../../../docs/architecture.zh.md)承载——组合模型、流水线事件、集成协议、调度、命名——以及各领域页面；决策由下文点名的 RFC 承载；每篇 spec 的最后文本留在 git 历史里。

### Disposition of each spec

| Spec | 现状 | 决策 |
|---|---|---|
| 00 总览 | `PRINCIPLES.md`、architecture.zh.md | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md)、下文 Preserved rationale |
| 01 项目结构 | 根 `AGENTS.md`、architecture.zh.md | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 02 配置系统 | [config.zh.md](../../../../docs/config.zh.md) | [配置整合](2026-11-30-config-documentation-consolidation.zh.md) |
| 03 数据库 | [database.zh.md](../../../../docs/database.zh.md)、[migrations.zh.md](../../../../docs/migrations.zh.md) | [配置入库](../architecture/2026-06-26-config-database-single-source.zh.md) |
| 04 可观测性 | [observability.zh.md](../../../../docs/observability.zh.md)、[monitoring.zh.md](../../../../docs/monitoring.zh.md) | [OTLP 接线](../architecture/2026-10-04-otlp-observability-wiring.zh.md)、[单一接线点](../architecture/2026-12-14-observability-single-wiring-point.zh.md)、[密钥脱敏](../bug-fix/2026-12-14-telemetry-secret-redaction.zh.md) |
| 05 CLI | [cli-help.zh.md](../../../../docs/cli-help.zh.md)、`cli/outcome.py` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 06 集成插件 | architecture.zh.md、`integrations/base.py` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 07 git 与 HTTP 客户端 | `cli/git/local.py`、`cli/git/github.py` | — |
| 08 AI（人工智能）分析 | `cli/ai/agent.py` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 09 报告 | `cli/reports/pipeline.py` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 10 通知 | `cli/notifications/base.py`、`runtime/notifications.py` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 11 i18n | `utils/i18n.py`、[development.zh.md](../../../../docs/development.zh.md) | — |
| 12 API 服务端 | `api/`、[users.zh.md](../../../../docs/users.zh.md) | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md)、[部署 playbook 归属](../architecture/2026-12-20-deploy-playbook-ownership.zh.md) |
| 13 前端 | `web/AGENTS.md` | — |
| 14 容器 | [deployment.zh.md](../../../../docs/deployment.zh.md)、`docker/Dockerfile` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md)、[两级部署](../architecture/2026-10-03-two-tier-deployments-staging-oect-production-fn.zh.md) |
| 15 测试 | [testing.zh.md](../../../../docs/testing.zh.md)、[ci-cd.zh.md](../../../../docs/ci-cd.zh.md) | [文档语料门禁](2026-09-07-document-corpus-gates.zh.md) |
| 16 命名 | architecture.zh.md | — |
| 17 依赖清单 | `pyproject.toml` | [内核](../architecture/2026-08-31-cordis-kernel-plugin-architecture.zh.md) |
| 集成：repo、changelog、proposal、feed | `integrations/<name>/`、各自的 e2e 套件、[proposal_tracking.zh.md](../../../../docs/proposal_tracking.zh.md) | [changelog 代理抓取](../../proposed/bug-fix/2026-10-08-changelog-proxy-fetch.zh.md) |

「—」表示其留存的理由由该行点名的 docstring 或规则承载，而非某篇 RFC。

### Preserved rationale

四条设计规则、两个被否掉的方案与一个依赖版本钉，在别处无家可归，故保留于此：

- **约定优于配置；零配置。** 不提供任何配置时，组合以代码默认值启动；缺失的前提条件只禁用依赖它的那一个能力并记录事实，而不是退出。只要不传入配置路径，加载器就遵守这一点；CLI 各命令的 `--config` 默认为 `config.toml`，该文件缺失时拒绝启动（[config.zh.md](../../../../docs/config.zh.md)陈述的是加载行为）。
- **高内聚。** 每个领域包拥有自己的 models、migrations、templates 与 locales，只对外暴露接口；插件完全自包含。
- **YAGNI。** 尚无人在用的能力不做设计。总览里的"无认证"规则是后来被反转的那一条：认证子系统常驻（[users.zh.md](../../../../docs/users.zh.md)）。
- **安全默认。** 密钥脱敏、模板自动转义、Markdown 净化与非 root 容器一律开启，不可选。
- **两个入口包共用一个组合根——被否。** API 只读取已落库数据、从不触发跟踪；短命的 CLI 与长驻的服务器之间没有值得共用根的生命周期。
- **`contrib/`——被否**，让位给 `integrations/`：它暗示"可选的第三方代码"，而当时一切都是内置的。
- **aiohttp 钉在 3.11 以下**，以保证 GitHub API 路径上的 `aioresponses` mock 保持兼容。

### References

注释、docstring、marker 描述与测试名称去掉了指向这棵树的引用——spec 编号、章节号，以及各集成 spec 的功能与任务代码；曾倚赖某一 spec 小节的注释，如今自足或链接其现存归属。生成页面——`database.md`、`cli-help.md`、`config.example.db.toml`、`web/openapi.json`——由清理后的源头重新生成；根 `AGENTS.md`、`docs/AGENTS.md` 与 `web/AGENTS.md` 不再列出这棵树，也不再对其编辑设门。Tortoise 把每个模型的 docstring 记为表描述并固化在已应用的迁移里，因此五个集成的 `0001_initial` 迁移的 `table_description` 元数据被改为与清理后的 docstring 一致——schema 未动，且迁移记录器从不校验文件内容。

## Alternatives considered

**保留这棵树，并把每篇 spec 更新到与代码一致。** 败因：每篇 spec 都会变成一份只有中文的复述，复述代码、生成页面与 architecture.zh.md 已承载的事实，靠手工维护且游离于门禁之外——本次移除的漂移会随下一次重构卷土重来。

**把树冻结为历史归档。** 败因：一份仍要求无认证、仍带着 supercronic 边车的冻结副本，会误导任何把它当作设计来读的人；git 历史本身就是归档，而那些权威引用还会继续指向它。

**逐篇退役，每篇像 spec 02 那样留一个墓碑。** 败因：这本来就是同一个决定，却要二十二个占位文件、逐文件再做一次决定；一份带去向表的记录一次说清。

## Consequences

`specs/` 不复存在，根指令中对它的 ask-first 门禁随之取消。每个设计事实恰有一个归属——"是什么"归代码与 architecture.zh.md，"为什么"归 RFC——并且全部处于配对、链接与预算门禁之内。代价：redesign 的推理不再能作为一份文档通读；想读的人沿上面的表或历史去找。本记录保持 active，因为它是 Preserved rationale 中各规则的唯一归属。
