"""Unit tests for ``scripts/export_config_examples.py``.

The generator is the single writer of the committed example files; these tests
pin the render contract (sections, validation, determinism) and the ``--check``
drift exit codes without invoking the CLI twice per case.
"""

from __future__ import annotations

from pathlib import Path

from pydantic.fields import FieldInfo
import pytest
from scripts.export_config_examples import (
    ANSIBLE_FILE,
    REPO_ROOT,
    SEED_FILE,
    _default,
    main,
    render_ansible_example,
    render_seed_example,
)
import tomlkit

from progress.config.root import CoreConfig
from progress.integrations.registry import discover_integrations


def test_ansible_example_has_only_state_home() -> None:
    text = render_ansible_example()
    data = dict(tomlkit.parse(text))
    assert set(data) == {"state_home"}
    assert data["state_home"] == "data"
    assert CoreConfig.model_validate(data).state_home == "data"


def test_seed_example_covers_core_and_every_integration() -> None:
    text = render_seed_example()
    seed = tomlkit.parse(text)
    expected = {"core"} | {name for name, cls in discover_integrations().items() if getattr(cls, "config_schema", None)}
    assert set(seed) == expected
    CoreConfig.model_validate(dict(seed["core"]))
    for name, cls in discover_integrations().items():
        schema = getattr(cls, "config_schema", None)
        if schema is None:
            continue
        schema.model_validate(dict(seed[name]))


def test_seed_example_omits_ansible_class_keys() -> None:
    seed = tomlkit.parse(render_seed_example())
    assert "state_home" not in seed["core"]


def test_render_is_deterministic() -> None:
    assert render_ansible_example() == render_ansible_example()
    assert render_seed_example() == render_seed_example()


def test_default_requires_default_or_examples() -> None:
    with pytest.raises(ValueError, match="required"):
        _default(FieldInfo.from_annotation(str))


def test_check_mode_exits_clean_on_matching_files(tmp_path: Path) -> None:
    assert main(["--output-dir", str(tmp_path)]) == 0
    assert (tmp_path / ANSIBLE_FILE).read_text(encoding="utf-8") == render_ansible_example()
    assert (tmp_path / SEED_FILE).read_text(encoding="utf-8") == render_seed_example()
    assert main(["--check", "--output-dir", str(tmp_path)]) == 0


def test_check_mode_exits_one_on_drift(tmp_path: Path) -> None:
    assert main(["--check", "--output-dir", str(tmp_path)]) == 1
    main(["--output-dir", str(tmp_path)])
    with (tmp_path / ANSIBLE_FILE).open("a", encoding="utf-8") as f:
        f.write("\n# stray hand edit\n")
    assert main(["--check", "--output-dir", str(tmp_path)]) == 1


def test_committed_examples_match_schema() -> None:
    assert main(["--check", "--output-dir", str(REPO_ROOT)]) == 0
