# 监控手册（Grafana · Uptime Kuma · 降级）

[English](monitoring.md) | 中文

本手册是 [`observability.zh.md`](./observability.zh.md) 的运维配套：在哪里查询遥测、哪一层负责哪个告警、如何验证回退有效。一个故障只有一个归属——同一层上没有信号被两处同时监视。

## 技术栈与查询入口

| 信号 | 存储 | Grafana 数据源 | 查询入口 |
|---|---|---|---|
| 指标 | VictoriaMetrics（`victoriametrics:8428`，NAS） | `victoria-metrics`（PromQL/MetricsQL） | 仪表盘 + Explore |
| 日志 | VictoriaLogs（`victorialogs:9428`，NAS） | `victoria-logs`（LogsQL） | 仪表盘（内嵌日志面板）+ Explore |
| 追踪 | Jaeger v2（`jaeger:16686`，NAS） | `jaeger` | 日志行 →「View trace in Jaeger」链接，或 Explore |

三者都由 NAS 上同一个 `otelcol-contrib` 前置承接（`192.168.5.57:4318`，bearer token 准入，fail-closed）。Grafana 位于 `http://192.168.5.57:3000/`（内网）/ `https://grafana.bytehome.fun/`（公网）。日常使用：**Dashboards → progress 文件夹 → 任选一块仪表盘 → 时间范围（右上角）+ env 下拉框（左上角）**。Explore 仅用于临时排查。脚本与 agent（智能体）可直接查询各存储的 HTTP API（VictoriaMetrics `/api/v1/query`、VictoriaLogs `/select/logsql/query`、Jaeger `/api/traces`）。

环境隔离靠同一套仪表盘加一个基于标准 `deployment.environment.name` 属性的 `env` 变量实现，绝不按环境复制一套。VictoriaLogs 数据源带有派生字段链接（`trace_id` → Jaeger），因此日志与追踪处处可以互相跳转，仪表盘内也不例外。

## 仪表盘（`progress` 文件夹，由本仓库供给）

| 仪表盘 | 回答的问题 |
|---|---|
| progress Overview | 服务是否健康、是否在交付？运行结果、已交付的报告与通知、API 健康度、距上次成功运行的时长与预期间隔的对照、WARN 与 ERROR 日志 |
| progress HTTP | UI/API 服务得好不好？按路由的请求数、p95 延迟与状态码——运行期间的 SQLite 争用会在这里现形 |
| progress Pipeline & Integrations | 核心工作负载干完活了吗？各集成的结果与耗时、AI（人工智能）/git 依赖健康度、静默失败、按渠道的通知、集成 ERROR 日志 |
| progress Runtime & Telemetry | 进程与遥测管线本身还好吗？内存、CPU、线程、锚点序列新鲜度、ERROR 日志 |

