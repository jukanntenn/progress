# Configuration

English | [中文](config.zh.md)

Progress separates configuration by owner into two classes that share zero keys: deployer-owned infrastructure lives in a read-only `config.toml`, and everything user-editable lives in the database `config` table, edited through the Web UI or the API. Because the two classes never overlap, a redeploy cannot overwrite user edits and the Web UI cannot touch infrastructure — conflict is impossible by construction, with no field-level ownership arbitration or `managed_by` metadata. The design decisions and rejected alternatives behind this model are recorded in the [config consolidation RFC](../.agents/rfcs/implemented/process/2026-11-30-config-documentation-consolidation.md).

## How configuration is split

| Class | Owner | Storage | Mount | Content |
|---|---|---|---|---|
| **Ansible** | Deployer | `config.toml` | read-only file | `state_home` only |
| **Core Web** | Web UI / user | DB `config` table (`section="core"`) | DB (writable) | language, timezone, github, analysis, markpost, notification, observability, web, auth, schedule |
| **Plugin** | Web UI / user | DB `config` table (`section=<plugin>`) | DB (writable) | each integration's own config (`repo`, `changelog`, `proposal`, `feed`, `v2ex`) |

`state_home` is the single infrastructure key: the root directory for every runtime product. Every other path derives from it in code and is not configurable:

| Derived path | Rule |
|---|---|
| Database | `<state_home>/progress.db` |
| Logs | `<state_home>/logs/` |
| Git repositories | `<state_home>/repos/` |
| Observability exports | `<state_home>/observability/` |
| Plugins | `<state_home>/plugins/` |
| Composition patch | `<state_home>/composition/user.patch.toml` |

## The two files

### `config.toml` (Ansible class)

Carries **only** `state_home` and mounts read-only in Docker:

```toml
state_home = "data"
```

The `PROGRESS_STATE_HOME` environment variable overrides the file's value.

### `config.db.toml` (DB seed, Web class)

