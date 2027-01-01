# 数据库表结构

[English](database.md) | 中文

查阅 Progress 存储的每一张表，包括列、键、默认值、索引与外键。本页由 [`scripts/export_db_schema.py`](../scripts/export_db_schema.py) 从 Tortoise ORM 模型生成（与迁移使用同一份应用注册表），请勿手工编辑：模型变更后运行 `uv run python scripts/export_db_schema.py` 重新生成。

## 表

| 表 | 应用 | 用途 |
|---|---|---|
| [`auth_handoffs`](#auth_handoffs) | `core` | Single-use, short-lived artifact of a browser sign-in hand-off. |
| [`batches`](#batches) | `core` | — |
| [`changelog_trackers`](#changelog_trackers) | `changelog` | Changelog source with last-seen version checkpoint. |
| [`config`](#config) | `core` | — |
| [`feed_trackers`](#feed_trackers) | `feed` | One row per Miniflux feed tracked by the feed integration. |
| [`github_owners`](#github_owners) | `repo` | GitHub owner (organization or user) monitored for new repositories. |
| [`proposal_tracker_states`](#proposal_tracker_states) | `proposal` | Checkpoint row for one proposal kind (e.g. `eip`). |
| [`proposals`](#proposals) | `proposal` | A single tracked proposal. |
| [`reports`](#reports) | `core` | — |
| [`repositories`](#repositories) | `repo` | Tracked GitHub repository with commit/release checkpoints. |
| [`users`](#users) | `core` | — |
| [`v2ex_trackers`](#v2ex_trackers) | `v2ex` | One row per tracked V2EX source. |

## 外键

| 关联字段 | 列 | 引用 | 删除时动作 |
|---|---|---|---|
| `Proposal.tracker` | `proposals.tracker_id` | `proposal_tracker_states.id` | `CASCADE` |

## `core` 应用

模型 `progress.db.models` · 迁移 `src/progress/db/migrations/`

### `auth_handoffs`

模型 `AuthHandoff` · [`src/progress/db/models/auth_handoff.py`](../src/progress/db/models/auth_handoff.py)

Single-use, short-lived artifact of a browser sign-in hand-off.

Rows are keyed by the SHA-256 of the random token the browser carries (state, ticket or code), bound to the browser through a cookie hash, and deleted the first time they are presented.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `kind` | `CharField(max_length=16)` | `VARCHAR(16)` | 否 | — | — |  |
| `token_hash` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — | UNIQUE, INDEX |
| `binding_hash` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — |  |
| `payload` | `JSONField` | `JSON` | 否 | dict() | — |  |
| `expires_at` | `DatetimeField` | `TIMESTAMP` | 否 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

### `batches`

模型 `Batch` · [`src/progress/db/models/batch.py`](../src/progress/db/models/batch.py)

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `report_id` | `IntField` | `INT` | 否 | — | — |  |
| `title` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "" | — |  |
| `markpost_url` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "" | — |  |
| `seq` | `IntField` | `INT` | 否 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

- UNIQUE (`report_id`, `seq`)

### `config`

模型 `Config` · [`src/progress/db/models/config.py`](../src/progress/db/models/config.py)

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `section` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — | PRIMARY KEY |
| `data` | `JSONField` | `JSON` | 否 | dict() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

### `reports`

模型 `Report` · [`src/progress/db/models/report.py`](../src/progress/db/models/report.py)

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `report_type` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "repo_update" | — |  |
| `repo_id` | `IntField` | `INT` | 是 | — | — |  |
| `title` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "" | — |  |
| `commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | — | — |  |
| `previous_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `commit_count` | `IntField` | `INT` | 否 | 1 | — |  |
| `markpost_url` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `content` | `TextField` | `TEXT` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

### `users`

模型 `User` · [`src/progress/db/models/user.py`](../src/progress/db/models/user.py)

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `username` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — | UNIQUE, INDEX |
| `email` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "" | — |  |
| `hashed_password` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | — | — |  |
| `is_active` | `BooleanField` | `INT` | 否 | True | — |  |
| `is_superuser` | `BooleanField` | `INT` | 否 | False | — |  |
| `display_name` | `CharField(max_length=128)` | `VARCHAR(128)` | 否 | "" | — |  |
| `avatar_url` | `CharField(max_length=512)` | `VARCHAR(512)` | 否 | "" | — |  |
| `oidc_issuer` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `oidc_sub` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

- UNIQUE (`oidc_issuer`, `oidc_sub`)

## `changelog` 应用

模型 `progress.integrations.changelog.models` · 迁移 `src/progress/integrations/changelog/migrations/`

### `changelog_trackers`

模型 `ChangelogTracker` · [`src/progress/integrations/changelog/models.py`](../src/progress/integrations/changelog/models.py)

Changelog source with last-seen version checkpoint.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | — | — |  |
| `url` | `CharField(max_length=1024)` | `VARCHAR(1024)` | 否 | — | — | UNIQUE |
| `parser_type` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | "auto" | — |  |
| `enabled` | `BooleanField` | `INT` | 否 | True | — |  |
| `proxy` | `CharField(max_length=1024)` | `VARCHAR(1024)` | 否 | "" | "" |  |
| `last_seen_version` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `learned_rule` | `TextField` | `TEXT` | 是 | — | — |  |
| `rule_success_count` | `IntField` | `INT` | 否 | 0 | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

## `feed` 应用

模型 `progress.integrations.feed.models` · 迁移 `src/progress/integrations/feed/migrations/`

### `feed_trackers`

模型 `FeedTracker` · [`src/progress/integrations/feed/models.py`](../src/progress/integrations/feed/models.py)

One row per Miniflux feed tracked by the feed integration.

`feed_id` is the identity key (the Miniflux feed id, stable inside Miniflux). `last_entry_id` is the monotonic dedup water mark: the next run only processes entries with id greater than it. `last_check_time` is stamped on every run that sees this feed.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `feed_id` | `BigIntField` | `BIGINT` | 否 | — | — | UNIQUE |
| `title` | `CharField(max_length=512)` | `VARCHAR(512)` | 否 | — | — |  |
| `site_url` | `CharField(max_length=1024)` | `VARCHAR(1024)` | 是 | — | — |  |
| `last_entry_id` | `BigIntField` | `BIGINT` | 是 | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

## `proposal` 应用

模型 `progress.integrations.proposal.models` · 迁移 `src/progress/integrations/proposal/migrations/`

### `proposal_tracker_states`

模型 `ProposalTrackerState` · [`src/progress/integrations/proposal/models.py`](../src/progress/integrations/proposal/models.py)

Checkpoint row for one proposal kind (e.g. `eip`).

`last_seen_commit` is a git commit hash (not a proposal number) — the incremental detection compares HEAD against this hash via `git diff`

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `kind` | `CharField(max_length=32)` | `VARCHAR(32)` | 否 | — | — | UNIQUE |
| `last_seen_commit` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

### `proposals`

模型 `Proposal` · [`src/progress/integrations/proposal/models.py`](../src/progress/integrations/proposal/models.py)

A single tracked proposal.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `number` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — |  |
| `title` | `CharField(max_length=512)` | `VARCHAR(512)` | 是 | — | — |  |
| `raw_status` | `CharField(max_length=128)` | `VARCHAR(128)` | 否 | "" | — |  |
| `status` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `tracker_id` | `IntField` | `INT` | 否 | — | — | REFERENCES proposal_tracker_states (id) ON DELETE CASCADE |

- UNIQUE (`tracker_id`, `number`)

## `repo` 应用

模型 `progress.integrations.repo.models` · 迁移 `src/progress/integrations/repo/migrations/`

### `github_owners`

模型 `GitHubOwner` · [`src/progress/integrations/repo/models.py`](../src/progress/integrations/repo/models.py)

GitHub owner (organization or user) monitored for new repositories.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `owner_type` | `CharField(max_length=32)` | `VARCHAR(32)` | 否 | "organization" | — |  |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | — | — |  |
| `enabled` | `BooleanField` | `INT` | 否 | True | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `last_tracked_repo` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

- UNIQUE (`owner_type`, `name`)

### `repositories`

模型 `Repository` · [`src/progress/integrations/repo/models.py`](../src/progress/integrations/repo/models.py)

Tracked GitHub repository with commit/release checkpoints.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "" | — |  |
| `url` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | — | — | UNIQUE |
| `branch` | `CharField(max_length=255)` | `VARCHAR(255)` | 否 | "main" | — |  |
| `enabled` | `BooleanField` | `INT` | 否 | True | — |  |
| `track_commits` | `BooleanField` | `INT` | 否 | True | True |  |
| `track_releases` | `BooleanField` | `INT` | 否 | True | True |  |
| `last_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `last_release_tag` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `last_release_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | 是 | — | — |  |
| `last_release_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |

## `v2ex` 应用

模型 `progress.integrations.v2ex.models` · 迁移 `src/progress/integrations/v2ex/migrations/`

### `v2ex_trackers`

模型 `V2exTracker` · [`src/progress/integrations/v2ex/models.py`](../src/progress/integrations/v2ex/models.py)

One row per tracked V2EX source.

`source` is the identity key, generalised beyond tabs (`tab:jobs` / `tab:creative` today; `node:<slug>` / `member:<name>` later without a rename). `last_topic_id` is the monotonic dedup water mark: the next run only processes topics whose id is greater. Advanced only after a source's new topics have been classified (processed), covering every new topic — not just the selected top-K — so unselected but interested topics are not re-classified every run.

| 列 | ORM 字段 | SQLite 类型 | 可空 | 默认值 | 数据库默认值 | 约束 |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | 否 | — | — | PRIMARY KEY AUTOINCREMENT |
| `source` | `CharField(max_length=64)` | `VARCHAR(64)` | 否 | — | — | UNIQUE |
| `last_topic_id` | `BigIntField` | `BIGINT` | 是 | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | 是 | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | 否 | now_utc() | — |  |
