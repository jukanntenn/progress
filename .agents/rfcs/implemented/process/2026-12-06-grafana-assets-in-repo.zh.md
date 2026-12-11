# RFC：Grafana 资产由本仓库拥有、验证并推送

Status: implemented

[English](2026-12-06-grafana-assets-in-repo.md) | 中文

## Problem

Progress 的 Grafana 资产——四块仪表盘、十二条告警规则和一个联系点——是放在可观测性 NAS 上的交接材料，位于本仓库所有门禁之外。对照 Grafana 13.2.1 的源码与文档审计后，可以看到失去门禁的配置会积累什么：有的面板查询应用从不产生的序列，一条告警对指标数据源执行了日志查询，多数规则监视的是按需创建的失败计数器——序列缺失既可能表示“健康”，也可能表示“从未运行”。Staging 不稳定的流水线持续触发告警邮件，一条规则因误诊而被暂停，每条导出的规则还带着约四十行默认值，使文件冗长、难读、难以修改。

平台本身也限定了修复的形态。Grafana 的文件供给没有试运行，并且一次性读取所有租户的文件：一个格式错误的文件会记录 `Failed to provision alerting`，并让 Grafana 在启动时对所有租户停止服务；其解码器（`pkg/services/provisioning/values/values.go`）会悄悄丢弃未知键。租户也无法热重载——重载端点只授予 Grafana 的服务器管理员角色（`pkg/api/accesscontrol.go`），任何服务账号令牌都不具备——因此租户的告警变更要到下一次 Grafana 重启才生效。

## Decision

供给树是唯一事实来源，位于 `devops/ansible/files/grafana/provisioning/`；`scripts/check_grafana_provisioning.py` 证明它能被加载，`devops/ansible/grafana.yml` 负责推送。

### 供给树只包含本项目拥有的内容

四块仪表盘挂在同一个文件 provider 下，八条告警规则分为两组，另有一个邮件联系点。每个 uid 和名称都以 `progress-` 开头，因为共享组织在租户之间没有其他隔离手段；租户文件只使用 `groups`、`deleteRules` 和 `contactPoints`——`policies` 与 `resetPolicies` 会替换整个组织的路由树。provider 沿用原有名称和文件夹，以便接管已存储的仪表盘，并设置 `allowUiUpdates: false`：UI 只读，由仓库决定。

### 规则针对结果告警，且仅针对生产环境

每条规则监视一个可观测的结果——运行失败、集成失败、调度未触发、运行时指标缺失、HTTP 5xx、ERROR 日志激增、报告通知失败——并使用 `noDataState: OK`，因此未被触发的失败计数器保持安静，而不会因序列缺失触发告警。每个指标选择器都带有 `deployment.environment.name="production"`；staging 根本没有告警规则，但仍可通过仪表盘的 `env` 变量查看。由于供给从不清理旧规则，退役的规则以 uid 形式列在 `deleteRules` 中。

### schema 保持最小