仪表盘、告警规则及其联系点都是本仓库中的文件：只能在 `devops/ansible/files/grafana/provisioning/` 下编辑，Grafana UI 对它们只读。操作步骤见[修改 Grafana 资产](#changing-grafana-assets)；决策记录见 [Grafana 资产由本仓库拥有、验证并推送](../.agents/rfcs/implemented/process/2026-12-06-grafana-assets-in-repo.zh.md)。

## 告警归属

| 层 | 归属 | 信号 |
|---|---|---|
| 边缘/源站可用性 | **Uptime Kuma**（`192.168.5.50:3001`） | Web UI 探针、`/readyz` 探针（能感知数据库）、流水线心跳（push） |
| 主机资源 | **Beszel**（既有设施，不在本文范围） | 磁盘/内存/CPU/agent 掉线 |
| 应用、业务、流水线、遥测管线 | **Grafana 托管告警**（`progress` 文件夹，`progress-pipeline` 与 `progress-runtime` 组，1m） | 下表告警 |

只有生产环境有告警规则。Staging 写入同一组存储，其仪表盘通过 `env` 变量可用，但不会有任何告警发送。每条规则自带接收器——`progress-alerts` contact point，邮件 → mailrise → 飞书——并链接到下表的面板；查询与阈值只存在于 [`progress-rules.yaml`](../devops/ansible/files/grafana/provisioning/alerting/progress-rules.yaml)。

| 告警 | 级别 | 去哪里看 |
|---|---|---|
| Pipeline silent | 严重 | Overview 的「Hours since last successful run vs expected gap」。「Failed runs」显示失败的运行；那里平坦为零则是调度器停了。该规则需要有一次成功记录——从未成功过的部署由 kuma 的流水线心跳兜底 |
| Pipeline run failed | 警告 | Overview 的「Failed runs」，按退出码：1 表示某个集成失败，2 表示配置错误中止了运行 |
| Integration failed | 警告 | Pipeline & Integrations 的「Integration outcomes」以及失败集成的 ERROR 日志 |
| Pipeline degraded | 警告 | Pipeline & Integrations 的「Silent failures by event」：报告仍在产出，`event` 标签指明被吞掉的是什么 |
| Report notification failed | 警告 | Overview 的「Notifications」，按渠道 |
| Telemetry gap | 严重 | Runtime & Telemetry 的「Telemetry freshness」：应用 → collector → 存储链路已断。应用本身是否存活看 kuma 的探针 |
| HTTP 5xx | 警告 | progress HTTP 的「5xx responses by route」 |
| ERROR log burst | 警告 | Runtime & Telemetry 的「Recent ERROR logs」，再顺着追踪链接查下去 |

## Uptime Kuma 监控项

每环境一个组（`progress · staging`、`progress · production`），各叶子监控项带 `env:` / `service:progress` / `layer:` 标签：

| 监控项 | 类型 | 含义 |
|---|---|---|
| `progress · stg · web ui (origin)` | HTTP GET `/` | 从外部可达 Caddy + SPA + 代理链 |
| `progress · stg · readiness (origin)` | HTTP GET `/readyz` | 同上且数据库能应答（`SELECT 1`）；两项都红 = 进程/主机问题，仅此项红 = 数据库问题 |
| `progress · {stg,prod} · pipeline heartbeat (push)` | push | serve 进程推送每次运行的判定结果（`status=up/down`、msg）；推送窗口取监控项的心跳间隔（86400 秒）——尽力而为，kuma 的静默检测是兜底 |

推送 URL 是 vault secret（`kuma_push_url`，纯 URL——查询串由应用自行追加）。`PROGRESS_KUMA_PUSH_URL` 为空则完全禁用推送。

已知结构性风险，如实记录：kuma 单实例跑在 oect 主机上；该主机一死，可用性监控即全盲，Grafana 的遥测断流规则与 Beszel 是交叉校验。迁移/双开 kuma 属基础设施演进，不是 progress 的问题。

<a id="changing-grafana-assets"></a>

## 修改 Grafana 资产

仪表盘、告警规则和联系点都是 Grafana 的文件供给。Grafana 每 30 秒重新扫描仪表盘文件，但只在启动时读取告警树，租户无法热重载。一个格式错误的文件就会让共享的 Grafana 对所有租户停止服务，因此本仓库对供给树设了三道关卡。

1. 在 `devops/ansible/files/grafana/provisioning/` 下编辑供给树，然后运行 `uv run python scripts/check_grafana_provisioning.py` 做静态检查：schema 键、仅限生产环境的选择器、面板与 runbook 链接。供给从不删除规则，改名或删除的规则会一直加载着，直到其旧 uid 被列入 `deleteRules`。
2. 用 `ansible-playbook devops/ansible/grafana.yml` 推送。play 先用平台自身的镜像在供给树上启动一个一次性 Grafana，镜像没有恰好加载的内容一律不写入；仪表盘在 30 秒内生效。
3. 加上 `-e grafana_restart=true` 即可在同一次运行中重启共享的 Grafana 来应用告警，否则留待平台下次重启。若在 [`devops/ansible/host_vars/hs1.yml`](../devops/ansible/host_vars/hs1.yml) 中以 `grafana_api_token` 入库了一个 Viewer 角色的 Grafana 服务账号令牌，play 随后会验证平台加载的内容与本仓库的供给树完全一致，并等待每条规则都无错误地完成一次求值。

## 降级演练（接线变更后执行）

1. **collector 中断**：在 NAS 上执行 `docker stop otelcol`。预期：progress 容器不受影响（不重启、不卡死）；`progress.log` 本地继续增长，其中 SDK 导出失败记为 WARNING；`docker start otelcol` 后数分钟内遥测恢复，无需重启 progress；遥测断流告警触发过并已恢复。
2. **模式回退**——在未设置 `progress_otlp_token` 的情况下重新部署：compose 守卫丢弃 OTLP 块，应用重新写 `data/observability/*.jsonl`（文件模式是默认行为，不是代码路径变更）。
3. **心跳关闭**——以空的 `kuma_push_url` 部署：调度器记一条日志后跳过推送，无报错。
4. **告警规则变更**——[修改规则](#changing-grafana-assets)之后，playbook 的验证步骤会报告每条求值失败的规则。本该触发却没有触发的告警，是 [`progress-rules.yaml`](../devops/ansible/files/grafana/provisioning/alerting/progress-rules.yaml) 里的查询或阈值问题，而不是路由问题：每条规则自带接收器。

<a id="triage-path"></a>

## 排查路径

症状 → 面板 → 日志 → 追踪：打开相关仪表盘，读 stat 行（是什么），扫内嵌日志面板（哪个组件，看 `event` 字段），在可疑行上点「View trace in Jaeger」（为什么，逐 span 耗时）。可用性类症状则从 kuma 入手。带完整堆栈的错误无论如何都在 Bugsink（`http://192.168.5.50:8770/`）里；它是独立的第四通道。
