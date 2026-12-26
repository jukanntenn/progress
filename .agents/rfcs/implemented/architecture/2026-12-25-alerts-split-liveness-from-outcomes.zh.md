# RFC: 告警把存活与运行结果分开

Status: implemented

[English](2026-12-25-alerts-split-liveness-from-outcomes.md) | 中文

## Problem

生产每次定时运行都为同样的失败告警，每次运行两遍：只要运行以非零退出码结束，Uptime Kuma 心跳就推 `status=down`，而 Grafana 的 "Pipeline run failed" 和 "Integration failed" 为同一件事一起触发。于是，一个带持续性失败源的流水线在两套系统里每天都像一次故障，而一次偶发失败（比如上游一次 502）和真正的故障报得一样响。本该捕获“调度器不再触发”的那条告警 "Pipeline silent" 在生产上根本无法触发：它拿 `progress.pipeline.last_success_epoch` 与预期间隔比较，而应用只在首次成功运行时才创建这个序列，生产从未完成过一次完全成功的运行。没有任何规则要求失败持续存在，所以每条规则的窗口独自决定了一次告警的含义。

## Decision

### Kuma 回答“调度器是否存活”，Grafana 回答“运行有没有完成任务”

scheduled-run 行把 Kuma 心跳作为存活信号推送。`status=up` 表示调度器触发了、运行被执行到了结束，不论退出码是多少；退出码写在推送消息里。`status=down` 表示流水线无法按配置运行：运行以退出码 2（`ConfigException`）中止，或者覆盖不变量发现有已挂载的集成不属于任何已 arm 的调度组。推送函数是 `push_run_heartbeat`，它的标志是 `alive`，名字即契约。某个集成是否成功只由 Grafana 负责——一个故障一个负责人，正如[监控 runbook](../../../../docs/monitoring.zh.md#alert-ownership) 所承诺的。

### "Pipeline silent" 读存储，而不是进程内存

scheduled-run 行为每个跑完的调度组运行计一次 `progress.pipeline.run.completed`，带上该组的 `schedule`、`integrations` 和 `exit_code`，并导出 `progress.pipeline.armed_epoch`，即本进程首次 arm 调度的时间。规则用七圈子查询取最近一个有运行完成的 5 分钟桶的年龄（`tlast_over_time`，平台 VictoriaMetrics 数据源能计算的 MetricsQL 滚动函数），所以重启无法重置这个信号，也不需要此前有过成功；在该历史里没有完成记录的调度组则从 `armed_epoch` 起算年龄。窗口不变，仍是该组导出的预期间隔的 1.5 倍加 30 分钟。

### 一种结果一条规则

"Integration failed" 保留原 uid，只在一个集成最近 26 小时内的每次运行都失败、至少两次、且最近一次也失败时才触发：下一次运行就修复的单次失败不再告警，持续失败的集成每次运行通知一次，而不是在平台 4 小时的重复间隔下一直处于触发状态。"Pipeline run failed" 通过 `deleteRules` 退役：退出码 1 必然是某个集成的失败，那条规则只是把它再报一遍。"Pipeline run aborted"（critical）覆盖退出码 2。其余规则不变。

## Alternatives considered

**保留结论式心跳，只重新调 Grafana。** 放弃的原因：心跳是这次审计中最吵的信号——预生产每天在一个成功的 feed 组和一个失败的全局组之间翻转两次，生产的监控项从未 up 过——而 Grafana 侧的任何规则都管不到它。

**在 arm 时把 `last_success_epoch` 置为 0，保留原规则。** 放弃的原因：每次重启都会重置该序列，除非先有一次运行成功，规则会在窗口内报 critical；生产每天运行两次，所以每次部署都会告警。

**把最近一次完成时间持久化到数据库并作为 gauge 导出。** 放弃的原因：指标存储已经保存了跨重启的完成历史；再留一份持久副本，只是为一个存储用一次查询就能回答的信号多维护一处一致性。

**在每条规则上加 `for:`，而不是设计新窗口。** 放弃的原因：对滚动窗口做即时查询，在整个窗口内都为真，所以 `for:` 只会推迟通知；它区分不了单次失败和持续性失败。

**在平台侧把已知失败静音，用静默时段或按项目的路由。** 放弃的原因：根策略和联系点属于平台，所有项目共用一套；一个项目若要靠静默才能忍受，说明是规则有问题，而不是路由有问题。

## Consequences

- Kuma 会把集成失败的流水线显示为 up，因为它的监控项不再评判结果；结论从推送消息里读，Grafana 规则是失败集成唯一告警的地方。
- 比一天两次更慢的调度，在 26 小时窗口里可能装不下两次运行，此时 "Integration failed" 只在窗口内落入两次运行时才告警。
- 静默规则依赖一个 MetricsQL 函数；没有 `tlast_over_time` 的存储需要换一种方式表达年龄。
- [Grafana 资产由本仓库拥有、验证并推送](../process/2026-12-06-grafana-assets-in-repo.zh.md) 保留所有权决定并列出当前的规则；[OTLP 可观测性接线](2026-10-04-otlp-observability-wiring.zh.md) 保留传输部分。
- 预生产不保留任何 Grafana 规则：它的失败只在仪表盘上可见，只要调度器在跑，它的心跳就是绿的。

## Testing

`tests/unit/runtime/test_scheduled_run.py` 用桩 runner 触发一次已 arm 的条目，钉住四种结果：干净的运行推 `alive=True` 并计 `exit_code="0"`；失败的运行计 `exit_code="1"` 且仍为存活；`ConfigException` 计 `exit_code="2"` 并推 down；覆盖漂移推 down 并记录两个业务事件。`tests/component/test_kuma_push.py` 对真实的本地服务器执行推送。`tests/component/test_check_grafana_provisioning.py` 钉住静态检查能读懂规则用到的子查询和多选择器形态，以及既被声明又列在 `deleteRules` 里的 uid 会被点名。
