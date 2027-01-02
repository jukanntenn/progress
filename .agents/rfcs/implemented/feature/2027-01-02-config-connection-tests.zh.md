# RFC: 已配置外部服务的连接测试

Status: implemented

[English](2027-01-02-config-connection-tests.md) | 中文

## Problem

配置节指向的每一个外部服务——changelog 的 URL、Miniflux 的 base URL 及其 API key、走代理的 GitHub 令牌、自定义的 AI 端点、MarkPost 实例——此前只能等下一次管道运行来验证。拼错的主机、错误的 key 或不可达的代理,会以 `partial` 或 `failed` 的运行结果出现在调度中,错误留在服务器日志里,而不是留在用户正在编辑的字段旁边。既有的唯一探测"测试通知"只覆盖通知通道,而且靠发送一条真实消息来工作。

## Decision

### 一个端点,作用于当前编辑中的配置节

`POST /api/v1/config/{section}/test` 接收 `{data}`——与 PUT 相同的信封——并在保存之前探测该载荷。载荷由 `validate_section` 校验,这个函数从 `set_config` 中提炼出来,使两条路径共享 null 归一化与 core 内部字段的回填;非法载荷返回与保存失败相同的 422,且不运行任何探测。不持久化任何内容。各探测并发运行;每个产出一个 `ConnectionTestResult`(`target`、`url`、`ok`、`status_code`、`elapsed_ms`、`error`),响应的 `summary` 为 `ok`、`partial_failure` 或 `no_targets`。该路由限速为每分钟十次,并为每个目标记录一条 `progress.config.connection_test` 业务事件。

### 探测与其客户端同在

`progress.config.connectivity` 拥有 `probe()` 辅助函数——时间预算、异常到结果的转换、密钥脱敏——以及 core 的探测:GitHub 经 `create_github_client` 调 `GET /user`;AI 提供商用生产环境 `_resolve_model` 构建的模型做一次只耗一个 token 的补全;MarkPost 走 SDK 客户端的 `health()`。与用户配置的服务打交道的集成,在其注册类上暴露 `test_connection = staticmethod(test_connection)`,实现放在自己的 `connectivity.py` 中:changelog 通过 `fetch_changelog` 对每个启用的 tracker 抓取一次;feed 调用 `MinifluxClient.me()`;v2ex 通过 `V2exClient` 抓取第一个板块;repo 用实时生效的 core 令牌与代理,通过 GitHub 客户端解析每个启用的仓库和所有者。它是类属性而非生命周期钩子,因为它作用于未保存的载荷,而不是实例已同步的状态。`connection_test_sections()` 由该属性推导,并随 schema 一起下发(`GET /api/v1/config/schema` → `connection_test_sections`),于是编辑器恰好在存在探测的地方显示按钮,而没有探测的第三方集成只是不被列出。

### 最廉价的真实请求,有界

每个探测都做一次运行时会做的事,预算 15 秒(AI 往返为 30 秒);探测自身不加重试,自带重试策略的客户端受预算约束。只探测已配置的目标:`base_url` 为空、tracker 被禁用或 `markpost.enabled = false` 都意味着没有目标,什么都没配置的配置节返回 `no_targets`。错误信息是经过 `scrub_secrets` 并把所有已配置密钥替换为 `[REDACTED]` 之后的异常文本;上报的 `url` 从不携带凭据——MarkPost 只上报协议与主机,路径即 post key。

### 编辑器

列于 `connection_test_sections` 的配置节在"测试通知"旁获得一个"测试连接"工具栏按钮。它发送表单的实时数据,因此用户边编辑边验证且表单保持干净;结果在对话框中打开,顶部是汇总横幅,每个目标一行(结果图标、HTTP 状态、耗时、URL、错误),`no_targets` 是一条信息提示,422 则与保存失败一样落到对应字段上。

## Testing

`tests/component/test_config_connection_test.py` 驱动真实应用:schema 宣告 `core`、`changelog`、`feed`、`repo`、`v2ex` 而不含 `proposal`;changelog 经 `pytest-httpserver` 对每个启用的 tracker 给出结果(成功、404、空正文、tracker 级代理、禁用跳过、未配置);feed 经本地模拟 Miniflux 的 `/v1/me`(正确与错误的 key、未配置);v2ex 板块抓取;repo 经 `aioresponses`(存在、404、缺少令牌);core(未配置、GitHub 200 与 401 且令牌不泄漏、AI 在 `TestModel` 上成功、AI 失败且 API key 被脱敏、MarkPost `health()` 且 post key 隐藏);以及各项守卫——非法或未知载荷返回 422 且不持久化,合法载荷也绝不持久化。`tests/unit/test_connectivity.py` 固定 `probe()`(成功时的状态码、异常文本、无消息时的类型名、URL 凭据与已知密钥的脱敏、超时)以及 `connection_test_sections()` 与注册表一致。`web/e2e/tests/report-navigation-and-connection-test.spec.ts` 在浏览器中覆盖页面接线。

## Alternatives considered

**只探测已保存的配置,不接收请求体。** 测试就得先保存;而要点恰恰是在表单仍打开时验证,所以端点接收编辑器当前持有的载荷。

**在每个 URL 输入框旁放一个"测试"按钮。** 只有 URL 往往不够——Miniflux 需要 API key,changelog 需要 tracker 级代理,`repo` 需要 core 的 GitHub 令牌与代理——而 RJSF 的逐字段接线要对每个字段重复一遍;一次配置节级调用、每个目标一行,统一覆盖所有服务。

**每个服务一个 `/test` 端点。** 一个想法却要 N 条路由和 N 个按钮;配置节本身已经命名了用户正在编辑的那组服务。

**像 `ui_group` 那样用每个集成的 `json_schema_extra` 标志宣告可测性。** 在探测之外再放一份声明,任其漂移;注册类上探测的存在就是唯一的真源。

**AI 探测用模型列表而非一次补全。** 各家提供方与 OpenAI 兼容代理是否暴露模型列表端点并不一致;只耗一个 token 的补全是唯一能同时证明提供方、模型、key 与 base URL 的请求。每次点击花费少量 token,由限速约束。

**让 AI 探测走 `run_extraction`。** 那条路径带着 600 秒超时、三次重试和全局 AI 信号量——是管道调用的形状,不是探测的形状;在同一个解析出的模型上新建一个 `Agent` 就足够。

**把通知通道也纳入。** "测试通知"已经端到端驱动每个启用的通道,而飞书 webhook 只能通过向它发帖来验证;再加一个含义重叠的按钮对谁都没好处。

**`POST /config/test/{section}`。** 避开了与 `/config/notifications/test` 同形,但读起来像是对集合的操作;`{section}/test` 才是面向资源的形式,`notifications` 不是配置节,且静态路由先注册。

## Consequences

- AI 探测每次点击花费少量 token、最多 30 秒;每分钟十次的限速约束了开销。
- 探测从服务器发起,因此验证的是服务器的网络路径——也就是管道使用的那条——而非浏览器的。
- GitHub 客户端探测保留客户端对瞬时错误的重试策略,受探测预算约束;网络不通时因此可能要几秒才报出结果。
- Miniflux 客户端抛出时只带响应里的消息,因此错误的 key 报出的是 `invalid credentials`,没有 HTTP 状态码。
- `set_config` 与测试端点共享 `validate_section`;将来对载荷归一化方式的修改会同时作用于两者。
- Bugsink 保持不探测:sentry-sdk 拥有自己的传输层,没有廉价的鉴权调用可用。
