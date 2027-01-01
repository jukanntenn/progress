"""Component-test-scoped fixtures.

Lives in ``tests/component/conftest.py`` so it is visible to every file under
``tests/component/`` (including the former ``tests/api/`` suite, now merged
here per the unit/component/e2e three-layer model) but not to other layers.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
import pytest

from progress.api import create_app
from progress.cli.notifications.base import ChannelPayload, SendResult
from progress.db.models import User
from progress.db.models.report import Report
from progress.utils.security import hash_password

if TYPE_CHECKING:
    from pathlib import Path


class RecordingChannel:
    """Test double that records every payload it receives."""

    def __init__(self, name: str = "recording") -> None:
        self.name = name
        self.received: list[tuple[str, int]] = []

    async def send(self, payload: ChannelPayload) -> SendResult:
        self.received.append((getattr(payload, "title", "?"), len(self.received)))
        return SendResult(channel=self.name, ok=True)


@pytest.fixture
def recording_channel() -> RecordingChannel:
    return RecordingChannel()


@pytest.fixture
async def app_client(tmp_state_home: str, tmp_path: Path):
    """Yield ``(app, client)`` with lifespan wired up + DB initialized.

    The telemetry backends are stubbed by the autouse
    ``_stub_observability`` fixture (no disk IO in tests, no
    global state pollution across tests).

    Auth is **disabled** for this fixture so the existing report/config/integration
    tests (which test non-auth concerns) don't each need to log in. Auth-specific
    tests use the ``auth_client`` fixture instead. The DB row is updated too so
    that a ``POST /config/reload`` (which re-merges the DB core section) does
    not flip ``auth.enabled`` back on.
    """
    config_path = tmp_path / "config.toml"
    config_path.write_text(f'state_home = "{tmp_state_home}"\n', encoding="utf-8")

    app = create_app(str(config_path))
    async with LifespanManager(app):
        # Disable auth post-startup so existing tests don't need login.
        app.state.cfg.auth.enabled = False
        from progress.db import get_config, set_config  # noqa: PLC0415

        core = await get_config("core")
        if core:
            core.setdefault("auth", {})["enabled"] = False
            await set_config("core", core)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


@pytest.fixture
async def auth_client(tmp_state_home: str, tmp_path: Path):
    """Yield ``(app, client)`` with auth **enabled** + a seeded admin user.

    Use for tests that verify authentication/authorization behaviour. The
    returned client has ``PROGRESS_TEST_TOKEN`` in env; tests can call
    ``_login(client)`` to get a token, or use the ``authed_client`` fixture
    which is already logged in.
    """
    config_path = tmp_path / "config.toml"
    config_path.write_text(f'state_home = "{tmp_state_home}"\n', encoding="utf-8")

    app = create_app(str(config_path))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


@pytest.fixture
async def authed_client(auth_client):
    """``auth_client`` but already logged in as the seeded admin.

    The bootstrap creates an admin with a *random* password (logged at WARNING).
    To get a known credential, we reset the admin password via the management
    helper before logging in.
    """

    _app, client = auth_client
    admin = await User.filter(username="admin").first()
    assert admin is not None, "bootstrap should have created an admin"
    admin.hashed_password = hash_password("test-password-123")
    await admin.save(update_fields=["hashed_password", "updated_at"])

    r = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password-123"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture
async def client(app_client):
    """Convenience: just the httpx client."""
    _app, client = app_client
    return client


@pytest.fixture
async def db_with_reports(app_client):
    """Seed the DB with a couple of reports for list/detail tests."""

    await Report.create(
        report_type="aggregated",
        title="First report",
        content="# Hello\n\nworld",
        commit_hash="abc123",
        commit_count=3,
    )
    await Report.create(
        report_type="changelog_update",
        title="Second report",
        content="## v2\n\n- thing",
        commit_hash="def456",
        commit_count=1,
    )
    return app_client


@pytest.fixture
async def oidc_client(auth_client):
    """``(app, client)`` for single sign-on tests: the admin has a known password and stays signed out."""
    app, client = auth_client
    admin = await User.filter(username="admin").first()
    assert admin is not None
    admin.hashed_password = hash_password("test-password-123")
    await admin.save(update_fields=["hashed_password", "updated_at"])
    return app, client


@pytest.fixture
def configure_oidc():
    """Point the running app's single sign-on at a provider and mirror it into the DB section."""
    from progress.config.root import OidcConfig  # noqa: PLC0415
    from progress.db import get_config, set_config  # noqa: PLC0415
    from progress.utils.oidc import invalidate_discovery  # noqa: PLC0415

    async def _configure(app, issuer_url: str, **overrides) -> None:
        settings = {"enabled": True, "issuer_url": issuer_url, "client_id": "progress-client", **overrides}
        app.state.cfg.auth.oidc = OidcConfig.model_validate(settings)
        invalidate_discovery(issuer_url)
        core = await get_config("core")
        core.setdefault("auth", {})["oidc"] = settings
        await set_config("core", core)

    return _configure


@pytest.fixture(autouse=True)
def _fresh_rate_limiter():
    """The limiter's in-memory storage outlives a test; start each one with an empty window."""
    from progress.api.routes._limiter import limiter  # noqa: PLC0415

    limiter.reset()
    yield
    limiter.reset()


@pytest.fixture(autouse=True)
def no_ambient_progress_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop ``PROGRESS_*`` from the ambient environment before each test.

    Env sits above file and DB config, so a shell exporting ``PROGRESS_STATE_HOME``
    would otherwise pull the app fixtures away from their temporary state homes.
    """
    for name in list(os.environ):
        if name.startswith("PROGRESS_"):
            monkeypatch.delenv(name)
