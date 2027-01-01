"""API tests for the OpenID Connect single sign-in routes.

A real local provider (``_oidc_provider``) answers discovery, token and
userinfo requests with genuinely signed ID tokens; every test drives the
Progress app in-process through httpx, cookies included.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
import pytest
from pytest_httpserver import HTTPServer
import time_machine

from progress.db.models import AuthHandoff, User
from progress.utils.security import hash_password
from tests.component._oidc_provider import MiniOidcProvider

ALICE = {
    "email": "alice@example.com",
    "email_verified": True,
    "name": "Alice Example",
    "preferred_username": "alice",
    "picture": "https://id.example.com/api/users/user-alice/profile-picture.png",
}


def _app_path(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.path}?{parsed.query}"


def _handoff_code(location: str) -> str:
    assert location.startswith("http://test/login/callback#code="), location
    return location.split("#code=", 1)[1]


async def _begin(client: AsyncClient, provider: MiniOidcProvider, *, return_to: str | None = None) -> str:
    """Start a sign-in and play the end user at the provider; return the callback URL."""
    response = await client.get("/api/v1/auth/oidc/start", params={"return_to": return_to} if return_to else None)
    assert response.status_code == 303, response.text
    return provider.authorize(response.headers["location"], "user-alice")


async def _sign_in(client: AsyncClient, provider: MiniOidcProvider, **overrides) -> dict[str, Any]:
    """Complete the whole round trip; return the token endpoint's response body."""
    callback = await _begin(client, provider)
    response = await client.get(callback)
    assert response.status_code == 303, response.text
    code = _handoff_code(response.headers["location"])
    tokens = await client.post("/api/v1/auth/oidc/token", json={"code": code})
    assert tokens.status_code == 200, tokens.text
    return tokens.json()


async def _password_login(client: AsyncClient, username: str = "admin", password: str = "test-password-123") -> None:
    response = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"


@pytest.fixture
async def signed_in(oidc_client, httpserver: HTTPServer, configure_oidc):
    """``(app, client, provider)`` with single sign-on configured and alice known to the provider."""
    app, client = oidc_client
    provider = MiniOidcProvider(httpserver)
    provider.add_user("user-alice", **ALICE)
    await configure_oidc(app, provider.issuer, client_secret=provider.client_secret)
    return app, client, provider


@pytest.fixture
def other_browser():
    """A second browser sharing nothing with the first — no cookies, no tokens."""

    async def _open(app) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    return _open


