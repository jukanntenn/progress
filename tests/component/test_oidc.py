"""Component tests for the OpenID Connect protocol client against a real local provider.

``_oidc_provider.MiniOidcProvider`` serves discovery, JWKS, token and userinfo
endpoints over real HTTP and signs ID tokens with a real RSA key; these tests
pin the relying-party side of the code flow (``progress.utils.oidc``).
"""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric import rsa
import pytest
from pytest_httpserver import HTTPServer
import time_machine

from progress.utils.http import session_factory
from progress.utils.oidc import OidcError, discover, exchange_code, fetch_userinfo, verify_id_token
from tests.component._oidc_provider import MiniOidcProvider, pkce_challenge

CLIENT_ID = "progress-client"
CLIENT_SECRET = "mini-secret"
REDIRECT_URI = "http://test/api/v1/auth/oidc/callback"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"


def _authorization_url(provider: MiniOidcProvider) -> str:
    return (
        f"{provider.issuer}/authorize?response_type=code&client_id={CLIENT_ID}&redirect_uri={REDIRECT_URI}"
        f"&state=state-1&nonce=nonce-1&code_challenge={pkce_challenge(VERIFIER)}&code_challenge_method=S256"
    )


async def _redeem(
    provider: MiniOidcProvider, *, client_secret: str = CLIENT_SECRET, code_verifier: str = VERIFIER
) -> dict[str, Any]:
    """Sign ``user-alice`` in at the provider and redeem the code exactly as Progress does."""
    code = provider.authorize(_authorization_url(provider), "user-alice").split("code=")[1].split("&")[0]
    async with session_factory() as session:
        metadata = await discover(session, provider.issuer)
        return await exchange_code(
            session,
            metadata,
            code=code,
            redirect_uri=REDIRECT_URI,
            client_id=CLIENT_ID,
            client_secret=client_secret,
            code_verifier=code_verifier,
        )


