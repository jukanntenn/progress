# RFC: One owner for `app.state.ctx`: the lifespan publishes the root context

Status: implemented

[English](2026-12-26-webserver-published-fiber-context.md) | 中文

## Problem

路由经 `app.state` 触达组合，而 `app.state.ctx` 有两个写入方。API lifespan 在 `mount_initial` 之后把根 context 发布到这个名字下；`webserver` 条目的 `apply` 也给它赋值——赋的是该条目自己的 fiber 级 context，其 `inject` 为 `config`、`telemetry`、`http` 与 `authReady`。启动时 lifespan 的赋值在后，掩盖了这份重叠。L0 配置热重载会重新执行每个注入 `config` 的 `apply`，于是从第一次保存配置起，`app.state.ctx` 就是 `webserver` fiber 的 context；从它读取 inject 列表之外的服务会抛 `AttributeError`（"cannot get property … without inject"）。`POST /api/v1/config/notifications/test` 经 `getattr(…, None)` 读取 hub，把这个错误变成了 `None` 并回答 `no_channels`——而 hub 本身完好：每次重载都重建了它，通道也都正常注册。坏掉的从来不是 hub，而是路由通往它的路径，并且这次失败被报告成了一个良性的空结果。

## Decision

lifespan 是 `app.state.ctx` 的唯一写入方（`api/__init__.py`）：它只发布一次根 context，重载不会替换它。`webserver` 条目只刷新路由直接读取的那几个请求级值——`app.state.cfg` 与 `app.state.session`——不碰 `app.state.ctx`；其模块 docstring 写明了原因。测试通知路由改为无默认值地读取 `request.app.state.ctx.notifications`：在根 context 上，未提供的服务读作 `None`，因此 `no_channels` 这一回答只为该情形保留，访问违规则以错误浮现，而不再伪装成空的通道列表。

## Verification

`tests/component/test_config_notifications.py::test_channels_stay_reachable_after_a_live_config_reload` 经 `PUT /api/v1/config/core`（它会触发重载）启用 console 通道，随后断言 `app.state.ctx` 仍是已发布的根 context，且测试通知端点回答 `summary == "ok"`。本次变更之前，该测试以 `Context <webserver> is Context <root>` 失败。

## Alternatives considered

**让 `webserver` 条目显式发布根 context。** 败因：该条目并没有合法的根 context 句柄——它的 context 按设计就是作用域化的——且同一个名字仍有两个写入方，仅靠先后顺序区分。

**把 `notifications` 加进 `webserver` 条目的 `inject`。** 败因：为了一条路由而加宽一个条目的依赖，并且仍把一个 fiber 级 context 发布在一个被所有路由视为根的名字下。

**保留 `getattr` 默认值，只修写入方。** 败因：被吞掉的 `AttributeError` 正是把一处接线缺陷变成看似合理的 `no_channels` 回答的原因；同一类错误将继续不可见。

## Consequences

保存配置不再改变 `app.state.ctx` 是什么，因此保存之前从根 context 可达的每个服务，在保存之后依然可达。端点的契约更清晰：`no_channels` 意味着没有启用的通道，绝非"取不到"。需要在重载时刷新请求级值的条目遵循同一条线——刷新值，绝不刷新 context。
