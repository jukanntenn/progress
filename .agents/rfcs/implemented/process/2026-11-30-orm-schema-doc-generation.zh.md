# RFC: 从 ORM 模型生成数据库表结构文档

Status: implemented

[English](2026-11-30-orm-schema-doc-generation.md) | 中文

## Problem

表结构分散在六个模型文件里——`core` 应用加上每个集成各一个——要回答「有哪些表」或「某列长什么样」，就得把它们全部读一遍。手工维护的清单已经演示过这种失败模式：[migrations.md](../../../../docs/migrations.zh.md) 的应用表只列了五个应用，而注册表里有六个（漏了 `v2ex`）；并且模型变更没有任何已提交的产物迫使文档随之更新（issue [#40](https://github.com/jukanntenn/progress/issues/40)）。

## Decision

### 一对生成文件，一个写入者

[`scripts/export_db_schema.py`](../../../../scripts/export_db_schema.py) 一次运行渲染出 `docs/database.md` 与 `docs/database.zh.md`；这一对文件是生成产物，绝不手工编辑。它读取 `build_tortoise_config()` 注册的每个应用——与运行时和迁移 CLI 使用同一份注册表——经由 `Tortoise.init(..., init_connections=False)` 完成，因此生成过程不打开任何数据库连接：一切来自模型元数据。

### 页面记录什么

每张表：SQL 列名（与 ORM 属性名不一致时一并标注）、带尺寸参数的 ORM 字段、SQLite 类型、可空性、Python 侧默认值与数据库级 `db_default` 分列呈现——这正是 changelog `ADD COLUMN` 事故背后的区别（[changelog proxy RFC](../../proposed/bug-fix/2026-10-08-changelog-proxy-fetch.zh.md)）——再加上约束集合（自增主键、`UNIQUE`、索引、带 `ON DELETE` 的外键）、`unique_together` 与复合索引、模型 docstring 的前几段（作为表的用途），以及指向模型文件、模型模块和迁移目录的链接。顶层索引列出每张表及其应用与用途，外键也汇总为一张表。多对多字段直接抛错，而不是记录一个生成器无法描述的 through 表。

### 配对机械地保持同步

两种语言从同一份 schema 一次渲染：标签本地化，数据单元格是 SQL 词汇且逐字节一致，因此配对的结构签名天然成立。重新生成之后，用 `hdsh pairing record docs/database.md` 重录配对。`scripts/check_drift.py` 的专项检查把两个文件重新生成到临时目录，任一侧与已提交字节不一致即失败，因此模型变更不携带文档更新就无法落地；生成器失败会传播其退出码。生成的字节本就满足 hygiene 钩子（文件尾单换行、无尾随空白），任何改写型钩子都不会把它改写成生成器无法复现的状态。

## Testing

`tests/unit/scripts/test_export_db_schema.py` 钉住注册表事实（外键列与 `ON DELETE`、`UNIQUE` / `INDEX` 标记、Python 默认值与 `db_default` 的区分、含自增主键在内的 SQLite 类型）、文档化的列与 tortoise 对 SQLite 实际产出的 DDL 的逐列对照，以及两种语言共享的骨架。`tests/component/test_check_drift_database_doc.py` 钉住漂移判定——已提交配对为绿、英文侧过期为红、生成器退出码传播。

## Alternatives considered

**手工维护的表结构文档。** migrations.md 清单的漂移（六个应用只写了五个）正是本决策替换的对象；每次模型变更都会重演。

**内省真实数据库。** SQLite `PRAGMA` 需要真实的数据库文件，且只报告 SQL 层面的事实，没有 ORM 的意图——字段名、Python 默认值、`on_delete`——而 ORM schema 才是迁移所派生的源头。

**用 ER 图代替表格。** 表达关系紧凑，但不是列类型、默认值与可空性的查阅面，而且作为文本更难评审。

**aerich 风格的自动文档。** aerich 对 tortoise-orm ≥ 1.0 已弃用且本项目未使用；tortoise 自身的模型元数据已经携带页面所需的全部信息。

## Consequences

- 模型变更现在要带三个产物：迁移文件、重新生成的文档配对、重录的配对一致性记录；否则漂移检查让推送失败。CI 与本地运行完全相同的命令。
- docstring 的质量如今直接浮出为文档：没有 docstring 的模型以「—」呈现用途，改善一张表的描述意味着去改模型。
- 生成器依赖 tortoise 的模型元数据（`_meta`）；升级 tortoise 若重塑了这些属性，生成器会响亮失败，而不是渲染出错误的页面。
