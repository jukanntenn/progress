# progress architecture

English | [中文](architecture.zh.md)

Read this before changing the source tree. It is the ordered map of the codebase — components, boundaries, the composition and pipeline mechanics, and where new behavior goes; decision rationale lives in the linked RFCs.

## What this package is

progress is a GitHub project tracking tool: it traces multi-repo code changes, runs AI analysis over them, and generates progress reports (Web UI, RSS, notifications) for the open-source projects a user follows. Operators run the pipeline on a schedule through the `progress` CLI and read results through the FastAPI-served SPA.

## Components

| Component | Responsibility | Public surface |
|---|---|---|
| `src/progress/config/` | Layered config sources + DB seed merge; the pydantic models live in `root.py` | `progress.config.CoreConfig` |
| `src/progress/db/` | Tortoise models, shared migrations | `init_db` / `close_db` |
| `src/progress/kernel/` | Composition layer over the `cordis-meta` kernel: typed service keys, event specs, boot with a fail-loud activation audit, patch rows | `boot` / `Entry` / `root_context` |
| `src/progress/runtime/` | The app's own plugins + composition: the base service entries, the pipeline runner, the scheduler, profile layers | `compose_base` / `compose_serve` / `compose_users` |
| `src/progress/integrations/` | Business plugins, one self-contained package each (repo, changelog, proposal, feed, v2ex) | `@register("<name>")` |
| `src/progress/observability/` | OTel + structlog + Bugsink sinks and the call-site API above them | `report_severe` / `observe_span` / `record_business_event` |
| `src/progress/utils/` | Pure helpers (http, templating, markdown, i18n, timezone, text) | — |
| `src/progress/cli/` | Typer entry: run/serve/inspect/plugin/users + reports, notifications, AI, git | [`progress` command](cli-help.md) |
| `src/progress/api/` | FastAPI entry package (routes, auth, deps, middleware) | `create_app` |
| `web/` | React 19 + Vite SPA consuming the OpenAPI schema | HTTP `/api` |
| `docker/`, `devops/` | 2-process container; ansible deployment + Grafana provisioning | — |

## Composition model

The engine is `cordis-meta`: contexts, fibers (reversible activation trees), the service store, and the event bus. `src/progress/kernel/` holds what progress adds on top:

- **Typed service keys** — `Definition`/`Service` in `service.py`; a capability is consumed as `ctx.<name>` once the providing fiber is ACTIVE.
- **Validated event specs** — `declare_event(name, mode=...)` in `events.py`; firing an event that was never declared fails loud.
- **Boot** — `boot(entries)` mounts each `Entry` as a fiber, drives the tree to a fixed point (`settle_tree`), then `assert_active` raises `BootError` with per-fiber diagnostics (state; the missing service names for a pending fiber) unless every fiber reached ACTIVE. Exit disposes the tree in reverse order. A partial boot never passes silently.
- **Patch rows** — `Row`/`Patch`/`PyExpr` in `patches.py`: composition as data, with `config`/`disabled` expressions evaluated against the merged config.

`src/progress/runtime/` is the app's own plugin layer. `compose_base` is the single source of ordering knowledge, expressed as service dependencies rather than sequencing code: thirteen entries (db, config, telemetry, telemetry-logfile, telemetry-otel, telemetry-bugsink, ai, i18n, git-proxy, auth, http, notifications, scheduler). `compose_serve` adds the API shell (integrations, runner, scheduled-run, webserver); `compose_users` boots db alone. Entry ids are frozen contract — patch layers target rows by id; the design decisions live in the [kernel RFC](../.agents/rfcs/implemented/architecture/2026-08-31-cordis-kernel-plugin-architecture.md).

Both entry points boot the same tree. `progress run` boots the one-shot pipeline tree (base + integrations + runner) for a single pass; the API's ASGI lifespan boots `compose_serve`. The CLI entry `cli/core.py` is a thin wrapper — `boot(rows)`, then `kctx.runner.run_once()`.

## The run pipeline

The pipeline is an event catalog (`runtime/catalog.py`) driven by the runner service (`runtime/runner.py`); cross-cutting policy attaches as a listener instead of editing pipeline code:

| Event | Mode | Meaning |
|---|---|---|
| `run/started` | emit | the run begins; the payload names the integrations |
| `integration/pre-run` | waterfall | a policy may veto one integration (`vetoed`) |
| `integration/post-run` | parallel | one integration's run result is available |
| `integration/registry-changed` | emit | registry membership changed (plugin add/remove); consumers re-derive state |
| `report/assemble` | waterfall | one integration's reports assemble (AI title/summary, budgets, i18n attach here); policy may transform or reject sections |
| `report/generated` | emit | persistence, MarkPost publish, and RSS generation listen here |
| `notification/build` | serial | the target integration is the sole author: it fills the accumulator payload from its own `RunResult` and report output |
| `notification/dispatch` | parallel | channels send; concurrent dispatches do not mutually exclude |
| `run/completed` | emit | the final `RunOutcome` (exit code 0/1/2, `cli/outcome.py`) |

Firing granularity is streaming: the integration/report/notification families fire per subject as it completes, so an integration that finishes early reports and dispatches early. Barrier-style consumption (a digest over everything) is an accumulating policy listener, not a runner mode.

## Integration protocol

`src/progress/integrations/base.py` defines five lifecycle hooks with strict responsibilities: `setup` (receive shared dependencies), `sync` (config → state reconciliation, no external fetch), `run` (pull external data, diff against state, AI analysis, persist), `build_notification` (author this integration's aggregated notification(s); the default produces none), `teardown`. A `RunResult` carries two channels with different consumers: `reports` feeds the reports pipeline (aggregated render, AI title/summary, DB persist, optional MarkPost publish); `events` are business records (snapshots, checkpoints, observability) and are never dispatched to notification channels.

Registration is `@register("<name>")` plus `importlib.metadata` entry_points discovery (group `progress.integrations`), so third-party packages register without touching the core. Each integration is a self-contained package: `config.py` (pydantic, `extra="forbid"`), `models.py`, `tracker.py`, and its own `migrations/`, `templates/`, `locales/`, `prompts/`.

## Scheduling and live reload

Scheduling runs in process. The scheduler entry (croniter) ships in the base tree; the scheduled-run consumer turns its cron fires into pipeline runs on `core.schedule.cron` from the DB config (`PROGRESS_SCHEDULE_CRON` is the container compatibility fallback). The container runs one API process with the all-in-one profile — no external cron daemon.

Composition changes without a restart, in four layers (`runtime/composition.py`, `dev_reload.py`, `plugin_install.py`): L0 `reload_config` re-merges the layered config and restarts only the rows that read a `CoreConfig` field which changed (each row declares those fields; a plugin section restarts just its integration); L1 `recompose` re-reads the patch layers and applies a transactional diff — a failed re-activation rolls back; L2 is dev-mode module hot-replacement (`progress serve --dev-plugin-watch`); L3 is third-party plugin install (`progress plugin add`, uv into `<state_home>/plugins/`, activation is a recompose). Shipped profile layers (`runtime/profiles/`: base, run, serve, all-in-one) and the user patch (`<state_home>/composition/user.patch.toml`) adjust structure only — `disabled`/`inject` — because business configuration lives in DB config namespaces.

## Naming rules

The domain verbs are `run`, `sync`, `setup`, `teardown`, `dispatch`, `analyze` — not `check`, `process`, `handle`. Result types end in `Outcome`, `Result`, `Payload`, `Event`; the notification-authoring hook is `build_notification`. Tuning values a user never changes are domain-module constants (`GIT_TIMEOUT`, `HTTP_TIMEOUT`, `AI_RETRIES`, `MAX_INCREMENTAL_COMMITS`) — not config keys, not a shared `consts.py`.

## Where new behavior goes

A new integration lands as a self-contained package under `src/progress/integrations/<name>/` behind `@register`; a new config item starts in the pydantic models in `src/progress/config/root.py` (or the integration's own `config.py`), then regenerates the OpenAPI contract and the example TOML. A new model goes in `src/progress/db/models/` (or the integration's own) with its migration; a new HTTP route in `src/progress/api/routes/`; an integration's report template in its own `templates/`, an aggregated pipeline template in `src/progress/cli/reports/templates/reports/`; a new notification channel in `src/progress/cli/notifications/channels/`; a new pipeline policy as a listener on the event catalog. Agent workflow instructions go to `.agents/skills/`, decision rationale to `.agents/rfcs/` under the [RFC rules](../.agents/rfcs/README.md). The placement rules for prose live in the [documentation standard](AGENTS.md) and the pairing contract in the [bilingual documentation contract](i18n/README.md).

The contributor entry points are in [development.md](development.md).