class TestDiscover:
    async def test_the_document_is_cached_per_issuer(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver, pocket_id=True)
        async with session_factory() as session:
            first = await discover(session, provider.issuer)
            httpserver.clear()
            assert await discover(session, provider.issuer) == first
        assert first.is_pocket_id is True

    async def test_a_fresh_fetch_goes_back_to_the_provider(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        async with session_factory() as session:
            await discover(session, provider.issuer)
            httpserver.clear()
            with pytest.raises(OidcError):
                await discover(session, provider.issuer, fresh=True)

    async def test_an_unreachable_provider_is_reported_as_such(self) -> None:
        async with session_factory() as session:
            with pytest.raises(OidcError) as excinfo:
                await discover(session, "http://127.0.0.1:9")
        assert excinfo.value.code == "provider_unreachable"


class TestExchangeCode:
    async def test_the_code_is_redeemed_with_pkce_and_basic_credentials(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        tokens = await _redeem(provider)
        assert tokens["id_token"].count(".") == 2
        request = provider.token_requests[0]
        assert request["form"]["code_verifier"] == VERIFIER
        assert "client_id" not in request["form"]
        expected = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        assert request["authorization"] == f"Basic {expected}"

    async def test_a_public_client_identifies_itself_without_credentials(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        provider.client_secret = ""
        await _redeem(provider, client_secret="")
        request = provider.token_requests[0]
        assert request["authorization"] is None
        assert request["form"]["client_id"] == CLIENT_ID

    async def test_a_rejected_exchange_carries_the_provider_reason(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        with pytest.raises(OidcError) as excinfo:
            await _redeem(provider, client_secret="wrong")
        assert excinfo.value.code == "exchange_failed"
        assert "client authentication failed" in excinfo.value.message

    async def test_a_wrong_pkce_verifier_is_rejected_by_the_provider(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        with pytest.raises(OidcError) as excinfo:
            await _redeem(provider, code_verifier="x" * 43)
        assert "PKCE verification failed" in excinfo.value.message


class TestVerifyIdToken:
    async def _verify(
        self,
        httpserver: HTTPServer,
        *,
        nonce: str = "nonce-1",
        client_id: str = CLIENT_ID,
        prepare=None,
    ) -> dict[str, Any]:
        provider = MiniOidcProvider(httpserver)
        provider.add_user("user-alice", email="alice@example.com", email_verified=True, name="Alice")
        if prepare:
            prepare(provider)
        code = provider.authorize(_authorization_url(provider), "user-alice").split("code=")[1].split("&")[0]
        async with session_factory() as session:
            metadata = await discover(session, provider.issuer)
            tokens = await exchange_code(
                session,
                metadata,
                code=code,
                redirect_uri=REDIRECT_URI,
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                code_verifier=VERIFIER,
            )
            return await verify_id_token(session, metadata, tokens["id_token"], client_id=client_id, nonce=nonce)

    async def test_a_signed_token_with_the_right_nonce_returns_its_claims(self, httpserver: HTTPServer) -> None:
        claims = await self._verify(httpserver)
        assert claims["sub"] == "user-alice"
        assert claims["email"] == "alice@example.com"
        assert claims["amr"] == ["phr"]

    async def test_a_token_minted_for_another_nonce_is_refused(self, httpserver: HTTPServer) -> None:
        with pytest.raises(OidcError) as excinfo:
            await self._verify(httpserver, nonce="nonce-other")
        assert excinfo.value.code == "id_token_invalid"

    async def test_a_token_minted_for_another_client_is_refused(self, httpserver: HTTPServer) -> None:
        with pytest.raises(OidcError) as excinfo:
            await self._verify(httpserver, client_id="someone-else")
        assert excinfo.value.code == "id_token_invalid"

    @pytest.mark.parametrize("label", ["expired", "audience", "issuer", "issued-in-the-future"])
    async def test_claims_that_do_not_match_are_refused(self, httpserver: HTTPServer, label: str) -> None:
        soon = int(datetime.now(UTC).timestamp())
        overrides = {
            "expired": {"exp": soon - 1},
            "audience": {"aud": "someone-else"},
            "issuer": {"iss": "https://other.example.com"},
            "issued-in-the-future": {"iat": soon + 10_000},
        }

        def prepare(provider: MiniOidcProvider) -> None:
            provider.id_token_overrides = overrides[label]

        with pytest.raises(OidcError) as excinfo:
            await self._verify(httpserver, prepare=prepare)
        assert excinfo.value.code == "id_token_invalid", label

    async def test_a_token_signed_by_another_key_is_refused(self, httpserver: HTTPServer) -> None:
        def prepare(provider: MiniOidcProvider) -> None:
            provider.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        with pytest.raises(OidcError) as excinfo:
            await self._verify(httpserver, prepare=prepare)
        assert excinfo.value.code == "id_token_invalid"

    async def test_an_unsigned_token_is_refused(self, httpserver: HTTPServer) -> None:
        def prepare(provider: MiniOidcProvider) -> None:
            provider.signing_key = ""
            provider.signing_alg = "none"

        with pytest.raises(OidcError) as excinfo:
            await self._verify(httpserver, prepare=prepare)
        assert "unsupported ID token signing algorithm" in excinfo.value.message

    async def test_a_rotated_key_is_picked_up_by_refetching_the_key_set(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        provider.kid = "rotated-key"
        code = provider.authorize(_authorization_url(provider), "user-alice").split("code=")[1].split("&")[0]
        async with session_factory() as session:
            metadata = await discover(session, provider.issuer)
            httpserver.clear()
            httpserver.expect_request("/token", method="POST").respond_with_handler(provider._token)
            tokens = await exchange_code(
                session,
                metadata,
                code=code,
                redirect_uri=REDIRECT_URI,
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                code_verifier=VERIFIER,
            )
            httpserver.expect_request("/.well-known/jwks.json").respond_with_json({"keys": [provider.public_jwk]})
            claims = await verify_id_token(session, metadata, tokens["id_token"], client_id=CLIENT_ID, nonce="nonce-1")
        assert claims["sub"] == "user-alice"

    async def test_expiry_follows_the_clock(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        tokens = await _redeem(provider)
        async with session_factory() as session:
            metadata = await discover(session, provider.issuer)
            with time_machine.travel(datetime.now(UTC) + timedelta(minutes=5), tick=False):
                claims = await verify_id_token(
                    session, metadata, tokens["id_token"], client_id=CLIENT_ID, nonce="nonce-1"
                )
            with (
                time_machine.travel(datetime.now(UTC) + timedelta(hours=2), tick=False),
                pytest.raises(OidcError),
            ):
                await verify_id_token(session, metadata, tokens["id_token"], client_id=CLIENT_ID, nonce="nonce-1")
        assert claims["sub"] == "user-alice"


class TestUserinfo:
    async def test_the_access_token_unlocks_the_claims(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        provider.add_user("user-alice", name="Alice")
        tokens = await _redeem(provider)
        async with session_factory() as session:
            metadata = await discover(session, provider.issuer)
            claims = await fetch_userinfo(session, metadata, tokens["access_token"])
            with pytest.raises(OidcError):
                await fetch_userinfo(session, metadata, "not-a-token")
        assert claims == {"sub": "user-alice", "name": "Alice"}

    async def test_no_userinfo_endpoint_means_no_request(self, httpserver: HTTPServer) -> None:
        provider = MiniOidcProvider(httpserver)
        async with session_factory() as session:
            metadata = await discover(session, provider.issuer)
            httpserver.clear()
            assert await fetch_userinfo(session, replace(metadata, userinfo_endpoint=""), "any") == {}
