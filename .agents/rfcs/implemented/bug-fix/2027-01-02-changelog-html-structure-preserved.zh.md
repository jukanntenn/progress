# RFC: changelog 的 HTML 源以 Markdown 保留结构

Status: implemented

[English](2027-01-02-changelog-html-structure-preserved.md) | 中文

## Problem

只要源页面是 HTML,changelog 版本的正文就会以纯文本进入报告。两条确定性 HTML 路径——内置的 `html_generic` 启发式,以及学习到的 `ChangelogRule` 的 CSS 选择器分支——都能正确定位版本块,但随后用 lxml 的 `text_content()` 读取每个正文节点,而它会把所有后代文本节点拼接起来:标题、列表项、代码和表格坍缩成以换行拼接的段落,嵌套的列表项更是无分隔地连在一起。AI 兜底向模型索要的是"该版本的正文文本",产出同样的形状。报告模板把这个字符串原样输出,于是通过 react-markdown 渲染报告的 Web UI 只剩段落可显示。Markdown 源(Keep-a-Changelog 的 `## [x.y.z]`)不受影响,因为它们的正文是原样切片的——这就是为什么缺陷只在 HTML 页面(例如某项目渲染出来的发布说明)上暴露。V2EX 集成早已用带白名单的 HTML → Markdown 转换器为帖子正文解决过同一个问题,但那段代码位于 `v2ex` 包内部,`changelog` 不跨集成导入就拿不到。

模板又加重了这一点:每个版本渲染成 `<small>🏷️ x.y.z</small>`,一个没有自己标题层级的徽标,于是版本在视觉上弱于其正文内部的 `###` 分类标题,也从不出现在页面的目录里。

## Decision

### 一个共享的转换器

`progress.utils.markdown.html_to_markdown` 是抓取到的外部内容唯一的 HTML → Markdown 路径。它从 `progress.integrations.v2ex.parser` 迁移而来,行为不变——nh3 标签白名单、markdownify 的 `convert=` 子集、`escape_misc` 文本转义以及 `language-*` 代码围栏回调仍是同一条三阶段链,因此不可信的标记永远不会以原始 HTML 重新出现在报告里。`v2ex.parser` 重新导出它,调用方和测试原样不动。

### changelog 正文永远是 Markdown

`parse_html_generic` 与 `apply_rule` 的 HTML 分支把每个正文节点转换(`lxml.html.tostring` → `html_to_markdown`)后以空行拼接;版本标题与其第一个兄弟元素之间的裸文本(标题的 tail)保留为一个段落。Markdown 路径不变。结构分析提示词现在要求每个 `description` 都是从内容复制的 Markdown——HTML 予以转换,绝不摘要或拍平——这样 AI 兜底不再是第二条拍平路径。

### 传输层独立成模块

抓取从 `tracker.py` 迁到 `progress.integrations.changelog.fetch`:`fetch_changelog` 执行一次尝试并返回 `(status, text)`;`ChangelogIntegration._fetch_text` 在其之上保留重试策略。[连接测试](../feature/2027-01-02-config-connection-tests.zh.md)通过同一个函数抓取,于是 `tracker` 与 `connectivity` 都只依赖 `fetch`,互不依赖。

### 版本是标题

`changelog_report.j2` 把每个版本渲染为 tracker 二级标题之下的 `### x.y.z`。`tracker._nest_body_headings` 用 `downgrade_headings(description, max_level=4)` 平移正文自身的标题,使正文的最高级标题落在 h4 或更深,无论源页面原来用的是什么层级;`downgrade_headings` 新增了 `max_level` 关键字,默认值 3 对所有既有调用方保持不变。版本现在出现在目录中(目录列出 h2/h3),分类标题不再压过它。出于同样的原因,`.prose-progress` 为 h4–h6 补充了样式。

### 目录标签是可见文本

`web/src/lib/reportToc.ts` 中的 `extractTocItems` 在计算 slug 之前,把链接、强调、代码段与内联标签语法折叠为读者看到的标签。此前的提取把原始标题文本同时用于显示和 github-slugger,于是带链接的 tracker 标题显示成 `[name](url)`,得到的 id 也与 rehype-slug 给渲染后标题的 id 不一致。

## Testing

`tests/unit/test_changelog_parsers.py` 固定:`parse_html_generic` 与 `apply_rule` 的两个 HTML 分支都保留标题、嵌套与有序列表、围栏代码块、表格和链接,把标题 tail 保留为段落,在下一个版本标题处停止,且绝不输出 script 或事件处理器。`tests/unit/test_markdown.py` 固定迁移后转换器的行为、转义与净化,以及 `max_level` 平移(含溢出时保持不变的守卫)。`tests/unit/test_v2ex_html_to_markdown.py` 原样通过重新导出运行。`tests/component/test_report_templates.py` 固定模板(tracker 的 h2 链接、`### x.y.z` 版本、版本之间恰好一个 `---`、没有 `<small>`),`tests/component/test_changelog_integration.py` 驱动一个 HTML tracker 走完 `setup` → `sync` → `run`,并固定报告载荷中标题嵌套到 h4,而通知事件保留解析时的正文。`src/lib/reportToc.test.ts` 固定标签折叠、围栏跳过与重复 id 的后缀。

## Alternatives considered

**从 v2ex 包导入 `html_to_markdown`。** 把自包含包布局刻意分开的两个集成耦合在一起;这个转换器描述的是对外部 HTML 的一种转换,而非 V2EX 的关注点,所以它的归宿是共享的 markdown 辅助函数。

**把转换器复制进 changelog。** 两份需要同步维护的白名单,恰恰是安全相关的净化链绝不能出现的漂移。

**先把整页转成 Markdown,再用 Markdown 解析器解析。** 版本检测会失去 DOM:`html_generic` 启发式与学习到的 CSS 选择器规则匹配的是标题元素和正文容器,扁平的 Markdown 转换两者都没有。

**保留 `<small>` 徽标并把它放大。** 徽标不承载标题语义:它进不了目录,在大纲中排在正文自身标题之下,而那正是读者扫视的层级。

**把 `parse_markdown_heading` 扩展到 `#` 与 `###` 版本标题。** 双井号规则是 Keep-a-Changelog 约定,并由 `test_one_hash_does_not_match` 固定;`_extract_version_number` 接受任何标题文本,因此匹配所有层级会把 `### Fixed` 变成一个版本。学习到的规则在 AI 兜底见过源之后本就匹配 `#{1,6}` 标题。

**通过 Jinja 过滤器在报告模板里做标题平移。** 其他集成都在 tracker 里、于构建 section 载荷之前平移标题;changelog 的 tracker 照做,让这条呈现规则与唯一需要它的模板住在一起。

## Consequences

- 报告持久化的是 Markdown,因此已存储的报告保留拍平后的文本;只有本次变更之后生成的报告携带结构。
- AI 兜底仍只看到页面的前 8000 个字符,对于正文超出该窗口的版本可能返回散文;提示词已要求 Markdown,而确定性路径——任何带版本号标题的 HTML 页面都走它们——从不拍平。
- 正文自身的标题若已横跨 h1 到 h6,则保持不平移,因为 `downgrade_headings` 拒绝部分平移;这样的正文可能渲染出高于其版本的标题。
- `ChangelogEvent.body` 携带解析时的正文,保留源标题层级;只有报告载荷做了嵌套。
- `tests/component/test_changelog_fetch.py` 从 `fetch` 导入传输层常量与解码辅助函数,并改为修补 `fetch._decode_response` 而非 `tracker._decode_response`。
