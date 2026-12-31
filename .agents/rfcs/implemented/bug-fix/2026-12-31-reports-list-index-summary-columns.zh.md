# RFC: The reports list reads its page from an index instead of sorting every report body

Status: implemented

[English](2026-12-31-reports-list-index-summary-columns.md) | 中文

## Problem

`GET /api/v1/reports` 在生产环境 14 天内平均 3.0 s（p50 2.0 s，p95 顶在直方图 10 s 的上限），staging 为 2.6 s（p50 2.1 s，p95 4.6 s），而旁边的详情路由 p50 只要 0.11 s——慢的只有列表。`reports` 表有 3554 行、57 MB 的 `content`（其中 `repo_id IS NULL` 的顶层报告 1608 行、43 MB，最大的单篇正文 679 KB），除了 rowid 主键之外没有任何索引。列表查询 `WHERE repo_id IS NULL ORDER BY created_at DESC LIMIT 20` 的执行计划是 `SCAN reports` 加 `USE TEMP B-TREE FOR ORDER BY`：SQLite 读取每一行来给整张表排序，而 ORM 又选中了全部列，于是排序器带着每一篇报告正文，只为返回二十条根本不含 `content` 的摘要；同一过滤条件的 `COUNT(*)` 再扫一遍表。在生产主机上以只读方式测量，页缓存已预热、没有其他负载时，页查询耗时 546–703 ms，计数 23 ms；在真实负载下该端点的 p50 是 2.0 s。RSS 的 `ORDER BY created_at DESC LIMIT n` 形态相同，耗时 686–751 ms。这与配置保存缓慢是同一类问题：Celeron J3160 把同步工作放大数倍，而每次打开报告页都要重复一遍。

## Decision

### `reports` 上的两个索引

`Report.Meta.indexes` 声明 `(repo_id, created_at)` 与 `(created_at)`，由迁移 `0003_add_report_list_indexes` 创建。第一个服务列表：`repo_id IS NULL` 钉住首列，索引因此按 `created_at` 顺序给出顶层报告，计数与页查询的执行计划都变成 `SEARCH … USING INDEX`——计数是覆盖索引，页查询是一次索引遍历加二十次行查找——不再有排序器；`report_type` 过滤走同一个索引，执行计划不变。第二个服务所有不带 `repo_id` 约束的「最新优先」查询，也就是 RSS。在生产数据上，页查询从 546–703 ms 降到 1 ms 以内，计数从 23 ms 降到 1 ms 以内，RSS 查询从 686–751 ms 降到 13 ms。

### 列表只取它展示的列

`_list_queryset` 通过 `.only(…)` 恰好选中 `ReportSummary.model_fields`，排序器与行传输都不再触碰 `content`。响应模型是列的唯一事实来源：加进 `ReportSummary` 的字段会被取回，不是表列的字段则让列表测试失败，而不是悄悄不被取回。仅此一项、在任何索引存在之前，页查询就从 546–703 ms 降到 129–154 ms；索引去掉剩下的部分。

## Verification

`tests/component/test_reports.py` 断言列表 SQL 的选择列表等于 `ReportSummary.model_fields` 且不含 `content`；对列表（带与不带 `report_type` 过滤）执行 `EXPLAIN QUERY PLAN`，结果为 `USING INDEX` 且没有 `TEMP B-TREE`；RSS 发出的「最新优先」查询的执行计划相同。拿掉迁移文件后三个执行计划测试失败。上述生产数字来自对生产数据库的只读 immutable 打开，以及一张带上候选索引的内存副本表，因此主机上没有创建任何索引；`scripts/migration.py drift` 确认迁移与模型一致，`docs/database.md` 列出了两个索引。

## Alternatives considered

**只选摘要列，不加索引。** 落选：排序器仍要读取每一行来给 3554 行排序，计数仍在扫表，空闲主机上一页也要 130–150 ms，而且随表增长。

**带全部摘要列的覆盖索引。** 落选：与普通索引对比测量没有收益——页查询已经只是二十次行查找——更宽的索引反而增加写开销。

**把页缓存在内存里。** 落选：列表慢在查询做了什么，而不是被问得多频繁（14 天 23 次请求），缓存还要为新报告、分页和类型过滤增加失效逻辑才能保持正确。

**存一列正文摘要。** 落选：为 `.only(…)` 已经给出的好处改一次 schema——列表根本不需要 `content` 的任何部分。

## Consequences

报告页读取一段索引范围加二十行，而不是排序 57 MB；它的计数读覆盖索引而不是扫表；RSS 按索引顺序读取最新条目而不是给整张表排序。报告一天只写几次，两个索引对写入的成本察觉不到。迁移由 `init_db` 在启动时应用，在生产主机上是对 3554 行的一次性构建。部署之后，Grafana API 标签页里该列表的 p95 就是要与过去 14 天记录的 10 s 对比的数字。
