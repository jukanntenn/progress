# RFC：CLI 帮助参考由 Typer 应用生成

Status: implemented

[English](2026-11-30-generated-cli-help.md) | 中文

## Problem

`progress` CLI 的全部表面——命令、参数、选项、默认值——此前只能通过阅读 `src/progress/cli/main.py` 与 `cli/users.py`，或对实际安装运行 `--help` 来获知。提及命令的文档都只手抄片段（`docs/users.md`、`docs/development.md`、README），没有任何页面汇总全貌。手工维护的参考页会随每次 CLI 变更而腐烂——本仓库运行漂移检查聚合器，正是为了防手工维护的产物腐烂——而这份参考尚未存在（[#41](https://github.com/jukanntenn/progress/issues/41)）。

任何生成的参考还必须符合语料规则：`docs/` 下的每份文档都是按[双语文档契约](../../../../docs/i18n/README.zh.md)维护的英中配对，且 CI 必须经由守护 `web/openapi.json` 与 `.pot` 目录的同一聚合器拒绝过期产物——`scripts/check_drift.py`，其契约是无破坏的重新生成并 diff。

## Decision

`docs/cli-help.md` 与 `docs/cli-help.zh.md` 是生成产物，由 `scripts/export_cli_help.py` 生成，由漂移门禁保鲜。

### 生成器渲染每个命令真实的 --help

脚本遍历自 `typer.main.get_command(app)` 取得的命令树——与 `progress` 控制台脚本执行的同一 Typer 到 click 的转换——因此命令是被发现的，不是被枚举的：根应用、`users` 与 `plugin` 子应用、以及未来的每个组或命令，都无需改动脚本即可出现。每个节点以 80 列、禁用颜色（`typer.rich_utils.MAX_WIDTH` / `COLOR_SYSTEM`，渲染前后保存并恢复）渲染其真实的 `--help` 输出，逐行去除尾部空白，置于 `## <命令路径>` 标题下的 `text` 围栏代码块中，父命令在前。页面因此与终端逐字节一致；Typer 或 rich 升级表现为一次重新生成的 diff，这正是契约按预期工作。Typer 0.27 内置了 click（`typer._click`），外部 `click` 包的类已无法识别 Typer 命令——遍历按 `typer.core.TyperGroup` 分派，节点类型为 `typer._click.core.Command`。

### 配对留双语文档契约之内

生成器完整写出两侧：help 正文是 CLI 自身的英文输出，在两种语言中逐字一致；只有标题、语言切换器与导语是本地化行。配对清单不需要 `generated` 条目，因为英文切换器由生成器自行输出。重新生成之后：

```bash
uv run python scripts/export_cli_help.py
hdsh pairing record docs/cli-help.md
```

### 保鲜归漂移门禁

`scripts/check_drift.py` 增加了第八项检查 `cli-help drift`：把两页重新生成到临时目录，与提交的配对有任何差异即失败——与其他检查相同的无破坏重新生成并 diff 契约，CI 与 prek 经由同一条命令运行。手抄的检查清单被移除而非更新：`docs/development.md` 现在指向脚本的 `CHECKS` 列表，`docs/ci-cd.md` 中过期的 `scripts/doc_sync.py` 引用被修正为 `hdsh` 门禁，根 `AGENTS.md` 的命令列表不再枚举各项检查。来自 `docs/architecture.md`（组件表的 CLI 行）与 `docs/users.md`（`progress users` 行）的入口链接把读者引到该页。

## Testing

`tests/unit/scripts/test_export_cli_help.py` 钉住遍历（嵌套子应用中的每个命令皆可达、父先于子）、敌意环境下的确定性（`FORCE_COLOR`、`COLUMNS`——仍为定宽、无 ANSI、无尾部空白）、渲染设置的恢复、配对结构（互逆切换器、正文一致、恰好一个末尾换行）以及导出幂等（未变化的侧不被重写）。漂移检查已验证：对过期的配对为红，重新生成后为绿。

## Alternatives considered

**手写 CLI 参考页。** 落败：页面会随每次 CLI 变更腐烂；配对门禁能机械地 diff 字节，却无法推断散文是否仍与应用一致。

**第三方文档生成器。** typer-cli 仓库已从 GitHub 消失，Typer 自身文档目前也不提供 CLI 参考生成器；任何外部渲染器都会输出它自己的 Markdown 版式而非终端的 `--help` 输出，也不了解双语配对或漂移检查契约。

**每个命令用结构化 Markdown 表格。** 落败：需要针对 Typer 不断演化的参数模型维护第二层渲染，未映射的属性会从页面上悄然消失；“页面等于 `--help`”是更强也更便宜的契约。

**仅英文、排除于配对之外。** 落败：范围内每份文档都是双语配对，豁免一页会破坏语料一致性，而收益近乎为零——反正正文逐字一致，只有导语需要翻译。

## Consequences

- CLI 变更在配对重新生成之前（一条导出命令加一条配对记录）会挂 CI；文档不再可能悄然腐烂，评审者将 CLI 表面变更视为显式的文档 diff。
- 该页按构造即穷尽的查阅参考，刻意不含教程式散文；操作指南留在 cookbook 与各归属文档。
- 漂移检查的清单只在 `scripts/check_drift.py` 的 `CHECKS` 列表中陈述，从每份复述它的文档中移除手工维护的计数。
- 本 RFC 与数据库 schema 生成器（[#40](https://github.com/jukanntenn/progress/issues/40)）共享同一约定——`scripts/export_*.py` 写出两种语言的两侧，漂移聚合器对其 diff——共享抽取等待第三个使用者。