规则使用 Grafana 的简化路由：逐规则的 `notification_settings.receiver` 取代了平台上的 `service=progress` 路由，路由因此与被路由的规则放在一起。Grafana 会自行补齐的默认值（`execErrState`、`intervalMs`、`maxDataPoints`）不再书写，所有规则共用的块由 YAML 锚点承载。每条规则通过 `__dashboardUid__` 与 `__panelId__` 注解链接到对应面板，并链接到[监控运行手册](../../../../docs/monitoring.zh.md#triage-path)。

### 检查即门禁

`scripts/check_grafana_provisioning.py` 在三个层级上对照同一份声明状态。静态：依据 13.2.1 的结构体核对 schema 键、命名空间、仅限生产环境的选择器、时间范围、面板与 runbook 链接，以及 Grafana 会从自身环境变量展开的字段中的 `$`——由 CI 通过组件测试运行。冒烟：用平台自身的镜像启动一个一次性 Grafana 容器加载供给树，必须恰好加载声明的规则、仪表盘和联系点；playbook 在写入任何内容之前运行它。在线：重启之后对平台执行同样的对照，并等待每条规则都无错误地完成一次求值。

### 应用意味着重启

playbook 先过门禁，再逐文件推送，默认到此为止：仪表盘每 30 秒重新扫描，而告警要等到下一次 Grafana 重启。`-e grafana_restart=true` 会重启共享的 Grafana，并且当 Viewer 服务账号令牌以 `grafana_api_token` 入库时，随后运行在线检查。该令牌只读；没有它就跳过验证，play 会明确说明这一点。

## Testing

`tests/component/test_check_grafana_provisioning.py` 先固定已提交的供给树是干净的，再为每一类缺陷固定一条具名的发现——设置项拼写错误、缺少时间范围、缺少生产环境或 `service.name` 匹配器的选择器、被暂停的规则、`NoData`、租户文件中的平台键、命名空间之外的 uid、悬空的面板链接、不存在的 runbook 锚点、会被 Grafana 展开的 `$`、未知的接收器类型、启用 UI 编辑、被改名的 provider——以及规则实际使用的 PromQL 形态，并针对一个假 Grafana 验证在线对照能报告已加载状态发生偏离的每一种方式。冒烟容器需要 Docker，由 playbook 而非测试套件来执行。

## Alternatives considered

**用 Terraform、Foundation SDK 或 `gcx` 作为管理层面。** 落选：它们通过 Grafana 的 HTTP API 写入，构成与平台文件供给并列的第二个事实来源，而文件供给会在每次启动时覆盖经 API 写入的状态；平台自身——compose、数据源、根策略——仍由其所有者以文件供给。

**把资产留在运维仓库。** 落选：规则编码的是应用行为——指标名、退出码、调度间隔仪表——它们随代码变化，而在本仓库之外没有任何东西把两者绑在一起；这次审计展示的正是这种漂移的样子。

**以仪表盘生成器作为事实来源。** 落选：为四块紧凑的仪表盘引入一个构建步骤和一项漂移检查，而它们的 JSON 本来就是 Grafana 消费的格式。

**只做静态检查。** 落选：静态检查无法证明 Grafana 能在供给树上启动，而解码器悄悄丢弃键以及随版本变化的校验只在运行时才会暴露；冒烟容器耗时约十三秒。

**通过 HTTP 供给 API 应用。** 落选：对文件供给的规则发起任何 API 写入，Grafana 都会返回 `alerting.provenanceMismatch`，规则会因此分裂为生命周期不同的两个群体。

## Consequences

- 只有生产环境的告警会到达邮箱。Staging 上的失败在仪表盘上可见，但绝不会触发告警。
- 仪表盘或规则的变更是一次经过评审、由三层门禁把关的仓库变更，代价是两项本地要求：冒烟容器需要 Docker，立即应用告警需要重启共享的 Grafana。
- 静态检查固定了 Grafana 13.2.1 的供给 schema、其接收器类型以及平台的数据源 uid。平台升级若引入新的键，只需在一处扩展这些白名单；否则就是悄悄丢弃键——审计发现的缺陷正是这样一直不被察觉的。
- 在第一次成功运行导出 `progress.pipeline.last_success_epoch` 之前，“Pipeline silent” 无法触发，因为应用是按需创建该序列的。弥补这一缺口属于应用变更，而非规则变更。
- 两项清理留在平台所有者手中：共享 `contact-points.yaml` 中重复的 `progress-alerts` 块，以及 `policies.yaml` 中现已失效的 `service=progress` 路由。二者今天都是无害的——共享块与仓库中的内容一致，且供给会在其之后应用仓库的文件。
- [OTLP 可观测性接线](../architecture/2026-10-04-otlp-observability-wiring.zh.md)保留生产者一侧；其中“Grafana 供给位于本仓库之外”的表述由本 RFC 取代。
