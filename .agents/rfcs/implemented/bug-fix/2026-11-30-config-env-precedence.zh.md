# RFC: PROGRESS_* 环境变量覆盖文件与数据库配置

Status: implemented

[English](2026-11-30-config-env-precedence.md) | 中文

## Problem

文档承诺的优先级——env > 配置来源 > 代码默认值——与实际优先级正好相反。`CoreConfig` 是 pydantic-settings 的 `BaseSettings`，但所有文件/数据库加载路径校验的都是普通 dict：`load_config` 调用 `CoreConfig.model_validate(文件载荷)`，`merge_db_config` 调用 `CoreConfig.model_validate(数据库行)`，而 `model_validate` 从不经过 settings-source 机制。环境变量只在无参构造时进入模型，因此部署者在 `config.toml`（其中也写了 `state_home`）旁边设置 `PROGRESS_STATE_HOME` 时会静默拿到文件值；serve 路径上数据库行必然存在并持有它写过的每个键，同样的静默忽略对所有 `PROGRESS_*` 变量生效。

## Decision

两条加载路径都在校验前叠加一层环境来源。`load_config` 把 env 层合并到解析后的文件载荷之上；`merge_db_config` 把它合并到数据库行之上。env 层来自 pydantic-settings 自己的 `EnvSettingsSource(CoreConfig)()`，因此 `PROGRESS_` 前缀、`__` 嵌套分隔符与值解析都与模型共用同一实现；一个小的逐叶合并把 env 值覆盖上去，`PROGRESS_GITHUB__GH_TOKEN` 只覆盖该键，同级数据库值不受影响。

`state_home` 保留其 Ansible 归属的合并规则——数据库不能移动它——但 `PROGRESS_STATE_HOME` 环境变量现在会覆盖文件的值，正如部署文档一贯声称的那样。写入路径刻意不动：`set_config` 校验提交的载荷时不叠加 env 层，客户端提交什么就存储什么，环境中的值也绝不可能经 API 写入泄漏进数据库。

## Testing

`tests/unit/test_config.py::TestEnvPrecedence` 端到端钉住契约：env 覆盖文件、env 填充文件缺失的键、env 覆盖数据库叶子键且同级完整、数据库 dict 不被改动、env 覆盖种子但不烙进存储的数据库行、非法 env 值响亮地拒绝启动、以及在存在环境变量时 `set_config` 存储提交值。unit 与 component 的 conftest 夹具会清除环境中的 `PROGRESS_*`，开发者 shell 的导出不会干扰任何测试。

## Alternatives considered

**在 `CoreConfig` 上覆写 `settings_customise_sources`。** 败因：所有加载路径都经 `model_validate` 校验，根本不会走 sources 钩子；把加载器改道为 settings 构造需要把 init kwargs 穿过三个调用点，还仍然需要一个自定义文件 source——同样的结果，更大的表面积。

**把合并后的载荷作为构造 kwargs（`CoreConfig(**merged)`）。** 败因：构造 kwargs 优先于 env，env 会再次输给文件/数据库——正是这个缺陷——除非把每个被 env 持有的字段从 kwargs 里省掉，那等价于同一个逐叶合并，只是少了一条接缝。

**放弃 env 支持，把文档改为文件/数据库优先。** 败因：现有容器部署已经在通过 env 驱动行为（`PROGRESS_SCHEDULE_CRON` 回退、e2e compose 的 `PROGRESS_AUTH__INITIAL_ADMIN_*`），而静默忽略一个已设置的变量正是本修复要消除的失败模式。

## Consequences

- 文档与实际优先级处处一致——env > 文件/数据库 > 代码默认值——`docs/config.md`、`README.md` 与 `docs/deployment.md` 已在同一变更中修正（[配置整合 RFC](../process/2026-11-30-config-documentation-consolidation.zh.md)）。
- 静默忽略的失败模式消失了：env 变量不再可能被文件或数据库键悄悄压掉。
- 本地运行中的 shell 环境导出从此真正生效（此前只有零配置路径理会它们）；测试夹具会清除它们以保持封闭。
