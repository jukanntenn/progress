# RFC: v2ex 主题改由 JSON API 获取，每个来源一次请求

Status: implemented

[English](2026-12-30-v2ex-json-api.md) | 中文

## Problem

v2ex 集成为每个配置的 tab 抓取 HTML 板块页（`/?tab=<id>`），并为每篇入选帖子抓取 HTML 帖子页（`/t/<id>`）。v2ex 位于 Cloudflare 之后，自 2026-12-26 起每次定时运行两者都返回托管质询：生产环境的 `PROGRESS-1` 与 `PROGRESS-2` 记录到带 `Cf-Mitigated: challenge` 的 `HTTP 403`，直连与经代理一样，于是该集成连续数日一无所获，且每次运行打开一个 Bugsink 议题。RSSHub 的 v2ex 订阅从未遇到这个问题：它的最热与最新路由读取的是公共 JSON API（`/api/topics/hot.json`、`/api/topics/latest.json`、`/api/topics/show.json`），除一个浏览器 User-Agent 之外别无所需。

## Decision

**每个来源一次请求，打到 JSON API。** `V2exClient.fetch_tab` 从 `/api/topics/hot.json` 读取 `hot`，从 `/api/topics/latest.json` 读取 `all`，其他任何 id 都作为节点从 `/api/topics/show.json?node_name=` 读取；`parse_topic_list` 把各项映射为 `RawTopic`。每一项都自带渲染好的正文（`content_rendered`），它产出的 markdown 与帖子页 `topic_content` 产出的一模一样，因此不再有逐帖请求，也不再有抖动。水位线、AI 分类、top-K 选择与报告均不变。

**`tabs` 写的就是 API 能提供的来源。** `hot`、`all`，或任意节点名（`jobs`、`create`、`tech`、`programmer`……），按 `[a-z0-9][a-z0-9_-]{0,63}` 校验；不存在的节点在抓取时以 v2ex 自己的消息失败（`HTTP 404 (Object Not Found)`），与错误的 changelog URL 同一处理方式。默认值为 `["jobs", "create"]`。小节的 `tab_url` 对列表指向 `/?tab=<id>`，对节点指向 `/go/<id>`。

**三个多节点 tab 退役，而不是拒绝。** `creative`、`city` 与 `r2` 各自聚合多个节点，没有对应的 API。仍列出它们的已存储配置可以通过校验——该配置的其余部分照常生效——`setup` 对跳过的 id 警告一次，`sync` 不为它们建行并移除旧行，`run` 不请求它们。

**被截断的节点列表会被报告，而不是静默。** 一个节点只列出固定数量的近期主题；当列出的每一篇都新于水位线——该列表与上一次运行不再有重叠——较早的新主题可能已在水位线之上被截掉。`run` 为该节点记一条 warning 并记录 `progress.v2ex.window_gap{tab, new}`。排行的 `hot` 列表、`all` 以及首次运行不触发。

**错误保持原有形态。** `429`/`503` 与网络错误经 `retry_async` 重试；`403` 与其他 4xx 抛出不重试的 `ProgressException`，并引用 Cloudflare 质询与 API 自己的错误消息；非 JSON 的响应体（以 200 下发的质询页）与 JSON 错误对象属于同一类失败。

## Verification

`tests/component/test_v2ex_client.py` 用 pytest-httpserver 提供各个端点，固定路由、重试的分界、被引用的消息以及 `proxy=` 关键字参数；`tests/unit/test_v2ex_parser.py` 读取一份经过脱敏的真实 `jobs` 节点响应捕获；`tests/component/test_v2ex_integration.py` 与 `tests/e2e/v2ex/` 在 JSON 响应上驱动整条管线，包括退役 tab 的路径与窗口断层信号。2026-12-29 对真实 API 的验证：客户端与解析器在直连与经代理两种情况下都读到了 `jobs` 与 `create`（各十篇，正文齐全）、`hot`（九篇）与 `all`（39 篇），不存在的节点回答 `HTTP 404 (Object Not Found)`。

## Alternatives considered

**保留抓取并击败质询**——浏览器级的 TLS 指纹、无头浏览器，或 `cf_clearance` cookie。败因：这是在一个站点并不向程序提供的页面上，与一家机器人检测供应商展开军备竞赛，而 API 正是该站点自己给出的入口。

**带个人访问令牌的 API v2**（`/api/v2/nodes/:name/topics`，可分页）。推迟，未否决：分页可以补上一个活跃节点的十篇窗口，但它让每次部署为同样的数据付出一个令牌，而对一日两次的摘要所关注的节点而言，这个窗口足够宽。

**为多节点 tab 保留 HTML 页面作为兜底。** 败因：兜底恰恰是会失败的那条路径，而且词表仍会承诺三个该集成无法交付的来源。

**把 `creative` 展开为其组成节点**（`create`、`ideas`）。败因：该 tab 的节点集合由 v2ex 随时可改，而想要分享创造的用户直接写 `create` 即可。

**在配置时拒绝退役的 id。** 败因：`_load_plugin_config` 对非法配置的回答是默认值，于是用户的整个 `tabs` 列表会静默变成 `["jobs", "create"]`——这正是显性失败原则所禁止的静默退化。

## Consequences

- 一次运行对每个配置的来源发出一次请求，对入选帖子不再发请求；v2ex 每 IP 每小时 600 次的限制与 120 秒的 CDN 缓存远在其上。
- 一个节点给出其最近创建的十篇主题，没有第二页；`hot` 是一份很短的排行列表（核对时为九篇）。两次运行之间新增超过十篇的节点，会在该次运行中丢掉较早的那些——`qna` 一天约五十篇，`jobs` 约五篇——而 `window_gap` 警告与事件会说明何时发生了这种情况。
- HTML 板块页按最后活跃列出五十篇；追踪键（`tab:jobs`、`tab:hot`……）不变，既有水位线得以沿用。因本次变更而改名的来源——`creative` 改为 `create`——从空水位线开始，会把它的前十篇报告为新主题。
- HTML 夹具与单元格解析器随其所测的抓取一同移除；把 `content_rendered` 转为 markdown 的，正是当初处理 `topic_content` 的那个脱敏器。
