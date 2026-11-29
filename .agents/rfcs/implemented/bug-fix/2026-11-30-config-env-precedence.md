# RFC: PROGRESS_* environment variables override file and DB config

Status: implemented

[English](2026-11-30-config-env-precedence.zh.md) | 中文

## Problem

The documented precedence — env > config source > code defaults — was the opposite of the actual precedence. `CoreConfig` is a pydantic-settings `BaseSettings`, but every file/DB load path validates a plain dict: `load_config` calls `CoreConfig.model_validate(file_payload)` and `merge_db_config` calls `CoreConfig.model_validate(db_row)`, and `model_validate` never consults the settings-source machinery. Environment variables reached the model only through the zero-argument constructor, so a deployer setting `PROGRESS_STATE_HOME` next to a `config.toml` that also carries `state_home` got the file value silently; the same silent-ignore applied to every `PROGRESS_*` variable on the serve path, where the DB row exists and therefore won every key it held.

## Decision

Both load paths layer an environment source on top before validation. `load_config` merges the env layer over the parsed file payload; `merge_db_config` merges it over the DB row. The layer comes from pydantic-settings' own `EnvSettingsSource(CoreConfig)()`, so the `PROGRESS_` prefix, the `__` nesting separator, and value parsing stay single-sourced with the model; a small leaf-wise merge overlays the env values, so `PROGRESS_GITHUB__GH_TOKEN` overrides that one key and leaves sibling DB values intact.

`state_home` keeps its Ansible-owned merge rule — the DB cannot move it — but a `PROGRESS_STATE_HOME` env var now overrides the file's value, as the deployment docs always claimed. The write path is deliberately untouched: `set_config` validates the submitted payload without the env layer, so what a client submits is exactly what is stored, and ambient environment values can never leak into the database through an API write.

## Testing

`tests/unit/test_config.py::TestEnvPrecedence` pins the contract end to end: env over file, env filling keys the file omits, env over a DB leaf with siblings intact and the DB dict unmutated, env over the seed without baking into the stored DB row, an invalid env value refusing startup loudly, and `set_config` storing the submitted value under ambient env. The unit and component conftest fixtures scrub ambient `PROGRESS_*` so a developer's shell exports cannot skew any test.

## Alternatives considered

**Override `settings_customise_sources` on `CoreConfig`.** It lost: every load path validates through `model_validate`, which never consults the sources hook; rerouting the loader through settings construction would plumb init kwargs through three call sites and still require a custom file source — more surface for the same result.

**Pass the merged payload as constructor kwargs (`CoreConfig(**merged)`).** It lost: constructor kwargs outrank env, so env would again lose to file/DB — the exact bug — unless each env-held field were omitted from the kwargs, which amounts to the same leaf merge without a dedicated seam.

**Drop env support and document file/DB-only precedence.** It lost: the shipped container deployments already drive behavior through env (`PROGRESS_SCHEDULE_CRON` fallback, `PROGRESS_AUTH__INITIAL_ADMIN_*` in the e2e compose), and silently ignoring a set variable is the failure mode this fix removes.

## Consequences

- Documented and actual precedence agree everywhere — env > file/DB > code defaults — with `docs/config.md`, `README.md`, and `docs/deployment.md` corrected in the same change ([consolidation RFC](../process/2026-11-30-config-documentation-consolidation.md)).
- The silent-ignore failure mode is gone: an env var can no longer be quietly beaten by a file or DB key.
- Ambient shell exports now matter for local runs that previously only honored them on the zero-config path; the test fixtures scrub them to stay hermetic.
