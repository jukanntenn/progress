"""``config_keys`` stays honest: declared keys are real fields, and shipped rows declare what they read.

A config reload restarts a row only when one of its declared fields changed, so an undeclared read
would keep a stale value after that field changes without anything failing. These checks turn that
silent case into a test failure at the point where the declaration and the read drift apart.
"""

from __future__ import annotations

import inspect
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any

import pytest

from progress.config.root import CoreConfig
from progress.integrations.registry import discover_integrations
from progress.kernel import Entry
from progress.runtime import compose_serve
from progress.runtime.composition import entries_to_rows

_ROW_READS = re.compile(r"\bctx\.config\.([a-z_]+)|(?<![\w.])cfg\.([a-z_]+)")
_INTEGRATION_READS = re.compile(r"\bself\._cfg\.([a-z_]+)|\bctx\.cfg\.([a-z_]+)")
_CFG_BOUND_TO_CONFIG = ("cfg = ctx.config", "cfg: CoreConfig = ctx.config")
# Ansible-owned and fixed for the life of the process: a stale read of it is harmless.
_CONSTANT_FIELDS = frozenset({"state_home"})
# Publishes the whole CoreConfig to app.state.cfg, so it restarts on every core change by design.
_PUBLISHES_EVERYTHING = frozenset({"webserver"})


def _fields(pattern: re.Pattern[str], source: str) -> set[str]:
    return {match.group(1) or match.group(2) for match in pattern.finditer(source)}


def _row_reads(entry: Entry) -> set[str]:
    plugin: Any = entry.plugin
    apply = plugin.get("apply") if isinstance(plugin, dict) else getattr(plugin, "apply", plugin)
    source = inspect.getsource(apply)
    reads = {match.group(1) for match in _ROW_READS.finditer(source) if match.group(1)}
    if any(binding in source for binding in _CFG_BOUND_TO_CONFIG):
        reads |= {match.group(2) for match in _ROW_READS.finditer(source) if match.group(2)}
    return reads


def _serve_entries() -> list[Entry]:
    return compose_serve(CoreConfig(state_home="/tmp/config-keys"), config_path=None, app=SimpleNamespace())


def test_a_declared_key_must_be_a_core_config_field():
    """A typo would never match a field, so the row would silently stop seeing its own change."""
    with pytest.raises(ValueError, match="'langauge'"):
        entries_to_rows([Entry(id="i18n", plugin=None, config_keys=("langauge",))])

    rows = entries_to_rows([Entry(id="i18n", plugin=None, config_keys=("language",))])

    assert rows[0].config_keys == ("language",)


def test_shipped_config_rows_declare_the_fields_their_apply_reads():
    undeclared_rows: list[str] = []
    undeclared_reads: list[str] = []
    for entry in _serve_entries():
        if "config" not in entry.inject:
            continue
        reads = _row_reads(entry)
        if entry.config_keys is None:
            if entry.id not in _PUBLISHES_EVERYTHING:
                undeclared_rows.append(entry.id)
            continue
        missing = sorted(reads - set(entry.config_keys))
        if missing:
            undeclared_reads.append(f"{entry.id} reads {missing} but declares {list(entry.config_keys)}")

    assert not undeclared_rows, f"config-injecting rows without a config_keys declaration: {undeclared_rows}"
    assert not undeclared_reads, "; ".join(undeclared_reads)


def test_built_in_integrations_read_only_fields_the_integrations_row_declares():
    """Instances keep ``ctx.config`` from ``setup`` and read it at run time; the row's declaration stands for them."""
    integrations_entry = next(entry for entry in _serve_entries() if entry.id == "integrations")
    declared = set(integrations_entry.config_keys or ()) | _CONSTANT_FIELDS

    undeclared = {
        name: sorted(
            _fields(_INTEGRATION_READS, Path(inspect.getsourcefile(cls)).read_text(encoding="utf-8")) - declared
        )
        for name, cls in discover_integrations().items()
        if inspect.getsourcefile(cls)
    }
    offending = {name: sorted(fields) for name, fields in undeclared.items() if fields}

    assert not offending, f"integrations reading undeclared CoreConfig fields: {offending}"
