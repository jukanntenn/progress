"""Unit-test-scoped fixtures: fresh in-memory Tortoise DB per test (spec 15).

Scoped to ``tests/unit/`` only so component/api/e2e layers keep their own
DB setup (component tests shadow ``db`` with a file-based fixture; api tests
initialise Tortoise via the FastAPI lifespan and must not be double-init'd by
an autouse fixture).
"""

from __future__ import annotations

from collections.abc import Iterator
import logging
import os

import pytest
from tortoise import Tortoise

from progress.db.tortoise_config import build_tortoise_config


@pytest.fixture
def clean_root_logger() -> Iterator[None]:
    """Restore the root logger's handlers and level after a test reconfigures logging.

    ``configure_structlog`` installs its sinks on the root logger for the
    rest of the process; without this fixture one such test would redirect
    every later test's log output into its temporary directory.
    """
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    for handler in handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(level)


@pytest.fixture
def db_url() -> str:
    return "sqlite://:memory:?journal_mode=WAL&synchronous=NORMAL&busy_timeout=5000&foreign_keys=ON&cache_size=-64000"


@pytest.fixture(autouse=True)
def no_ambient_progress_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop ``PROGRESS_*`` from the ambient environment before each test.

    Env sits above file and DB config, so a shell exporting ``PROGRESS_STATE_HOME``
    would otherwise pull tests away from their temporary directories.
    """
    for name in list(os.environ):
        if name.startswith("PROGRESS_"):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
async def db(db_url: str):
    await Tortoise.init(
        config=build_tortoise_config(db_url),
        _enable_global_fallback=True,
    )
    await Tortoise.generate_schemas()
    try:
        yield
    finally:
        await Tortoise.close_connections()
