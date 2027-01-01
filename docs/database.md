# Database schema

English | [中文](database.zh.md)

Look up every table Progress stores, with its columns, keys, defaults, indexes, and foreign keys. The page is generated from the Tortoise ORM models by [`scripts/export_db_schema.py`](../scripts/export_db_schema.py), the same app registry the migrations use, so do not edit it by hand: after a model change, regenerate it with `uv run python scripts/export_db_schema.py`.

## Tables

| Table | App | Purpose |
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

## Foreign keys

| Relation | Column | References | On delete |
|---|---|---|---|
| `Proposal.tracker` | `proposals.tracker_id` | `proposal_tracker_states.id` | `CASCADE` |

## `core` app

Models `progress.db.models` · migrations `src/progress/db/migrations/`

### `auth_handoffs`

Model `AuthHandoff` · [`src/progress/db/models/auth_handoff.py`](../src/progress/db/models/auth_handoff.py)

Single-use, short-lived artifact of a browser sign-in hand-off.

Rows are keyed by the SHA-256 of the random token the browser carries (state, ticket or code), bound to the browser through a cookie hash, and deleted the first time they are presented.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `kind` | `CharField(max_length=16)` | `VARCHAR(16)` | no | — | — |  |
| `token_hash` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — | UNIQUE, INDEX |
| `binding_hash` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — |  |
| `payload` | `JSONField` | `JSON` | no | dict() | — |  |
| `expires_at` | `DatetimeField` | `TIMESTAMP` | no | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

### `batches`

Model `Batch` · [`src/progress/db/models/batch.py`](../src/progress/db/models/batch.py)

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `report_id` | `IntField` | `INT` | no | — | — |  |
| `title` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "" | — |  |
| `markpost_url` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "" | — |  |
| `seq` | `IntField` | `INT` | no | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

- UNIQUE (`report_id`, `seq`)

### `config`

Model `Config` · [`src/progress/db/models/config.py`](../src/progress/db/models/config.py)

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `section` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — | PRIMARY KEY |
| `data` | `JSONField` | `JSON` | no | dict() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

### `reports`

Model `Report` · [`src/progress/db/models/report.py`](../src/progress/db/models/report.py)

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `report_type` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "repo_update" | — |  |
| `repo_id` | `IntField` | `INT` | yes | — | — |  |
| `title` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "" | — |  |
| `commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | no | — | — |  |
| `previous_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `commit_count` | `IntField` | `INT` | no | 1 | — |  |
| `markpost_url` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `content` | `TextField` | `TEXT` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

### `users`

Model `User` · [`src/progress/db/models/user.py`](../src/progress/db/models/user.py)

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `username` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — | UNIQUE, INDEX |
| `email` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "" | — |  |
| `hashed_password` | `CharField(max_length=255)` | `VARCHAR(255)` | no | — | — |  |
| `is_active` | `BooleanField` | `INT` | no | True | — |  |
| `is_superuser` | `BooleanField` | `INT` | no | False | — |  |
| `display_name` | `CharField(max_length=128)` | `VARCHAR(128)` | no | "" | — |  |
| `avatar_url` | `CharField(max_length=512)` | `VARCHAR(512)` | no | "" | — |  |
| `oidc_issuer` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `oidc_sub` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

- UNIQUE (`oidc_issuer`, `oidc_sub`)

## `changelog` app

Models `progress.integrations.changelog.models` · migrations `src/progress/integrations/changelog/migrations/`

### `changelog_trackers`

Model `ChangelogTracker` · [`src/progress/integrations/changelog/models.py`](../src/progress/integrations/changelog/models.py)

Changelog source with last-seen version checkpoint.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | no | — | — |  |
| `url` | `CharField(max_length=1024)` | `VARCHAR(1024)` | no | — | — | UNIQUE |
| `parser_type` | `CharField(max_length=64)` | `VARCHAR(64)` | no | "auto" | — |  |
| `enabled` | `BooleanField` | `INT` | no | True | — |  |
| `proxy` | `CharField(max_length=1024)` | `VARCHAR(1024)` | no | "" | "" |  |
| `last_seen_version` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `learned_rule` | `TextField` | `TEXT` | yes | — | — |  |
| `rule_success_count` | `IntField` | `INT` | no | 0 | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

## `feed` app

Models `progress.integrations.feed.models` · migrations `src/progress/integrations/feed/migrations/`

### `feed_trackers`

Model `FeedTracker` · [`src/progress/integrations/feed/models.py`](../src/progress/integrations/feed/models.py)

One row per Miniflux feed tracked by the feed integration.

