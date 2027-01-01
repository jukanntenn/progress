"""Unit tests for the ORM schema doc generator (``scripts/export_db_schema.py``).

The generator is the only writer of ``docs/database.md`` and its Chinese pair.
These tests pin the facts it reads from the Tortoise models against the real
app registry (foreign keys, unique / index flags, Python vs DB defaults,
SQLite types), its parity with the DDL tortoise emits for SQLite, and the page
skeleton both languages share.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re

import pytest
from scripts.export_db_schema import (
    MEMORY_DB_URL,
    App,
    Column,
    ForeignKey,
    Schema,
    Table,
    _table,
    collect_schema,
    render,
)
from tortoise import Tortoise, fields
from tortoise.backends.sqlite.schema_generator import SqliteSchemaGenerator
from tortoise.models import Model

from progress.db.tortoise_config import build_tortoise_config


class Tag(Model):
    items = fields.ManyToManyField("core.Report")

    class Meta:
        app = "core"


@pytest.fixture
def schema() -> Schema:
    apps = Tortoise.apps
    assert apps is not None
    return collect_schema(build_tortoise_config(MEMORY_DB_URL), apps.apps)


def _table_of(schema: Schema, name: str) -> Table:
    return next(table for table in schema.tables if table.name == name)


def _column_of(schema: Schema, table: str, name: str) -> Column:
    return next(column for column in _table_of(schema, table).columns if column.name == name)


def _code_spans(text: str) -> list[str]:
    return re.findall(r"`[^`]+`", text)


def _heading_levels(text: str) -> list[str]:
    return [line.split(" ")[0] for line in text.splitlines() if line.startswith("#")]


def _bullets(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("- ")]


def test_apps_follow_core_first_then_alphabetical_order(schema: Schema) -> None:
    assert [app.label for app in schema.apps] == ["core", "changelog", "feed", "proposal", "repo", "v2ex"]


def test_every_configured_app_is_documented(schema: Schema) -> None:
    assert {app.label for app in schema.apps} == set(build_tortoise_config(MEMORY_DB_URL)["apps"])


def test_tables_are_sorted_and_carry_their_code_location(schema: Schema) -> None:
    core = schema.apps[0]
    assert [table.name for table in core.tables] == ["auth_handoffs", "batches", "config", "reports", "users"]
    assert (core.models_module, core.migrations) == ("progress.db.models", Path("src/progress/db/migrations"))
    assert (core.tables[0].model, core.tables[0].source) == (
        "AuthHandoff",
        Path("src/progress/db/models/auth_handoff.py"),
    )


def test_generated_primary_key_is_the_sqlite_autoincrement_rowid(schema: Schema) -> None:
    column = _column_of(schema, "batches", "id")
    assert (column.orm_type, column.sql_type, column.nullable, column.default) == ("IntField", "INTEGER", False, None)
    assert column.constraints == ("PRIMARY KEY AUTOINCREMENT",)


def test_natural_primary_key_has_no_autoincrement(schema: Schema) -> None:
    column = _column_of(schema, "config", "section")
    assert (column.sql_type, column.constraints) == ("VARCHAR(64)", ("PRIMARY KEY",))


def test_foreign_key_column_and_relation(schema: Schema) -> None:
    column = _column_of(schema, "proposals", "tracker_id")
    assert (column.orm_type, column.sql_type, column.nullable) == ("IntField", "INT", False)
    assert column.constraints == ("REFERENCES proposal_tracker_states (id) ON DELETE CASCADE",)
    assert schema.foreign_keys == (
        ForeignKey(
            relation="Proposal.tracker",
            column="proposals.tracker_id",
            target="proposal_tracker_states.id",
            on_delete="CASCADE",
        ),
    )


def test_unique_index_and_unique_together(schema: Schema) -> None:
    assert _column_of(schema, "users", "username").constraints == ("UNIQUE", "INDEX")
    assert _column_of(schema, "changelog_trackers", "url").constraints == ("UNIQUE",)
    assert _table_of(schema, "batches").indexes == ("UNIQUE (`report_id`, `seq`)",)
    assert _table_of(schema, "reports").indexes == ()
    assert _table_of(schema, "users").indexes == ("UNIQUE (`oidc_issuer`, `oidc_sub`)",)
    assert _column_of(schema, "auth_handoffs", "token_hash").constraints == ("UNIQUE", "INDEX")


def test_python_default_and_db_default_are_reported_separately(schema: Schema) -> None:
    track = _column_of(schema, "repositories", "track_commits")
    assert (track.orm_type, track.sql_type, track.default, track.db_default) == ("BooleanField", "INT", "True", "True")
    active = _column_of(schema, "users", "is_active")
    assert (active.default, active.db_default) == ("True", None)
    assert _column_of(schema, "changelog_trackers", "proxy").db_default == '""'
    assert _column_of(schema, "reports", "report_type").default == '"repo_update"'
    assert _column_of(schema, "reports", "created_at").default == "now_utc()"
    assert _column_of(schema, "config", "data").default == "dict()"


def test_nullability(schema: Schema) -> None:
    assert _column_of(schema, "reports", "repo_id").nullable is True
    assert _column_of(schema, "reports", "commit_hash").nullable is False


def test_orm_type_carries_sizing_parameters(schema: Schema) -> None:
    assert _column_of(schema, "changelog_trackers", "url").orm_type == "CharField(max_length=1024)"
    assert _column_of(schema, "feed_trackers", "feed_id").orm_type == "BigIntField"


def test_docstring_becomes_single_line_paragraphs(schema: Schema) -> None:
    docstring = _table_of(schema, "feed_trackers").docstring
    assert len(docstring) == 2
    assert all("\n" not in paragraph for paragraph in docstring)
    assert _table_of(schema, "reports").docstring == ()


def test_columns_match_the_sqlite_ddl_tortoise_emits(schema: Schema) -> None:
    ddl = SqliteSchemaGenerator(Tortoise.get_connection("default")).get_create_schema_sql()
    emitted = {
        table_name: re.findall(r'^\s{4}"(\w+)" ([^,\s]+)', body, flags=re.MULTILINE)
        for table_name, body in re.findall(
            r'CREATE TABLE IF NOT EXISTS "(\w+)" \((.*?)\)(?: /\*.*?\*/)?;', ddl, flags=re.DOTALL
        )
    }
    documented = {table.name: [(column.name, column.sql_type) for column in table.columns] for table in schema.tables}
    assert documented == emitted


def test_both_languages_share_one_skeleton(schema: Schema) -> None:
    en = render(schema, "en")
    zh = render(schema, "zh")
    assert en.startswith("# Database schema\n\nEnglish | [中文](database.zh.md)\n\n")
    assert zh.startswith("# 数据库表结构\n\n[English](database.md) | 中文\n\n")
    assert _code_spans(en) == _code_spans(zh)
    assert _heading_levels(en) == _heading_levels(zh)
    assert _bullets(en) == _bullets(zh)


def test_index_links_resolve_to_table_headings(schema: Schema) -> None:
    text = render(schema, "en")
    anchors = re.findall(r"\]\(#(\w+)\)", text)
    assert len(anchors) == len(schema.tables)
    assert all(f"### `{anchor}`" in text for anchor in anchors)
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert not any(line != line.rstrip() for line in text.splitlines())


def _pets_schema(docstring: tuple[str, ...] = ("A pet.", "It has an owner.")) -> Schema:
    owner = Column(
        name="owner_id",
        attr="owner",
        orm_type="IntField",
        sql_type="INT",
        nullable=True,
        default=None,
        db_default=None,
        constraints=("INDEX",),
    )
    pets = Table(
        name="pets",
        app="core",
        model="Pet",
        source=Path("src/progress/db/models/pet.py"),
        docstring=docstring,
        columns=(owner,),
        indexes=("INDEX (`name`)",),
        foreign_keys=(),
    )
    return Schema(apps=(App(label="core", models_module="progress.db.models", migrations=None, tables=(pets,)),))


def test_renamed_column_shows_its_orm_attribute() -> None:
    page = render(_pets_schema(), "en")
    assert "| `owner_id` (field `owner`) | `IntField` | `INT` | yes | — | — | INDEX |" in page
    assert "Models `progress.db.models` · migrations —" in page
    assert "A pet.\n\nIt has an owner.\n\n| Column |" in page
    assert "- INDEX (`name`)" in page
    assert "## Foreign keys" not in page


def test_renamed_column_hint_is_localized() -> None:
    page = render(_pets_schema(), "zh")
    assert "| `owner_id`（字段 `owner`） | `IntField` | `INT` | 是 | — | — | INDEX |" in page
    assert "模型 `progress.db.models` · 迁移 —" in page


def test_pipes_inside_docstrings_cannot_break_the_table() -> None:
    schema = _pets_schema(docstring=("a | b",))
    patched = Schema(apps=(replace(schema.apps[0], tables=(replace(schema.apps[0].tables[0], docstring=("a | b",)),)),))
    assert "| [`pets`](#pets) | `core` | a \\| b |" in render(patched, "en")


def test_many_to_many_fields_fail_loud() -> None:
    with pytest.raises(NotImplementedError, match=r"core\.Tag declares many-to-many fields \['items'\]"):
        _table(Tag, "core")
