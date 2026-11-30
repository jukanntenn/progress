# RFC: Configuration documentation consolidates into docs/config; examples generate from the schema

Status: implemented

[English](2026-11-30-config-documentation-consolidation.zh.md) | 中文

## Problem

The config system's design lived twice — spec 02 (`specs/redesign/02-config-system.md`, the authoritative design contract) and `docs/config.md`/`docs/config.zh.md` (the user reference) — and both had drifted from each other and from the code. `docs/config` documented repo lookback fields that never existed in the model (`max_reenabled_lookback_commits`, `reenabled_stale_days`), a retired changelog parser enum (`html_chinese_version`), an env-precedence claim the loader did not honor (fixed by the [precedence RFC](../bug-fix/2026-11-30-config-env-precedence.md)), and hand-maintained field catalogs that rotted with every model change. Spec 02 carried a code-constant table whose values were already wrong (`GIT_TIMEOUT`), a `validate_feature_availability()` helper that was never built, and config listings missing half the shipped fields (`auth`, `schedule`, `github.proxy`, `analysis.base_url`, `feed`, `v2ex`). Editing any config key meant touching hand-written catalogs in four places.

## Decision

**One documentation home.** `docs/config.md` + `docs/config.zh.md` own the config system's design and behavior; the spec-02 file is retired to a stub pointing there, and the `00-overview.md` index row marks the retirement. The design statements the documents make — the two-class owner split, zero-config degradation, the plaintext secret round-trip, internal-field protection — remain the contract of record even where implementation still lags; the gaps are named in Deferred rather than silently corrected in prose.

**The models own the field catalogs.** `scripts/export_config_examples.py` renders `config.example.toml` and `config.example.db.toml` from the Pydantic config models: defaults, `Field(examples=...)` values for required sample entries, description-derived comments, and secret/enum/range hints; each render is parsed back and validated against the same models before it is written, and rendering is deterministic. The committed examples are generated artifacts — never edited by hand. `--check` diffs them against the schema and exits 1 on drift.

**Prose stops restating fields.** The merged document links precedence, seed, and scheduling semantics to behavior and points at the generated examples for keys and values, so a model change requires only rerunning the generator.

## Testing

`tests/unit/scripts/test_export_config_examples.py` pins the render contract: section coverage (core plus every registered integration), the Ansible file carrying only `state_home`, both renders validating against live models, determinism, required-field-without-examples rejection, and `--check` exit codes for missing, matching, and drifted files. One test runs `--check` against the committed repository root, so a model change without regenerating the examples fails pytest.

## Deferred

Known gaps recorded rather than fixed here:

- The container exports `CONFIG_FILE` (Dockerfile, s6 run script) while the app reads `PROGRESS_CONFIG`, so a mounted `config.toml` is silently ignored in the official image; the fix touches `docker/Dockerfile` and the deployment docs.
- `schedule.cron` accepts invalid expressions on write, and a bad stored value crashes serve-tree boot (`CroniterBadCronError` → `BootError`); the `CronExpression` validator the feed section uses should gate the global field too.
- `markpost.enabled=true` with an empty `url` is documented as degrade-with-warning but actually raises `ProgressException` at publish time, reported as a run error and to Bugsink.
- `config.toml` validates through the full `CoreConfig`, so Web-class flat keys are accepted despite the Ansible-class-only contract.
- `specs/integrations/changelog.md` still lists the retired `html_chinese_version` parser enum; the per-integration specs were not consolidated in this change.
- `docker/docker-compose.yml`'s quick start tells users to rename `config.example.db.toml` to `config.toml` — instructions that would fail validation.
- `--check` is not wired into `scripts/check_drift.py`/CI; the pytest corpus test above enforces the same invariant, but a drift-job entry would surface it pre-push.
- Cron expressions are evaluated in the process-local timezone (`TZ`, pinned to `UTC` in the image), not `core.timezone`; the `timezone` field description still claims it drives scheduling.
- Zero-config AI gating checks `analysis.provider` and `analysis.model` only; an empty `api_key` does not disable AI analysis, contrary to the documented provider/api-key condition.
- `POST /api/v1/config/reload`, `GET|PUT /api/v1/config/language`, and `POST /api/v1/config/notifications/test` are documented nowhere under `docs/`.
- Stale in-code docstrings: `seed_from_file` (references a nonexistent `_validate_section`, claims core passes through unvalidated), `ConfigSectionResponse` and `LanguageUpdateRequest` (describe masked secrets).
- `docs/deployment.md` still describes the retired supercronic cron path for `PROGRESS_SCHEDULE_CRON`.
- The CLI commands default `--config` to `config.toml` and exit 2 when it is missing; the zero-config path (no config file) is reachable only through the ASGI entry.

## Alternatives considered

**Keep both documents and sync them by review.** It lost: review-based syncing is what produced the drift this RFC fixes — duplicated design prose plus four hand-maintained field catalogs already diverged from the models.

**Generate the docs themselves from the schema.** It lost: prose needs narrative (precedence, seed semantics, degradation), not a rendered field dump; the example files are the artifact users actually copy, and keeping the field dump out of a bilingual document also keeps it out of the pairing gate's byte-identical code-fence contract.

**Retire `docs/config` and keep the spec as the single home.** It lost: the spec tree is the design contract, gated by the repo's spec-edit rules and not bilingual; user-facing configuration guidance belongs in `docs/`, where the pairing contract keeps English and Chinese equal.

## Consequences

- One home per config fact: the documents own design and behavior, the models own fields, the generator owns the examples, the RFCs own decisions.
- Field catalogs can no longer rot silently: a model change without regenerating the examples fails pytest.
- Spec 02 no longer claims authority it does not maintain; readers land on one current document in their language.
