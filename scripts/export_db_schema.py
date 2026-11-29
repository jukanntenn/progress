#!/usr/bin/env python3
"""Export the database schema reference from the Tortoise ORM models.

``docs/database.md`` and its Chinese pair ``docs/database.zh.md`` are
generated artifacts: this script reads every app that
``build_tortoise_config()`` registers — the same registry the runtime and the
migration CLI use — and renders one section per table with its columns, keys,
defaults, indexes, and foreign keys. Never edit the pair by hand; regenerate
it after a model change:

    uv run python scripts/export_db_schema.py

``scripts/check_drift.py`` regenerates both files to a temp directory and
fails when the committed pair differs. Cell values are SQL vocabulary and
identical in both languages; only the labels are localized. After
regenerating, re-record the pair with ``hdsh pairing record docs/database.md``.

Usage:
    python scripts/export_db_schema.py [--output-dir docs]
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
import importlib.util
import inspect
import json
from pathlib import Path
import re
from typing import Any, cast

from tortoise import Tortoise
from tortoise.apps import Apps
from tortoise.fields import Field
from tortoise.fields.relational import ForeignKeyFieldInstance
from tortoise.indexes import Index
from tortoise.models import MetaInfo, Model

from progress.db.tortoise_config import APP_LABEL, build_tortoise_config

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "docs"
OUTPUTS = {"en": "database.md", "zh": "database.zh.md"}
DIALECT = "sqlite"
MEMORY_DB_URL = "sqlite://:memory:"
TYPE_PARAMS = ("max_length", "max_digits", "decimal_places")
EMPTY = "—"

LABELS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Database schema",
        "switcher": "English | [中文](database.zh.md)",
        "intro": (
            "Look up every table Progress stores, with its columns, keys, defaults, indexes, and foreign keys. "
            "The page is generated from the Tortoise ORM models by "
            "[`scripts/export_db_schema.py`](../scripts/export_db_schema.py), the same app registry the migrations use, "
            "so do not edit it by hand: after a model change, regenerate it with `uv run python scripts/export_db_schema.py`."
        ),
        "tables": "Tables",
        "table": "Table",
        "app": "App",
        "purpose": "Purpose",
        "foreign_keys": "Foreign keys",
        "relation": "Relation",
        "column": "Column",
        "references": "References",
        "on_delete": "On delete",
        "app_heading": "{label} app",
        "app_line": "Models `{models}` · migrations {migrations}",
        "model_line": "Model `{model}` · {source}",
        "orm_field": "ORM field",
        "sql_type": "SQLite type",
        "nullable": "Nullable",
        "default": "Default",
        "db_default": "DB default",
        "constraints": "Constraints",
        "yes": "yes",
        "no": "no",
        "field": "field",
        "renamed": " ({field} `{attr}`)",
    },
    "zh": {
        "title": "数据库表结构",
        "switcher": "[English](database.md) | 中文",
        "intro": (
            "查阅 Progress 存储的每一张表，包括列、键、默认值、索引与外键。"
            "本页由 [`scripts/export_db_schema.py`](../scripts/export_db_schema.py) "
            "从 Tortoise ORM 模型生成（与迁移使用同一份应用注册表），请勿手工编辑："
            "模型变更后运行 `uv run python scripts/export_db_schema.py` 重新生成。"
        ),
        "tables": "表",
        "table": "表",
        "app": "应用",
        "purpose": "用途",
        "foreign_keys": "外键",
        "relation": "关联字段",
        "column": "列",
        "references": "引用",
        "on_delete": "删除时动作",
        "app_heading": "{label} 应用",
        "app_line": "模型 `{models}` · 迁移 {migrations}",
        "model_line": "模型 `{model}` · {source}",
        "orm_field": "ORM 字段",
        "sql_type": "SQLite 类型",
        "nullable": "可空",
        "default": "默认值",
        "db_default": "数据库默认值",
        "constraints": "约束",
        "yes": "是",
        "no": "否",
        "field": "字段",
        "renamed": "（{field} `{attr}`）",
    },
}


@dataclass(frozen=True)
class Column:
    name: str
    attr: str
    orm_type: str
    sql_type: str
    nullable: bool
    default: str | None
    db_default: str | None
    constraints: tuple[str, ...]


@dataclass(frozen=True)
class ForeignKey:
    relation: str
    column: str
    target: str
    on_delete: str


@dataclass(frozen=True)
class Table:
    name: str
    app: str
    model: str
    source: Path
    docstring: tuple[str, ...]
    columns: tuple[Column, ...]
    indexes: tuple[str, ...]
    foreign_keys: tuple[ForeignKey, ...]


@dataclass(frozen=True)
class App:
    label: str
    models_module: str
    migrations: Path | None
    tables: tuple[Table, ...]


@dataclass(frozen=True)
class Schema:
    apps: tuple[App, ...]

    @property
    def tables(self) -> tuple[Table, ...]:
        return tuple(table for app in self.apps for table in app.tables)

    @property
    def foreign_keys(self) -> tuple[ForeignKey, ...]:
        return tuple(sorted((key for table in self.tables for key in table.foreign_keys), key=lambda key: key.column))


def _meta(model: type[Model]) -> MetaInfo:
    return model._meta  # noqa: SLF001


def _relative(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path


def _list(names: Iterable[str]) -> str:
    return ", ".join(f"`{name}`" for name in names)


def _column_of(fields_map: dict[str, Field[Any]], name: str) -> str:
    return fields_map[name].source_field or name


def _orm_type(field: Field[Any]) -> str:
    name = type(field).__name__.removesuffix("Instance")
    params = ", ".join(f"{key}={value}" for key, value in field.constraints.items() if key in TYPE_PARAMS)
    return f"{name}({params})" if params else name


def _sql_type(field: Field[Any]) -> str:
    # SQLite renders every generated primary key through one fixed fragment, whatever the field class.
    return "INTEGER" if field.pk and field.generated else str(field.get_for_dialect(DIALECT, "SQL_TYPE"))


def _literal(value: Any) -> str:
    return json.dumps(value) if isinstance(value, str) else repr(value)


def _default(field: Field[Any]) -> str | None:
    if getattr(field, "auto_now_add", False):
        return "auto_now_add()"
    if field.default is None:
        return None
    if callable(field.default):
        return f"{field.default.__name__}()"
    return _literal(field.default)


def _db_default(field: Field[Any]) -> str | None:
    if not field.has_db_default():
        return None
    value = field.db_default
    if hasattr(value, "get_sql"):
        return value.get_sql(dialect=DIALECT)
    return _literal(value)


def _constraints(field: Field[Any]) -> tuple[str, ...]:
    tokens = []
    if field.pk:
        tokens.append("PRIMARY KEY AUTOINCREMENT" if field.generated else "PRIMARY KEY")
    elif field.unique:
        tokens.append("UNIQUE")
    if field.index and not field.pk:
        tokens.append("INDEX")
    reference = getattr(field, "reference", None)
    if reference is not None and reference.db_constraint:
        target = reference.to_field_instance.source_field or reference.to_field_instance.model_field_name
        tokens.append(
            f"REFERENCES {_meta(reference.related_model).db_table} ({target}) ON DELETE {reference.on_delete}"
        )
    return tuple(tokens)


def _foreign_key(model: type[Model], name: str) -> ForeignKey | None:
    meta = _meta(model)
    field = cast("ForeignKeyFieldInstance[Any]", meta.fields_map[name])
    if not field.db_constraint:
        return None
    target = field.to_field_instance.source_field or field.to_field_instance.model_field_name
    return ForeignKey(
        relation=f"{model.__name__}.{name}",
        column=f"{meta.db_table}.{_column_of(meta.fields_map, field.source_field or name)}",
        target=f"{_meta(field.related_model).db_table}.{target}",
        on_delete=str(field.on_delete),
    )


def _format_index(index: Index | tuple[str, ...], fields_map: dict[str, Field[Any]]) -> str:
    if not isinstance(index, Index):
        return f"INDEX ({_list(_column_of(fields_map, name) for name in index)})"
    columns = [_column_of(fields_map, name) for name in index.fields] or [
        str(expression) for expression in index.expressions
    ]
    head = " ".join(part for part in ("INDEX", index.INDEX_TYPE, f"`{index.name}`" if index.name else "") if part)
    return f"{head} ({_list(columns)}){index.extra}"


def _docstring(model: type[Model]) -> tuple[str, ...]:
    text = inspect.cleandoc(model.__doc__ or "")
    paragraphs = (" ".join(paragraph.split()) for paragraph in text.split("\n\n") if paragraph.strip())
    return tuple(re.sub(r"``([^`]+)``", r"`\1`", paragraph) for paragraph in paragraphs)


def _column(attr: str, name: str, field: Field[Any]) -> Column:
    return Column(
        name=name,
        attr=attr,
        orm_type=_orm_type(field),
        sql_type=_sql_type(field),
        nullable=field.null,
        default=_default(field),
        db_default=_db_default(field),
        constraints=_constraints(field),
    )


def _table(model: type[Model], app: str) -> Table:
    meta = _meta(model)
    if meta.m2m_fields:
        raise NotImplementedError(
            f"{meta.full_name} declares many-to-many fields {sorted(meta.m2m_fields)}; "
            "scripts/export_db_schema.py cannot document their through table yet"
        )
    columns = tuple(_column(attr, name, meta.fields_map[attr]) for attr, name in meta.fields_db_projection.items())
    indexes = [
        f"UNIQUE ({_list(_column_of(meta.fields_map, name) for name in unique)})" for unique in meta.unique_together
    ]
    indexes += [_format_index(index, meta.fields_map) for index in meta.indexes]
    relations = sorted([*meta.fk_fields, *meta.o2o_fields])
    return Table(
        name=meta.db_table,
        app=app,
        model=model.__name__,
        source=_relative(Path(inspect.getsourcefile(model) or "")),
        docstring=_docstring(model),
        columns=columns,
        indexes=tuple(indexes),
        foreign_keys=tuple(key for name in relations for key in (_foreign_key(model, name),) if key is not None),
    )


def _package_dir(module: str | None) -> Path | None:
    spec = importlib.util.find_spec(module) if module else None
    if spec is None or not spec.submodule_search_locations:
        return None
    return _relative(Path(next(iter(spec.submodule_search_locations))))


def _app(label: str, config: dict[str, Any], models: dict[str, type[Model]]) -> App:
    tables = sorted((_table(model, label) for model in models.values()), key=lambda table: table.name)
    return App(
        label=label,
        models_module=", ".join(config.get("models", ())),
        migrations=_package_dir(config.get("migrations")),
        tables=tuple(tables),
    )


def collect_schema(config: dict[str, Any], apps: dict[str, dict[str, type[Model]]]) -> Schema:
    """Describe every registered app: ``config`` is ``build_tortoise_config()`` output and ``apps`` ``Tortoise.apps.apps``."""
    order = sorted(apps, key=lambda label: (label != APP_LABEL, label))
    return Schema(apps=tuple(_app(label, config["apps"].get(label, {}), apps[label]) for label in order))


async def load_schema() -> Schema:
    """Register the configured apps the way the migration CLI does, without opening a connection."""
    config = build_tortoise_config(MEMORY_DB_URL)
    await Tortoise.init(config=config, init_connections=False)
    try:
        return collect_schema(config, cast("Apps", Tortoise.apps).apps)
    finally:
        await Tortoise.close_connections()


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _source_line(table: Table, template: str) -> str:
    path = table.source.as_posix()
    link = f"[`{path}`](../{path})" if not table.source.is_absolute() else f"`{path}`"
    return template.format(model=table.model, source=link)


def _column_row(column: Column, labels: dict[str, str]) -> str:
    name = f"`{column.name}`" + (
        labels["renamed"].format(field=labels["field"], attr=column.attr) if column.name != column.attr else ""
    )
    cells = (
        name,
        f"`{column.orm_type}`",
        f"`{column.sql_type}`",
        labels["yes"] if column.nullable else labels["no"],
        column.default or EMPTY,
        column.db_default or EMPTY,
        ", ".join(column.constraints),
    )
    return "| " + " | ".join(_cell(cell) for cell in cells) + " |"


def _table_section(table: Table, labels: dict[str, str]) -> list[str]:
    lines = [f"### `{table.name}`", "", _source_line(table, labels["model_line"]), ""]
    for paragraph in table.docstring:
        lines += [paragraph, ""]
    header = (
        labels["column"],
        labels["orm_field"],
        labels["sql_type"],
        labels["nullable"],
        labels["default"],
        labels["db_default"],
        labels["constraints"],
    )
    lines += ["| " + " | ".join(header) + " |", "|---|---|---|---|---|---|---|"]
    lines += [_column_row(column, labels) for column in table.columns]
    lines.append("")
    if table.indexes:
        lines += [f"- {index}" for index in table.indexes]
        lines.append("")
    return lines


def _app_section(app: App, labels: dict[str, str]) -> list[str]:
    migrations = f"`{app.migrations.as_posix()}/`" if app.migrations else EMPTY
    lines = [
        f"## {labels['app_heading'].format(label=f'`{app.label}`')}",
        "",
        labels["app_line"].format(models=app.models_module, migrations=migrations),
        "",
    ]
    for table in app.tables:
        lines += _table_section(table, labels)
    return lines


def render(schema: Schema, lang: str) -> str:
    """Render the schema as the Markdown page for ``lang`` (``en`` or ``zh``)."""
    labels = LABELS[lang]
    lines = [f"# {labels['title']}", "", labels["switcher"], "", labels["intro"], ""]

    lines += [
        f"## {labels['tables']}",
        "",
        f"| {labels['table']} | {labels['app']} | {labels['purpose']} |",
        "|---|---|---|",
    ]
    for table in sorted(schema.tables, key=lambda item: item.name):
        purpose = _cell(table.docstring[0]) if table.docstring else EMPTY
        lines.append(f"| [`{table.name}`](#{table.name}) | `{table.app}` | {purpose} |")
    lines.append("")

    if schema.foreign_keys:
        lines += [
            f"## {labels['foreign_keys']}",
            "",
            f"| {labels['relation']} | {labels['column']} | {labels['references']} | {labels['on_delete']} |",
            "|---|---|---|---|",
            *(
                f"| `{key.relation}` | `{key.column}` | `{key.target}` | `{key.on_delete}` |"
                for key in schema.foreign_keys
            ),
            "",
        ]

    for app in schema.apps:
        lines += _app_section(app, labels)
    return "\n".join(lines).rstrip("\n") + "\n"


async def export(output_dir: Path) -> tuple[Path, ...]:
    """Write every language version of the page into ``output_dir``; return the written paths."""
    schema = await load_schema()
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for lang, filename in OUTPUTS.items():
        path = output_dir / filename
        path.write_text(render(schema, lang), encoding="utf-8")
        written.append(path)
    return tuple(written)


def main() -> None:
    """Export the schema doc pair to the output directory."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory that receives database.md and database.zh.md (default: docs/).",
    )
    args = parser.parse_args()
    for path in asyncio.run(export(args.output_dir)):
        print(f"Database schema doc written to {path}")


if __name__ == "__main__":
    main()
