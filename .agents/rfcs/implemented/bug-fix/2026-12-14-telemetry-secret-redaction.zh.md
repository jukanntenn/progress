# RFC: 遥测密钥在每个 sink 以及 git 错误源头脱敏

Status: implemented

[English](2026-12-14-telemetry-secret-redaction.md) | 中文

## Problem

GitHub token 随带鉴权的克隆 URL（`https://x-access-token:<token>@github.com/…`）一起传递，并以明文到达了四个 sink。`clone()` 每次首次克隆都把该 URL 以 DEBUG 级别写进 `progress.log`。克隆失败时抛出的 `CommandException` 引用了完整命令行，repo 集成又把它记为 warning：进文件、进控制台，在 OTLP 模式下还进远端日志库。同一个异常穿过了一个 span，被记录为 exception 事件并写进 status。经 `report_severe` 上报时，它的消息原样穿过了 Bugsink 的 `before_send` 钩子。

redesign 的密钥脱敏设计只覆盖一种形态：密钥名下的值，或恰好整个就是带凭据 URL 的字符串。嵌在一句话里的带凭据 URL 被直接放行，标准库记录带着未脱敏的属性进入 OTel 日志信号，该设计要求的 span 属性过滤没有任何实现，而且端口不是数字时 URL 检查会抛出 `ValueError`。

第二次泄漏两条规则都不沾边：`OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<token>`——git 子进程的环境，在 fetch 失败时作为 `_run_git` 的帧局部变量被捕获——以明文到达了 Bugsink。键名不含任何标记，值也不是 URL 的 userinfo。

第三次泄漏是放在 URL 路径里的密钥。三个已配置的 URL 把 token 放在路径段里——Feishu webhook（`open-apis/bot/v2/hook/<uuid>`）、Uptime Kuma 推送 URL（`/api/push/<token>`）与 markpost 发布 URL（`mpk-<key>`，SDK 把它当作请求路径直接提交）——httpx 面包屑把每一个都完整记了下来：URL 在 `data.url`，查询串在旁边的 `http.query`。键名 `url` 不含任何标记，token 也不是 userinfo，于是 `before_send` 原样放行。

## Decision

**一条脱敏规则，`scrub_secrets`。** 密钥名下的值变为 `[REDACTED]`：sentry-sdk 的拒绝名单（`DEFAULT_DENYLIST`）、`webhook_url`、`dsn`，以及任何包含 `token`、`secret`、`password`、`api_key` 或 `apikey` 的名称。字符串里每一个 `://` URL 的凭据（`user:password@`）都会被剥离，不论该 URL 位于字符串的什么位置。剥离用的是扫描而不是正则表达式——`str.find` 定位每个 `://`，该段在第一个 `/` 或空白处结束，`str.rfind` 取最后一个 `@`——每一步都只扫过一段互不重叠的区间，对格式错误的输入也不会抛异常。嵌在字符串值里的凭据会就地脱敏：`Authorization` / `Proxy-Authorization` 头或头列表条目（整个值，含 `Basic abc` 的形态）、纯文本或百分号编码形式的 `Bearer` token，以及 `token=` / `api_key=` / `secret=` / `password=` 形式的赋值。替换只在字符串含有触发词之一时才执行，因为每条日志事件与每个 span 属性都要经过这里。

**已配置的密钥先登记，再无论出现在哪里都脱敏。** `register_secrets` 在读取配置的地方登记密钥，因此每个来源以及重载都被覆盖：`CoreConfig.model_post_init` 看到 `SecretStr` 字段（webhook 与发布 URL），`get_config`、`get_all_config` 与 `set_config` 按键名看到 DB 各段（插件的 `api_key`），`push_run_heartbeat` 看到环境变量里的推送 URL。一个 URL 登记两次——整个 URL，替换为它的 origin 与公开路径、其中每个 token 段隐藏；以及每个 token 段（八个及以上字符且含数字）单独登记——于是带着查询串重复该 URL 的面包屑保留为 `https://host/api/push/[REDACTED]?status=up`，裸 token 也会被隐藏。已登记的密钥在 URL 剥离之前替换，所以带 userinfo 的已登记 URL 依然能匹配；更长的密钥先应用，因此任何密钥都不会留下另一个密钥的尾巴。短于八个字符的值与全星号的掩码不登记：作为密钥太短，安全地隐藏又太常见。

**每个 sink 都在 sink 侧脱敏。** structlog processor 链覆盖文件与控制台 sink；`OtelLogHandler` 对每条记录的 body 与属性脱敏，不管记录由哪个生产者构造；Sentry 的 `before_send` 钩子对每个事件脱敏；交给 `observe_span` 与 `record_business_event` 的属性在记录之前脱敏。

**异常消息在构造处脱敏。** `_run_git` 在抛出前对命令行与 git 的 stderr 脱敏，`clone()` 的日志行不引用这个 URL。git 子进程的环境在调用处构造（`_subprocess_env`），而不作为 `_run_git` 的局部变量保存：`CommandException` 会连同帧的局部变量一起被捕获到 Bugsink，而环境里带着 OTLP 与 Bugsink 的凭据。span 会逐字记录逃逸出它的异常，任何 sink 侧规则都触不到这段文本；span 这条路径只能在这里堵住。

