# RFC: Retire the redesign specs tree

Status: implemented

English | [中文](2026-12-26-retire-the-redesign-specs.zh.md)

## Problem

`specs/` held the pre-implementation design contract for the redesign — `redesign/00-17` plus one file per integration — written before the code existed. Every spec has since shipped, and its content split along the line the [RFC contract](../../README.md) already draws: what the system *is* belongs to `docs/` and the source, *why it is that way* to `.agents/rfcs/`. The tree became a third copy that nobody owned. It sat outside every documentation gate — Chinese only, unbudgeted, its links unchecked — and drifted wherever the code moved on: the API spec mandated no application auth while the auth subsystem is always active, the CLI spec described a thick `cli/core.py` that is a thin wrapper over the runtime runner, the container spec still ran supercronic, and the integration protocol had grown a fifth hook. About six hundred lines of comments, docstrings, templates, and test names cited a spec number, section, feature, or task code as their authority, so the stale text was also the thing the code pointed at.

## Decision

The tree is deleted, and this record is its disposition. Current state lives in [architecture.md](../../../../docs/architecture.md) — composition model, pipeline events, integration protocol, scheduling, naming — and in the per-domain pages; decisions live in the RFCs named below; git history holds the last text of every spec.

### Disposition of each spec

| Spec | Current state | Decisions |
|---|---|---|
| 00 overview | `PRINCIPLES.md`, architecture.md | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md), Preserved rationale below |
| 01 project structure | root `AGENTS.md`, architecture.md | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 02 config system | [config.md](../../../../docs/config.md) | [config consolidation](2026-11-30-config-documentation-consolidation.md) |
| 03 database | [database.md](../../../../docs/database.md), [migrations.md](../../../../docs/migrations.md) | [config in the database](../architecture/2026-06-26-config-database-single-source.md) |
| 04 observability | [observability.md](../../../../docs/observability.md), [monitoring.md](../../../../docs/monitoring.md) | [OTLP wiring](../architecture/2026-10-04-otlp-observability-wiring.md), [single wiring point](../architecture/2026-12-14-observability-single-wiring-point.md), [secret redaction](../bug-fix/2026-12-14-telemetry-secret-redaction.md) |
| 05 CLI | [cli-help.md](../../../../docs/cli-help.md), `cli/outcome.py` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 06 integration plugin | architecture.md, `integrations/base.py` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 07 git and HTTP clients | `cli/git/local.py`, `cli/git/github.py` | — |
| 08 AI analysis | `cli/ai/agent.py` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 09 reports | `cli/reports/pipeline.py` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 10 notifications | `cli/notifications/base.py`, `runtime/notifications.py` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| 11 i18n | `utils/i18n.py`, [development.md](../../../../docs/development.md) | — |
| 12 API server | `api/`, [users.md](../../../../docs/users.md) | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md), [deploy playbook ownership](../architecture/2026-12-20-deploy-playbook-ownership.md) |
| 13 frontend | `web/AGENTS.md` | — |
| 14 container | [deployment.md](../../../../docs/deployment.md), `docker/Dockerfile` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md), [two-tier deployments](../architecture/2026-10-03-two-tier-deployments-staging-oect-production-fn.md) |
| 15 testing | [testing.md](../../../../docs/testing.md), [ci-cd.md](../../../../docs/ci-cd.md) | [document corpus gates](2026-09-07-document-corpus-gates.md) |
| 16 naming | architecture.md | — |
| 17 dependency catalog | `pyproject.toml` | [kernel](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) |
| integrations: repo, changelog, proposal, feed | `integrations/<name>/`, their e2e suites, [proposal_tracking.md](../../../../docs/proposal_tracking.md) | [changelog proxy fetch](../../proposed/bug-fix/2026-10-08-changelog-proxy-fetch.md) |

A dash means the surviving rationale is carried by the docstrings or rules named in the row, not by an RFC.

### Preserved rationale

Four design rules, two rejected alternatives, and one dependency pin have no other home and are kept here:

- **Convention over configuration; zero configuration.** The composition boots on code defaults when no configuration is given, and a missing prerequisite disables the one capability that needs it and logs the fact instead of exiting. The loader honors this whenever no config path is passed; the CLI commands default `--config` to `config.toml` and refuse to start when that file is missing ([config.md](../../../../docs/config.md) states the loading behavior).
- **High cohesion.** Every domain package owns its models, migrations, templates, and locales and exposes only an interface; a plugin is fully self-contained.
- **YAGNI.** A capability nobody runs yet is not designed. The overview's no-auth rule is the one that later reversed: the auth subsystem is always active ([users.md](../../../../docs/users.md)).
- **Secure defaults.** Secret redaction, template autoescaping, sanitized Markdown, and a non-root container are on and not optional.
- **One composition root for both entry packages — rejected.** The API reads persisted data and never triggers tracking, and a short-lived CLI and a long-lived server share no lifecycle worth a common root.
- **`contrib/` — rejected** in favor of `integrations/`: it implied optional third-party code while everything was built in.
- **aiohttp is pinned below 3.11** so the `aioresponses` mock on the GitHub API path stays compatible.

### References

Comments, docstrings, marker descriptions, and test names dropped their references into the tree — spec numbers, section numbers, and the per-integration specs' feature and task codes; a comment that leaned on a spec section now stands on its own or links its surviving home. The generated pages — `database.md`, `cli-help.md`, `config.example.db.toml`, `web/openapi.json` — are regenerated from the cleaned sources, and root `AGENTS.md`, `docs/AGENTS.md`, and `web/AGENTS.md` no longer list the tree or gate its edits. Tortoise records each model's docstring as its table description inside the applied migration, so the five integration `0001_initial` migrations had their `table_description` metadata edited to match the cleaned docstrings — the schema is untouched, and the migration recorder never verifies file content.

## Alternatives considered

**Keep the tree and update every spec to match the code.** It lost: each spec would become a Chinese-only restatement of facts the code, the generated pages, and architecture.md already carry, maintained by hand outside the gates — the drift this change removes would return with the next refactor.

**Freeze the tree as a historical archive.** It lost: a frozen copy that still mandates no auth and a supercronic sidecar misleads whoever reads it as design; git history already is the archive, and the authority citations would keep pointing at it.

**Retire one spec at a time, each with a tombstone as spec 02 was.** It lost: twenty-two stub files and one decision per file for what is a single decision; one record with a disposition table says it once.

## Consequences

`specs/` no longer exists, and the ask-first gate on it in the root instructions is gone with it. Every design fact has exactly one home — code and architecture.md for what is, RFCs for why — and all of it sits inside the pairing, link, and budget gates. The cost: the redesign's reasoning is no longer readable as one document; a reader who wants it follows the table above or the history. This record stays active because it is the only home of the rules in Preserved rationale.
