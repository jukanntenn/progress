# RFC: 一次失败只进一个 Bugsink 事件，格式探测不进

Status: implemented

[English](2026-12-29-one-bugsink-event-per-failure.md) | 中文

## Problem

严重异常策略豁免探测与多格式尝试：属于正常业务逻辑链的 catch 不调用 `report_severe`。有两处违反了这条规则，且每次定时运行都会触发。

`UniversalChangelogParser.parse` 把 `parse_markdown_heading` 在 HTML 页面上抛出的 `ChangelogParseException` 上报了——这个异常正是"不是我的格式"的探测信号——而下一个策略 `html_generic` 随后照常解析了该页面。每一个 changelog 是 HTML 的 tracker 每次运行都产生一个 Bugsink 议题（`PROGRESS-6`、`PROGRESS-STAGING-6`），每个事件还把整个页面当作帧局部变量带走：三天里每个部署各六个事件，单个接近一兆字节，而 tracker 本身工作正常。

v2ex tracker 在抓取 tab 被拒时既调用了 `report_severe`，又以 ERROR 级别记了日志。logging 集成会把 ERROR 记录捕获为第二个事件，于是一次失败每次运行打开两个议题（`PROGRESS-1`、`PROGRESS-2`）；日志里的"possible ban"只是猜测：响应携带 `Cf-Mitigated: challenge`，即 Cloudflare 向客户端下发的托管质询，直连与经代理的答案相同。

## Decision

解析链内抛出的 `ChangelogParseException` 是一次未命中，而不是错误。已学习规则、每个内置策略以及 AI 提出的规则，都把它当作与空结果相同的结局处理：记一个 span 事件和一条原因为 `no_match` 的 `progress.changelog.strategy_failed` 业务事件（已学习规则为 `no_versions_matched`），然后链条继续。其他任何类型的异常——损坏的已存储规则、非法的正则表达式、解析器缺陷——仍经 `report_severe` 上报。

v2ex 抓取被拒与其他所有外部失败一样记为 WARNING；由 `report_severe` 捕获的异常就是那唯一的事件。当响应携带 `Cf-Mitigated: challenge` 时，`V2exClient` 点名原因：异常写作 `v2ex fetch tab jobs failed: HTTP 403 (cloudflare challenge)`，于是日志行与 Bugsink 议题说的就是响应头说的话。

## Verification

`tests/component/test_changelog_universal.py::TestProbeMissesAreNotSevere` 经真实链条重放一个服务端渲染的发布页——markdown 策略抛出，`html_generic` 返回版本列表，`report_severe` 从未被调用——并固定另外两处规则应用各自的未命中与会被上报的错误：不再匹配的已学习规则对损坏的已存储规则，不适用的 AI 提出规则对带非法正则表达式的规则。`tests/component/test_v2ex_integration.py::test_forbidden_tab_fetch_reaches_bugsink_once` 以带 Cloudflare 响应头的 403 作答，断言恰好一次异常捕获、零条 ERROR 记录、一条 WARNING；`tests/component/test_v2ex_client.py` 固定带与不带该响应头时的消息。

## Alternatives considered

**等所有策略都失败后只上报一次。** 败因：链条的最后兜底——AI 直接给出的版本列表——是正常结局，而"没有策略命中"已经是 `strategy_failed` 业务事件与 `changelog.path` span 属性——轨迹由 span 承载，Bugsink 不需要它。

**让策略返回空列表而不是抛出异常。** 败因：`parse_markdown_heading` 与 `apply_rule` 用抛出来区分"完全没有结构"与"有结构但没有版本号"，单元测试固定了这一契约；这一区分从不改变调用方的动作，所以在调用方一侧解读是更小的改动。

**保留 ERROR 日志，去掉抓取被拒时的 `report_severe`。** 败因：日志记录只带一条消息，而被捕获的异常带着能把 Cloudflare 质询与 IP 封禁区分开来的响应头与局部变量。

## Consequences

- HTML changelog 的 tracker 不再在每次运行时打开一个 Bugsink 议题；探测轨迹保留在 span 事件与业务事件里。
- 策略仍然上报的外部失败——失效的 changelog URL、被删除的仓库、宕机的 Miniflux——仍各自每次运行产生一个议题。这是策略在正常工作：对这批 Bugsink 议题的排查把每一个都追溯到了配置或基础设施原因。
- 改名后的 v2ex 消息会为抓取被拒打开一个新议题，而不是让 `PROGRESS-1` 与 `PROGRESS-2` 回归，这两个旧议题不再收到事件。
