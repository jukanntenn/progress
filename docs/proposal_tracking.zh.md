# 提案跟踪

[English](proposal_tracking.md) | 中文

Progress 可以跟踪 EIP、Rust RFC、PEP、Django DEP 这类提案仓库。它解析提案元数据，从 git 历史调和提案状态，把 `Proposal` 与跟踪器状态行持久化到数据库，并为值得通知的状态发送通知。

## 状态

提案状态规范化为十二个状态（`src/progress/integrations/proposal/statuses.py`）：`draft`、`review`、`accepted`、`final`、`active`、`stagnant`、`deferred`、`withdrawn`、`rejected`、`superseded`、`moved`、`unknown`。每种跟踪器类型（EIP、ERC、PEP、RFC、DEP）把自己的源状态映射到该集合。

`NOTIFY_STATUSES` —— `final`、`active`、`accepted`、`withdrawn`、`rejected` —— 默认触发通知；其余状态变化只记录、不通知。

## 故障排查

### 解析错误

- 症状：日志显示某个提案文件解析失败。
- 修复：确认文件符合该跟踪器类型预期的格式，且 `file_pattern` 只过滤出有效文件。

### 克隆/更新失败

- 症状：日志显示 git clone/reset 失败。
- 修复：确认网络可访问、`repo_url` 可达；检查 `branch` 存在。

### AI（人工智能）分析不可用

- 症状：事件记录存在，但缺少分析摘要/详情。
- 修复：提案跟踪器使用共享的 Pydantic AI agent（智能体）（`progress.cli.ai`，经 `analysis` section 配置：`provider`、`model`、`api_key`、`base_url`）。`analysis.model` 为空时跳过 agent，事件不带摘要直接入库；设置一个模型并重新运行即可。分析失败记为 WARNING 日志，不会中止运行。