**`OtelLogHandler` 跳过 OTel SDK 自身的 logger**（`opentelemetry.*`），使导出失败无法回流进它所汇报的信号。

## Testing

`tests/component/test_observability_wiring.py` 在一个全新的解释器里，于生产组合树上通过真实的 `clone()` 重放这次泄漏，覆盖 OTLP 模式与文件模式，并断言 `progress.log`、导出的日志记录、span 以及三个 JSON-Lines 文件中 token 出现次数为零。`tests/unit/test_scrub.py` 固定这条规则：消息里的 URL、IPv6 主机、非数字端口、路径中的 `@`、同一字符串中的两个 URL、拒绝名单中的名称、凭据值的头列表、头、JSON 与裸 `Bearer` 形态，以及这些替换放过的字符串。`tests/unit/test_git_run_redaction.py` 固定 `_run_git` 的三种消息、`clone()` 的日志行，以及失败的 `_run_git` 的帧不携带环境，`tests/unit/test_observability_wiring.py` 固定标准库字典与标准库消息在 handler 处被脱敏。

`tests/component/test_scrub_event_replay.py` 把一组生产面包屑——markpost、Feishu 与 Kuma 的 URL，旁边是一个 Miniflux URL 与两个 GitHub API URL——经 `scrub_event` 重放，密钥按生产的方式由 `CoreConfig` 与 `push_run_heartbeat` 登记，并断言没有任何密钥段存活，而每个公开路径与查询串都保留；第二个测试用捕获式 transport 把同样的请求送过真实的 httpx 集成与 `init_bugsink`。`tests/unit/test_scrub.py` 固定登记表——每个 URL 的两条登记、单独的 token、只在 URL 内部隐藏的纯字母 token、userinfo、长度与掩码下限、最长优先的顺序——`tests/unit/test_config.py`、`tests/component/test_db.py` 与 `tests/component/test_kuma_push.py` 固定三个登记点。

## Alternatives considered

**用一个 span exporter 给每个结束的 span 的副本脱敏。** 败因：它要手工构造 `ReadableSpan` 对象，而 SDK 文档写明这不是给用户用的；已记录的泄漏在源头就已堵住，而异常文本是 sink 侧规则唯一触不到的 span 内容。

**只匹配精确键名，即 sentry-sdk 自带 scrubber 的规则。** 败因：未列入名单的复合名（`my_token_field`）会被放行。没有任何调用点传入含标记的遥测键，所以过度脱敏只是假设，脱敏不足却不是。

**单条 lookbehind 正则表达式 `(?<=://)[^/\s]*@`。** 败因：一行写完，但它的最坏情况之所以是线性，只因为 lookbehind 断言把每个匹配起点都钉在 `://` 之后——这个论证需要读者自行重构，静态分析器则做不出来，CodeQL 因此把这一形态标记在不受控数据上（`py/polynomial-redos`）。扫描保住了同样的行为，并以结构表达同样的界：`str.find`、`str.rfind` 与一次单字符 `[/\s]` 检索各自只扫过一段互不重叠的区间。

**只保留 structlog 链里已有的那道脱敏。** 败因：它运行在生产者一侧，所以到达 `OtelLogHandler` 的标准库记录与穿过 span 的异常都会绕过它——正是这次泄漏用到的两条路径。

**用 askpass 或 credential helper 取代把 token 放进 URL。** 推迟，未否决：它还能让 token 在 git 运行期间不出现在进程列表里，但它会改变每次克隆的鉴权方式（redesign 的 git 客户端规范），而已记录的泄漏不需要它就能堵住。

**服务端脱敏。** 败因：Bugsink 不做服务端脱敏，而 collector 侧的处理器只能看到到达 collector 的数据——`progress.log`、控制台与 JSON-Lines 文件都不在其中。

**给凭据值也做一次 URL 剥离那样的扫描。** 败因：多个字面前缀、带引号和百分号编码的分隔符，以及可能含空格的值，构成的是一部语法，而正则表达式正是处理语法的工具；量词保持扁平且由互不重叠的字符类隔开，所以 CodeQL 要求的界依然成立。

**一条 `before_breadcrumb` 规则，只保留每个 URL 的 scheme 与 host。** 败因：它靠丢掉每个面包屑的路径来隐藏这三个 token，连说明是哪个请求失败的 GitHub API 路径也一起丢掉，而引用该 URL 的日志消息则原样保留。登记表只隐藏 token 段，其余全部保留。

## Consequences

- 一条规则覆盖四个 sink，并且只写在 `scrub.py` 一处：新 sink 调用 `scrub_secrets` 即可采用。
- 每个失败的 span 只带一个 exception 事件，其文本由生产者负责：凡是用可能带凭据的值拼消息的代码，必须在拼消息处脱敏。
- 子串匹配仍会把含有标记的无害名称（`max_tokens`）脱敏，`Authorization:` 之后继续的句子会丢掉直到下一个分隔符的尾部。
- 登记表只认识本进程配置过的值，由它们派生出来的值则不认识：八个及以上不含数字的纯字母路径段只在其 URL 内部隐藏，单独出现则不隐藏；服务返回的 token 不会登记；重载更改密钥后，旧值在进程生命周期内也保持隐藏。
- token 仍在克隆 URL 里，因此 git 运行期间它在进程列表中依然可见。
