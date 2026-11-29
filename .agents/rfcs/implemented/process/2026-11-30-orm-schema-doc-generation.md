# RFC: Generate the database schema reference from the ORM models

Status: implemented

English | [中文](2026-11-30-orm-schema-doc-generation.zh.md)

## Problem

The table structure is spread across six model files — the `core` app plus one per integration — so answering "which tables exist" or "what does column X look like" means reading all of them. Hand-maintained inventories demonstrated the failure mode: the app table in [migrations.md](../../../../docs/migrations.md) listed five apps while the registry has six (`v2ex` missing), and a model change had no committed artifact forcing its documentation to move with it (issue [#40](https://github.com/jukanntenn/progress/issues/40)).

## Decision

### One generated pair, one writer

[`scripts/export_db_schema.py`](../../../../scripts/export_db_schema.py) renders `docs/database.md` and `docs/database.zh.md` in one run; the pair is a generated artifact and is never edited by hand. It reads every app that `build_tortoise_config()` registers — the same registry the runtime and the migration CLI use — through `Tortoise.init(..., init_connections=False)`, so generation opens no database connection: everything comes from model metadata.

### What the page records

Per table: SQL column names (with the ORM attribute when they differ), the ORM field with its sizing parameters, the SQLite type, nullability, the Python-side default and the database-level `db_default` in separate columns — the distinction behind the changelog `ADD COLUMN` incident ([changelog proxy RFC](../../proposed/bug-fix/2026-10-08-changelog-proxy-fetch.md)) — plus the constraint set (autoincrement primary key, `UNIQUE`, index, foreign key with its `ON DELETE`), `unique_together` and composite indexes, the model docstring's first paragraphs as the table's purpose, and links to the model file, the models module, and the migrations directory. A top-level index lists every table with its app and purpose, and foreign keys are also collected into one table. Many-to-many fields raise instead of documenting a through table the generator cannot describe.

### The pair stays in sync mechanically

Both languages render from one schema in one run: labels localize, data cells are SQL vocabulary and byte-identical, so the pair's structural signature matches by construction. After regenerating, `hdsh pairing record docs/database.md` re-records the pair. The eighth check in `scripts/check_drift.py` regenerates both files into a temp directory and fails when either differs from the committed bytes, so a model change without its doc update cannot land; a generator failure propagates its exit code. prek's exclude list covers both files: their bytes belong to the generator, not to any mutating hook.

## Testing

`tests/unit/scripts/test_export_db_schema.py` pins the registry facts (foreign key column and `ON DELETE`, `UNIQUE` / `INDEX` flags, Python default versus `db_default`, SQLite types including the autoincrement primary key), the documented columns against the DDL tortoise actually emits for SQLite, and the two languages' shared skeleton. `tests/component/test_check_drift_database_doc.py` pins the drift verdicts — green on the committed pair, red on a stale English side, and the generator's exit code propagating.

## Alternatives considered

**Hand-maintained schema docs.** The migrations.md inventory drift (five of six apps) is what this decision replaces; every model change would repeat it.

**Introspect a live database.** SQLite `PRAGMA` needs a real database file and reports SQL-level facts without the ORM's intent — field names, Python defaults, `on_delete` — while the ORM schema is the source the migrations derive from.

**An ER diagram instead of tables.** Compact for relationships, but not a lookup surface for column types, defaults, and nullability, and harder to review as text.

**aerich-style autodoc.** aerich is deprecated for tortoise-orm ≥ 1.0 and unused here; tortoise's own model metadata already carries everything the page needs.

## Consequences

- A model change now ships three artifacts: the migration, the regenerated doc pair, and the re-recorded pairing record; the drift check fails the push otherwise. CI and local run the identical command.
- Docstring quality now surfaces in documentation: models without a docstring document their purpose as "—", and improving a table's description means editing the model.
- The generator relies on tortoise's model metadata (`_meta`); a tortoise upgrade that reshapes those attributes fails the generator loudly rather than rendering a wrong page.