class TestProvidersEndpoint:
    async def test_without_configuration_only_the_password_form_is_offered(self, oidc_client) -> None:
        _, client = oidc_client
        response = await client.get("/api/v1/auth/providers")
        assert response.status_code == 200
        assert response.json() == {"password": {"enabled": True}, "oidc": None}

    async def test_the_configured_provider_is_offered_with_its_start_url(self, signed_in) -> None:
        _, client, _ = signed_in
        body = (await client.get("/api/v1/auth/providers")).json()
        assert body == {
            "password": {"enabled": True},
            "oidc": {"name": "Single sign-on", "kind": "oidc", "start_url": "http://test/api/v1/auth/oidc/start"},
        }

    async def test_pocket_id_is_recognised_once_its_document_is_cached(
        self, signed_in, configure_oidc, httpserver
    ) -> None:
        app, client, provider = signed_in
        httpserver.clear()
        httpserver.expect_request("/.well-known/openid-configuration").respond_with_json(
            {
                "issuer": provider.issuer,
                "authorization_endpoint": f"{provider.issuer}/authorize",
                "token_endpoint": f"{provider.issuer}/token",
                "jwks_uri": f"{provider.issuer}/.well-known/jwks.json",
                "service_documentation": "https://pocket-id.org/docs",
            }
        )
        await configure_oidc(app, provider.issuer, client_secret="mini-secret")
        assert (await client.get("/api/v1/auth/providers")).json()["oidc"]["kind"] == "oidc"
        await client.get("/api/v1/auth/oidc/start")
        body = (await client.get("/api/v1/auth/providers")).json()["oidc"]
        assert body == {"name": "Pocket ID", "kind": "pocket-id", "start_url": "http://test/api/v1/auth/oidc/start"}

    async def test_withdrawing_the_password_form_is_reported(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", allow_password_login=False)
        assert (await client.get("/api/v1/auth/providers")).json()["password"] == {"enabled": False}


class TestSignInRoundTrip:
    async def test_first_sign_in_provisions_an_account_and_hands_tokens_to_the_same_browser(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider)
        cookie = client.cookies.get("progress_oidc")
        assert cookie
        response = await client.get(callback)
        assert response.status_code == 303
        code = _handoff_code(response.headers["location"])
        tokens = await client.post("/api/v1/auth/oidc/token", json={"code": code})
        assert tokens.status_code == 200, tokens.text
        body = tokens.json()
        assert body["token_type"] == "bearer"
        assert body["return_to"] == "/reports"
        assert client.cookies.get("progress_oidc") is None

        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        profile = me.json()
        assert profile["username"] == "alice"
        assert profile["display_name"] == "Alice Example"
        assert profile["email"] == "alice@example.com"
        assert profile["avatar_url"] == ALICE["picture"]
        assert profile["has_password"] is False
        assert profile["oidc_issuer"] == provider.issuer
        assert profile["is_superuser"] is False

        user = await User.filter(username="alice").first()
        assert user is not None
        assert user.oidc_sub == "user-alice"
        assert user.hashed_password == ""
        request = provider.token_requests[0]
        assert request["authorization"] is not None and request["authorization"].startswith("Basic ")
        assert len(request["form"]["code_verifier"]) >= 43

    async def test_the_start_cookie_is_http_only_and_lax(self, signed_in) -> None:
        _, client, _ = signed_in
        response = await client.get("/api/v1/auth/oidc/start")
        set_cookie = response.headers["set-cookie"]
        assert "progress_oidc=" in set_cookie
        assert "HttpOnly" in set_cookie and "SameSite=lax" in set_cookie and "Path=/api/v1/auth" in set_cookie
        assert "Secure" not in set_cookie

    async def test_the_intended_page_survives_the_round_trip(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider, return_to="/reports/12?tab=full")
        response = await client.get(callback)
        tokens = await client.post(
            "/api/v1/auth/oidc/token", json={"code": _handoff_code(response.headers["location"])}
        )
        assert tokens.json()["return_to"] == "/reports/12?tab=full"

    @pytest.mark.parametrize("unsafe", ["//evil.example/", "https://evil.example/", "/\\evil.example", ""])
    async def test_an_unsafe_intended_page_falls_back_to_the_reports_page(self, signed_in, unsafe: str) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider, return_to=unsafe)
        response = await client.get(callback)
        tokens = await client.post(
            "/api/v1/auth/oidc/token", json={"code": _handoff_code(response.headers["location"])}
        )
        assert tokens.json()["return_to"] == "/reports"

    async def test_a_public_client_authenticates_with_pkce_alone(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        provider.client_secret = ""
        await configure_oidc(app, provider.issuer, client_secret="")
        await _sign_in(client, provider)
        request = provider.token_requests[0]
        assert request["authorization"] is None
        assert request["form"]["client_id"] == "progress-client"

    async def test_state_is_single_use(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider)
        assert (await client.get(callback)).status_code == 303
        replay = await client.get(callback)
        assert replay.status_code == 303
        assert replay.headers["location"] == "http://test/login?error=state_invalid"

    async def test_the_callback_requires_the_browser_that_started_the_sign_in(self, signed_in, other_browser) -> None:
        app, client, provider = signed_in
        callback = await _begin(client, provider)
        async with await other_browser(app) as stranger:
            replay = await stranger.get(callback)
        assert replay.headers["location"] == "http://test/login?error=state_invalid"

    async def test_an_expired_state_is_refused(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider)
        with time_machine.travel(datetime.now(UTC) + timedelta(minutes=11), tick=False):
            response = await client.get(callback)
        assert response.headers["location"] == "http://test/login?error=state_invalid"

    async def test_the_handoff_code_is_single_use_and_bound_to_the_browser(self, signed_in, other_browser) -> None:
        app, client, provider = signed_in
        callback = await _begin(client, provider)
        code = _handoff_code((await client.get(callback)).headers["location"])
        async with await other_browser(app) as stranger:
            refused = await stranger.post("/api/v1/auth/oidc/token", json={"code": code})
        assert refused.status_code == 401
        assert (await client.post("/api/v1/auth/oidc/token", json={"code": code})).status_code == 401

    async def test_an_expired_handoff_code_is_refused(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider)
        code = _handoff_code((await client.get(callback)).headers["location"])
        with time_machine.travel(datetime.now(UTC) + timedelta(minutes=2), tick=False):
            response = await client.post("/api/v1/auth/oidc/token", json={"code": code})
        assert response.status_code == 401

    async def test_the_redirect_uri_follows_the_public_base_url(self, signed_in) -> None:
        app, client, provider = signed_in
        app.state.cfg.web.base_url = "https://progress.example.com"
        response = await client.get("/api/v1/auth/oidc/start")
        query = parse_qs(urlparse(response.headers["location"]).query)
        assert query["redirect_uri"] == ["https://progress.example.com/api/v1/auth/oidc/callback"]
        cookie = response.headers["set-cookie"]
        assert "Secure" in cookie and "HttpOnly" in cookie
        callback = provider.authorize(response.headers["location"], "user-alice")
        landed = await client.get(_app_path(callback), headers={"Cookie": cookie.split(";", 1)[0]})
        assert landed.headers["location"].startswith("https://progress.example.com/login/callback#code=")

    async def test_handoff_rows_do_not_accumulate(self, signed_in) -> None:
        _, client, provider = signed_in
        await _sign_in(client, provider)
        assert await AuthHandoff.all().count() == 0


class TestProviderFailures:
    async def test_a_declined_consent_returns_to_a_quiet_sign_in_page(self, signed_in) -> None:
        _, client, _ = signed_in
        response = await client.get("/api/v1/auth/oidc/start", params={"return_to": "/reports/3"})
        state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        landed = await client.get(f"/api/v1/auth/oidc/callback?error=access_denied&state={state}")
        assert landed.headers["location"] == "http://test/login?return_to=%2Freports%2F3"

    async def test_other_provider_errors_name_the_reason(self, signed_in) -> None:
        _, client, _ = signed_in
        response = await client.get("/api/v1/auth/oidc/start")
        state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        landed = await client.get(f"/api/v1/auth/oidc/callback?error=server_error&state={state}")
        assert landed.headers["location"].startswith("http://test/login?")
        assert "error=provider_error" in landed.headers["location"]

    async def test_an_id_token_minted_for_another_nonce_is_refused(self, signed_in) -> None:
        _, client, provider = signed_in
        response = await client.get("/api/v1/auth/oidc/start")
        callback = provider.authorize(response.headers["location"], "user-alice", nonce="nonce-of-someone-else")
        landed = await client.get(callback)
        assert "error=id_token_invalid" in landed.headers["location"]
        assert await User.filter(username="alice").exists() is False

    async def test_a_token_signed_by_another_key_is_refused(self, signed_in) -> None:
        _, client, provider = signed_in
        provider.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        callback = await _begin(client, provider)
        landed = await client.get(callback)
        assert "error=id_token_invalid" in landed.headers["location"]

    async def test_a_callback_naming_another_issuer_is_refused(self, signed_in) -> None:
        _, client, provider = signed_in
        callback = await _begin(client, provider)
        landed = await client.get(callback.replace(f"iss={provider.issuer}", "iss=https://other.example.com"))
        assert "error=id_token_invalid" in landed.headers["location"]

    async def test_a_provider_that_is_down_fails_the_sign_in_not_the_page(self, oidc_client, configure_oidc) -> None:
        app, client = oidc_client
        await configure_oidc(app, "http://127.0.0.1:9")
        response = await client.get("/api/v1/auth/oidc/start", params={"return_to": "/reports/1"})
        assert response.headers["location"] == "http://test/login?error=provider_unreachable&return_to=%2Freports%2F1"
        assert (await client.get("/api/v1/auth/providers")).status_code == 200

    async def test_an_unconfigured_instance_answers_409(self, oidc_client) -> None:
        _, client = oidc_client
        assert (await client.get("/api/v1/auth/oidc/start")).status_code == 409
        assert (await client.post("/api/v1/auth/oidc/link")).status_code == 401
        await _password_login(client)
        assert (await client.post("/api/v1/auth/oidc/link")).status_code == 409


class TestAccountMapping:
    async def test_automatic_account_creation_can_be_switched_off(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", auto_provision=False)
        callback = await _begin(client, provider)
        landed = await client.get(callback)
        assert "error=sign_in_refused" in landed.headers["location"]
        assert await User.all().count() == 1

    async def test_a_verified_email_adopts_the_local_account(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        admin = await User.filter(username="admin").first()
        assert admin is not None
        admin.email = "alice@example.com"
        await admin.save(update_fields=["email"])
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", link_by_email=True)
        body = await _sign_in(client, provider)
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        assert me.json()["username"] == "admin"
        assert me.json()["is_superuser"] is True
        assert me.json()["has_password"] is True
        assert await User.all().count() == 1

    async def test_an_unverified_email_never_adopts(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        provider.add_user("user-alice", **{**ALICE, "email_verified": False})
        admin = await User.filter(username="admin").first()
        assert admin is not None
        admin.email = "alice@example.com"
        await admin.save(update_fields=["email"])
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", link_by_email=True)
        body = await _sign_in(client, provider)
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        assert me.json()["username"] == "alice"
        assert await User.all().count() == 2

    async def test_an_email_held_by_two_accounts_adopts_neither(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        await User.create(username="bob", email="alice@example.com", hashed_password=hash_password("bob-password-123"))
        admin = await User.filter(username="admin").first()
        assert admin is not None
        admin.email = "alice@example.com"
        await admin.save(update_fields=["email"])
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", link_by_email=True)
        callback = await _begin(client, provider)
        landed = await client.get(callback)
        assert "error=sign_in_refused" in landed.headers["location"]

    async def test_superuser_groups_drive_the_role_in_both_directions(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        provider.add_user("user-alice", **{**ALICE, "groups": ["admins"]})
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", superuser_groups=["admins", "owners"])
        body = await _sign_in(client, provider)
        alice = await User.filter(username="alice").first()
        assert alice is not None
        assert alice.is_superuser is True
        provider.add_user("user-alice", **{**ALICE, "groups": ["devs"]})
        await _sign_in(client, provider)
        alice = await User.filter(username="alice").first()
        assert alice is not None
        assert alice.is_superuser is False
        assert body["return_to"] == "/reports"

    async def test_without_superuser_groups_roles_are_left_alone(self, signed_in) -> None:
        _, client, provider = signed_in
        provider.add_user("user-alice", **{**ALICE, "groups": ["admins"]})
        await _sign_in(client, provider)
        alice = await User.filter(username="alice").first()
        assert alice is not None
        assert alice.is_superuser is False

    async def test_a_deactivated_account_cannot_sign_in(self, signed_in) -> None:
        _, client, provider = signed_in
        await _sign_in(client, provider)
        alice = await User.filter(username="alice").first()
        assert alice is not None
        alice.is_active = False
        await alice.save(update_fields=["is_active"])
        callback = await _begin(client, provider)
        landed = await client.get(callback)
        assert "error=account_disabled" in landed.headers["location"]

    async def test_a_taken_username_gets_a_suffix(self, signed_in) -> None:
        _, client, provider = signed_in
        await User.create(username="alice", hashed_password=hash_password("some-password-123"))
        body = await _sign_in(client, provider)
        me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        assert me.json()["username"] == "alice-2"

    async def test_profile_changes_follow_the_provider(self, signed_in) -> None:
        _, client, provider = signed_in
        await _sign_in(client, provider)
        provider.add_user("user-alice", **{**ALICE, "name": "Alice Renamed", "picture": ""})
        await _sign_in(client, provider)
        alice = await User.filter(username="alice").first()
        assert alice is not None
        assert alice.display_name == "Alice Renamed"
        assert alice.avatar_url == ALICE["picture"]


class TestPasswordCoexistence:
    async def test_password_sign_in_can_be_withdrawn(self, signed_in, configure_oidc) -> None:
        app, client, provider = signed_in
        await configure_oidc(app, provider.issuer, client_secret="mini-secret", allow_password_login=False)
        response = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password-123"})
        assert response.status_code == 403
        assert (await _sign_in(client, provider))["token_type"] == "bearer"

    async def test_a_single_sign_on_account_cannot_use_the_password_form(self, signed_in) -> None:
        _, client, provider = signed_in
        await _sign_in(client, provider)
        response = await client.post("/api/v1/auth/login", json={"username": "alice", "password": ""})
        assert response.status_code == 422
        response = await client.post("/api/v1/auth/login", json={"username": "alice", "password": "anything"})
        assert response.status_code == 401

    async def test_a_single_sign_on_account_can_set_its_first_password(self, signed_in) -> None:
        _, client, provider = signed_in
        body = await _sign_in(client, provider)
        headers = {"Authorization": f"Bearer {body['access_token']}"}
        refused = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "wrong", "new_password": "alice-password-123"},
            headers=headers,
        )
        assert refused.status_code == 400
        changed = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "", "new_password": "alice-password-123"},
            headers=headers,
        )
        assert changed.status_code == 200
        assert changed.json()["has_password"] is True
        response = await client.post("/api/v1/auth/login", json={"username": "alice", "password": "alice-password-123"})
        assert response.status_code == 200


class TestAccountLinking:
    async def test_linking_binds_the_signed_in_account(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        started = await client.post("/api/v1/auth/oidc/link")
        assert started.status_code == 200, started.text
        response = await client.get(started.json()["url"])
        assert response.status_code == 303
        callback = provider.authorize(response.headers["location"], "user-alice")
        landed = await client.get(callback)
        assert landed.headers["location"] == "http://test/settings/account?link=ok"
        me = (await client.get("/api/v1/auth/me")).json()
        assert me["oidc_issuer"] == provider.issuer
        assert me["has_password"] is True
        admin = await User.filter(username="admin").first()
        assert admin is not None
        assert admin.oidc_sub == "user-alice"
        assert admin.display_name == "Alice Example"

    async def test_an_already_linked_account_cannot_link_again(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        started = await client.post("/api/v1/auth/oidc/link")
        response = await client.get(started.json()["url"])
        await client.get(provider.authorize(response.headers["location"], "user-alice"))
        assert (await client.post("/api/v1/auth/oidc/link")).status_code == 409

    async def test_an_identity_held_by_another_account_cannot_be_linked(self, signed_in, other_browser) -> None:
        app, client, provider = signed_in
        await _password_login(client)
        started = await client.post("/api/v1/auth/oidc/link")
        response = await client.get(started.json()["url"])
        await client.get(provider.authorize(response.headers["location"], "user-alice"))

        await User.create(username="bob", email="bob@example.com", hashed_password=hash_password("bob-password-123"))
        async with await other_browser(app) as bob:
            await _password_login(bob, "bob", "bob-password-123")
            started = await bob.post("/api/v1/auth/oidc/link")
            response = await bob.get(started.json()["url"])
            landed = await bob.get(provider.authorize(response.headers["location"], "user-alice"))
        assert landed.headers["location"] == "http://test/settings/account?link_error=identity_in_use"
        bob = await User.filter(username="bob").first()
        assert bob is not None
        assert bob.oidc_sub is None

    async def test_unlinking_requires_a_password_to_fall_back_on(self, signed_in) -> None:
        _, client, provider = signed_in
        body = await _sign_in(client, provider)
        headers = {"Authorization": f"Bearer {body['access_token']}"}
        refused = await client.delete("/api/v1/auth/oidc/identity", headers=headers)
        assert refused.status_code == 400
        await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "", "new_password": "alice-password-123"},
            headers=headers,
        )
        unlinked = await client.delete("/api/v1/auth/oidc/identity", headers=headers)
        assert unlinked.status_code == 200
        assert unlinked.json()["oidc_issuer"] is None

    async def test_an_expired_link_ticket_is_refused(self, signed_in) -> None:
        _, client, _ = signed_in
        await _password_login(client)
        url = (await client.post("/api/v1/auth/oidc/link")).json()["url"]
        with time_machine.travel(datetime.now(UTC) + timedelta(minutes=6), tick=False):
            response = await client.get(url)
        assert response.headers["location"] == "http://test/settings/account?link_error=link_expired"


class TestSetupHelpers:
    async def test_discovery_requires_a_superuser(self, signed_in, other_browser) -> None:
        app, client, provider = signed_in
        body = {"issuer_url": provider.issuer}
        assert (await client.post("/api/v1/auth/oidc/discover", json=body)).status_code == 401
        await User.create(username="bob", hashed_password=hash_password("bob-password-123"))
        async with await other_browser(app) as bob:
            await _password_login(bob, "bob", "bob-password-123")
            assert (await bob.post("/api/v1/auth/oidc/discover", json=body)).status_code == 403
        await _password_login(client)
        assert (await client.post("/api/v1/auth/oidc/discover", json=body)).status_code == 200

    async def test_discovery_recognises_pocket_id(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        body = (await client.post("/api/v1/auth/oidc/discover", json={"issuer_url": provider.issuer + "/"})).json()
        assert body["error"] is None
        assert body["redirect_uri"] == "http://test/api/v1/auth/oidc/callback"
        assert body["provider"]["kind"] == "oidc"
        assert body["provider"]["token_endpoint"] == f"{provider.issuer}/token"
        assert body["provider"]["client_setup_url"] == provider.issuer

    async def test_discovery_reports_failures(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        malformed = (await client.post("/api/v1/auth/oidc/discover", json={"issuer_url": "id.example.com"})).json()
        assert malformed["error_code"] == "discovery_invalid" and malformed["provider"] is None
        unreachable = (
            await client.post("/api/v1/auth/oidc/discover", json={"issuer_url": "http://127.0.0.1:9"})
        ).json()
        assert unreachable["error_code"] == "provider_unreachable"
        other = (
            await client.post("/api/v1/auth/oidc/discover", json={"issuer_url": provider.issuer + "/prefix"})
        ).json()
        assert other["error_code"] in {"issuer_mismatch", "provider_unreachable"}

    async def test_an_empty_issuer_only_returns_the_redirect_uri(self, signed_in) -> None:
        _, client, _provider = signed_in
        await _password_login(client)
        body = (await client.post("/api/v1/auth/oidc/discover", json={"issuer_url": "  "})).json()
        assert body == {
            "redirect_uri": "http://test/api/v1/auth/oidc/callback",
            "provider": None,
            "error_code": None,
            "error": None,
        }


class TestLockoutGuard:
    async def _put_core(self, client: AsyncClient, **oidc) -> None:
        core = (await client.get("/api/v1/config")).json()["core"]
        core.setdefault("auth", {}).setdefault("oidc", {}).update(oidc)
        response = await client.put("/api/v1/config/core", json={"data": core})
        assert response.status_code == 200, response.text

    async def test_password_sign_in_cannot_be_disabled_before_a_superuser_is_linked(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        core = (await client.get("/api/v1/config")).json()["core"]
        core["auth"]["oidc"] = {
            "enabled": True,
            "issuer_url": provider.issuer,
            "client_id": "progress-client",
            "allow_password_login": False,
        }
        response = await client.put("/api/v1/config/core", json={"data": core})
        assert response.status_code == 422
        assert "allow_password_login" in response.json()["error"]["message"]
        assert (await client.get("/api/v1/auth/providers")).json()["password"] == {"enabled": True}

    async def test_password_sign_in_cannot_be_disabled_without_single_sign_on(self, oidc_client) -> None:
        _, client = oidc_client
        await _password_login(client)
        core = (await client.get("/api/v1/config")).json()["core"]
        core.setdefault("auth", {}).setdefault("oidc", {})["allow_password_login"] = False
        response = await client.put("/api/v1/config/core", json={"data": core})
        assert response.status_code == 422
        assert "until single sign-on is configured" in response.json()["error"]["message"]

    async def test_password_sign_in_can_be_disabled_once_a_superuser_is_linked(self, signed_in) -> None:
        _, client, provider = signed_in
        await _password_login(client)
        started = await client.post("/api/v1/auth/oidc/link")
        response = await client.get(started.json()["url"])
        await client.get(provider.authorize(response.headers["location"], "user-alice"))
        await self._put_core(client, allow_password_login=False)
        refused = await client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password-123"})
        assert refused.status_code == 403
        assert (await client.get("/api/v1/auth/providers")).json()["password"] == {"enabled": False}