`feed_id` is the identity key (the Miniflux feed id, stable inside Miniflux). `last_entry_id` is the monotonic dedup water mark: the next run only processes entries with id greater than it. `last_check_time` is stamped on every run that sees this feed.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `feed_id` | `BigIntField` | `BIGINT` | no | — | — | UNIQUE |
| `title` | `CharField(max_length=512)` | `VARCHAR(512)` | no | — | — |  |
| `site_url` | `CharField(max_length=1024)` | `VARCHAR(1024)` | yes | — | — |  |
| `last_entry_id` | `BigIntField` | `BIGINT` | yes | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

## `proposal` app

Models `progress.integrations.proposal.models` · migrations `src/progress/integrations/proposal/migrations/`

### `proposal_tracker_states`

Model `ProposalTrackerState` · [`src/progress/integrations/proposal/models.py`](../src/progress/integrations/proposal/models.py)

Checkpoint row for one proposal kind (e.g. `eip`).

`last_seen_commit` is a git commit hash (not a proposal number) — the incremental detection compares HEAD against this hash via `git diff`

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `kind` | `CharField(max_length=32)` | `VARCHAR(32)` | no | — | — | UNIQUE |
| `last_seen_commit` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

### `proposals`

Model `Proposal` · [`src/progress/integrations/proposal/models.py`](../src/progress/integrations/proposal/models.py)

A single tracked proposal.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `number` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — |  |
| `title` | `CharField(max_length=512)` | `VARCHAR(512)` | yes | — | — |  |
| `raw_status` | `CharField(max_length=128)` | `VARCHAR(128)` | no | "" | — |  |
| `status` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `tracker_id` | `IntField` | `INT` | no | — | — | REFERENCES proposal_tracker_states (id) ON DELETE CASCADE |

- UNIQUE (`tracker_id`, `number`)

## `repo` app

Models `progress.integrations.repo.models` · migrations `src/progress/integrations/repo/migrations/`

### `github_owners`

Model `GitHubOwner` · [`src/progress/integrations/repo/models.py`](../src/progress/integrations/repo/models.py)

GitHub owner (organization or user) monitored for new repositories.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `owner_type` | `CharField(max_length=32)` | `VARCHAR(32)` | no | "organization" | — |  |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | no | — | — |  |
| `enabled` | `BooleanField` | `INT` | no | True | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `last_tracked_repo` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

- UNIQUE (`owner_type`, `name`)

### `repositories`

Model `Repository` · [`src/progress/integrations/repo/models.py`](../src/progress/integrations/repo/models.py)

Tracked GitHub repository with commit/release checkpoints.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `name` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "" | — |  |
| `url` | `CharField(max_length=255)` | `VARCHAR(255)` | no | — | — | UNIQUE |
| `branch` | `CharField(max_length=255)` | `VARCHAR(255)` | no | "main" | — |  |
| `enabled` | `BooleanField` | `INT` | no | True | — |  |
| `track_commits` | `BooleanField` | `INT` | no | True | True |  |
| `track_releases` | `BooleanField` | `INT` | no | True | True |  |
| `last_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `last_release_tag` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `last_release_commit_hash` | `CharField(max_length=255)` | `VARCHAR(255)` | yes | — | — |  |
| `last_release_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |

## `v2ex` app

Models `progress.integrations.v2ex.models` · migrations `src/progress/integrations/v2ex/migrations/`

### `v2ex_trackers`

Model `V2exTracker` · [`src/progress/integrations/v2ex/models.py`](../src/progress/integrations/v2ex/models.py)

One row per tracked V2EX source.

`source` is the identity key, generalised beyond tabs (`tab:jobs` / `tab:creative` today; `node:<slug>` / `member:<name>` later without a rename). `last_topic_id` is the monotonic dedup water mark: the next run only processes topics whose id is greater. Advanced only after a source's new topics have been classified (processed), covering every new topic — not just the selected top-K — so unselected but interested topics are not re-classified every run.

| Column | ORM field | SQLite type | Nullable | Default | DB default | Constraints |
|---|---|---|---|---|---|---|
| `id` | `IntField` | `INTEGER` | no | — | — | PRIMARY KEY AUTOINCREMENT |
| `source` | `CharField(max_length=64)` | `VARCHAR(64)` | no | — | — | UNIQUE |
| `last_topic_id` | `BigIntField` | `BIGINT` | yes | — | — |  |
| `last_check_time` | `DatetimeField` | `TIMESTAMP` | yes | — | — |  |
| `created_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
| `updated_at` | `DatetimeField` | `TIMESTAMP` | no | now_utc() | — |  |