The seed file mirrors the database `config` table layout: every top-level table is one `section` row. Place it next to `config.toml`; startup imports it into the database ([seed import](#seed-import)).

Both example files — [`config.example.toml`](../config.example.toml) and [`config.example.db.toml`](../config.example.db.toml) — are generated from the Pydantic config models by `scripts/export_config_examples.py`; the models are the single source of truth for keys, defaults, valid values, and per-field comments. Copy `config.example.db.toml` as a starting point and never edit the examples by hand: `uv run python scripts/export_config_examples.py --check` fails when a committed example no longer matches the schema.

<a id="seed-import"></a>

## Loading and precedence

Startup layers the sources in priority order **env > file/DB > code defaults**:

- `PROGRESS_*` environment variables (prefix `PROGRESS_`, nested separator `__`) sit above every other source and override leaf keys on every load path: `PROGRESS_GITHUB__GH_TOKEN` overrides that one key and leaves sibling values intact.
- `config.toml` supplies the Ansible-class keys (`state_home`). A missing file, an unparseable file, or a payload that fails validation refuses startup with a friendly error.
- The database supplies the Web-class keys and wins over the seed.

The seed import runs on every startup when `config.db.toml` exists next to `config.toml`:

- **Priority**: `DB > seed > code defaults`. The seed fills only keys the database does not hold yet, so Web UI edits survive restarts; environment variables sit above both.
- **All sections** import: `[core]` plus every plugin section (`[repo]`, `[changelog]`, `[proposal]`, `[feed]`, `[v2ex]`); each integration reads its own section from the database.
- **Validation**: every section validates against its registered Pydantic model; a failing section is logged and skipped, so one bad section does not abort the import.
- **Production**: operators ensure `config.db.toml` does **not** exist — the database is the single source of truth, and `.gitignore` excludes the file. Ongoing settings change through the Web UI or `PUT /api/v1/config/{section}`.
- **Testing / first deploy**: place `config.db.toml` and the initial configuration lands without touching the Web UI. Later seed edits only fill keys the database still lacks.

Runtime failures degrade without crashing: a failed DB/seed merge keeps the file values and logs a warning, and `GET /api/v1/config` answers 422 on corrupt database rows instead of serving partial data.

## Editing configuration

- **Web UI**: the *Configuration* page renders RJSF forms from the JSON Schema (`GET /api/v1/config/schema`) and writes through `PUT /api/v1/config/{section}`.
- **API**: `GET /api/v1/config` returns every section in **plaintext** under `{core, plugins}` — secret fields carry real values, and the Web UI masks them with `type="password"` inputs. `PUT /api/v1/config/{section}` validates the payload against the section's Pydantic model (`extra="forbid"`) and stores the normalized plaintext. **The payload is the whole section**: a partial submit resets sibling fields to their defaults. Validation failures return 422 and leave the database untouched.
- **Connection test**: sections that point at external services (`core`, `changelog`, `feed`, `repo`, `v2ex`) offer *Test connection* in the settings toolbar. `POST /api/v1/config/{section}/test` validates the payload as currently edited — nothing is saved — and contacts each configured service once through the client a run uses, reporting per-target status, elapsed time and error. Notification channels stay with *Test Notifications*; see the [connection tests RFC](../.agents/rfcs/implemented/feature/2027-01-02-config-connection-tests.md).
- **Seed file**: edit `config.db.toml` and restart; startup re-imports it.

Secrets (`gh_token`, `api_key`, `password`, `webhook_url`, `dsn`, and the markpost `url`) are `pydantic.SecretStr` fields: stored as real plaintext in the trusted internal database and returned as-is by the API. The browser renders them as password inputs with a visibility toggle; there is no mask sentinel — what you submit is what gets stored. `SecretStr` keeps serialized output masked (`**********`), so logs and error reports never carry the real value.

System-internal fields (`state_home`, `auth.secret_key`, `auth.initial_admin_password`) are excluded from the editable schema and from API responses; writes always preserve their database values.

<a id="scheduling"></a>

## Scheduling

The `schedule` section drives in-process scheduled pipeline runs:

```toml
[core.schedule]
cron = "0 6 * * *"   # daily at 06:00 local time; empty disables scheduled runs
```

- croniter evaluates the expression on the serve tree's `scheduled-run` row via `ctx.scheduler`: local time, per-entry mutex (a trigger arriving while the previous run is still active is skipped with a warning), no catch-up of missed fires.
- Changes take effect immediately: writing the section through the API reloads the schedule without a restart (L0).
- The container's `PROGRESS_SCHEDULE_CRON` environment variable is the compatibility fallback used when `schedule.cron` is empty; scheduling runs in-process.
- Integrations whose config schema declares a `schedule_cron` field can leave the global cadence: a stored non-empty value arms a dedicated entry that runs only that integration, excluded from the global group — an override replaces the global cadence rather than stacking. An empty value inherits the global schedule; an invalid stored value degrades to inherit-global with a warning. The first adopter is `feed`.

## Zero configuration

Every optional feature degrades gracefully when a prerequisite is missing; the system never refuses to start because of one:

- Missing `github.gh_token` → GitHub tracking (release and owner discovery) disabled with a warning.
- Missing `analysis.provider` / `api_key` → AI analysis disabled; reports fall back to default titles.
- `markpost.enabled=true` with an empty `url` → MarkPost publishing disabled with a warning.
- No enabled notification channel → dispatch skipped.

## Plugin configuration

Each integration owns its own `config` table section, keyed by `Integration.name`. Keys, defaults, valid values, and per-field comments live in the generated [`config.example.db.toml`](../config.example.db.toml); the notes below cover only what a field list cannot show.

### `repo` (section `"repo"`)

Tracks GitHub repositories and owners for commit and release analysis. A repository entry accepts `owner/repo`, HTTPS, or SSH URLs and normalizes to a canonical HTTPS form; `track_commits` and `track_releases` toggle the two analysis kinds per repository.

### `changelog` (section `"changelog"`)

Watches external changelog pages, one entry per tracker. `parser_type` selects the parser (`auto` detects the format; `markdown_heading` and `html_generic` are explicit), and `proxy` routes that tracker's fetch through an HTTP(S) proxy independent of `core.github.proxy`.

### `proposal` (section `"proposal"`)

Enables built-in proposal kinds (`eip`, `erc`, `pep`, `rfc`, `dep`), each mapped to its upstream repository.

### `feed` (section `"feed"`)

Connects a Miniflux reader; an empty `base_url` disables the integration (zero config). Which feeds to follow is data-driven from the Miniflux subscription list, so the section carries only connection settings, and per-feed dedup watermarks live in the `feed_trackers` state table. `schedule_cron` overrides this integration's schedule only ([scheduling](#scheduling)); invalid values are rejected with 422 on write.

### `v2ex` (section `"v2ex"`)

Scans V2EX tabs through an AI interest filter; an empty `interest_profile` (or `base_url`) disables the integration. The AI provider, model, and key come from `[core.analysis]`.

## What stays out of config

Tuning that users rarely change — timeouts, retry counts, truncation thresholds, database pragmas — lives in code constants, not config. Each candidate asks one question: does a deployer genuinely need to change this at runtime? Intent, credentials, and business inputs belong in config; implementation detail stays in code next to what it governs.
