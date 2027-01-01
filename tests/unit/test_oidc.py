"""Unit tests for the OpenID Connect protocol helpers (``progress.utils.oidc``) — pure functions, no IO."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from progress.utils.oidc import (
    DEFAULT_RETURN_PATH,
    OidcError,
    ProviderMetadata,
    build_authorization_url,
    build_identity,
    generate_pkce_pair,
    hash_binding,
    hash_token,
    parse_discovery,
    peek_discovery,
    pkce_challenge,
    safe_return_path,
)


def discovery_document(**overrides):
    document = {
        "issuer": "https://id.example.com",
        "authorization_endpoint": "https://id.example.com/authorize",
        "token_endpoint": "https://id.example.com/token",
        "jwks_uri": "https://id.example.com/.well-known/jwks.json",
        "userinfo_endpoint": "https://id.example.com/userinfo",
        "scopes_supported": ["openid", "profile", "email"],
        "id_token_signing_alg_values_supported": ["RS256", "ES256"],
    }
    document.update(overrides)
    return document


class TestPkce:
    def test_challenge_matches_rfc_7636_appendix_b(self) -> None:
        assert (
            pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
            == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        )

    def test_generated_pair_is_within_the_verifier_length_range(self) -> None:
        verifier, challenge = generate_pkce_pair()
        assert 43 <= len(verifier) <= 128
        assert pkce_challenge(verifier) == challenge

    def test_pairs_are_unique(self) -> None:
        assert generate_pkce_pair() != generate_pkce_pair()


class TestSafeReturnPath:
    @pytest.mark.parametrize("value", ["/reports", "/reports/12?tab=full", "/settings/config/core#auth", "/"])
    def test_same_origin_paths_pass_through(self, value: str) -> None:
        assert safe_return_path(value) == value

    @pytest.mark.parametrize(
        "value",
        [
            None,
            "",
            "reports",
            "https://evil.example/",
            "//evil.example/",
            "/\\evil.example",
            "/a\r\nLocation: x",
            "/a\tb",
        ],
    )
    def test_everything_else_falls_back_to_the_reports_page(self, value: str | None) -> None:
        assert safe_return_path(value) == DEFAULT_RETURN_PATH


class TestTokens:
    def test_hashes_are_sha256_hex_and_bindings_tolerate_a_missing_cookie(self) -> None:
        assert hash_token("abc") == hash_token("abc")
        assert len(hash_token("abc")) == 64
        assert hash_binding(None) == hash_binding("")
        assert hash_binding(None) != hash_binding("cookie")


class TestParseDiscovery:
    def test_pocket_id_is_detected_from_its_documentation_link(self) -> None:
        metadata = parse_discovery(
            discovery_document(service_documentation="https://pocket-id.org/docs/"), "https://id.example.com"
        )
        assert metadata.is_pocket_id is True
        assert metadata.name == "Pocket ID"
        assert metadata.client_setup_url == "https://id.example.com/settings/admin/clients?new"

    def test_other_providers_stay_generic(self) -> None:
        metadata = parse_discovery(discovery_document(), "https://id.example.com")
        assert metadata.is_pocket_id is False
        assert metadata.name == "OpenID Connect"
        assert metadata.client_setup_url == "https://id.example.com"

    def test_trailing_slash_on_either_side_is_the_same_issuer(self) -> None:
        assert parse_discovery(discovery_document(issuer="https://id.example.com/"), "https://id.example.com").issuer == "https://id.example.com/"  # fmt: skip
        assert parse_discovery(discovery_document(), "https://id.example.com/").issuer == "https://id.example.com"

    def test_a_provider_identifying_as_someone_else_is_refused(self) -> None:
        with pytest.raises(OidcError) as excinfo:
            parse_discovery(discovery_document(), "https://other.example.com")
        assert excinfo.value.code == "issuer_mismatch"

    @pytest.mark.parametrize("missing", ["issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"])
    def test_each_required_endpoint_must_be_present(self, missing: str) -> None:
        document = discovery_document()
        document[missing] = ""
        with pytest.raises(OidcError) as excinfo:
            parse_discovery(document, "https://id.example.com")
        assert excinfo.value.code == "discovery_invalid"
        assert missing in excinfo.value.message

    def test_only_unsupported_signing_algorithms_are_refused(self) -> None:
        with pytest.raises(OidcError) as excinfo:
            parse_discovery(
                discovery_document(id_token_signing_alg_values_supported=["ML-DSA-65"]), "https://id.example.com"
            )
        assert excinfo.value.code == "discovery_invalid"

    def test_a_document_without_an_algorithm_list_is_accepted(self) -> None:
        document = discovery_document()
        del document["id_token_signing_alg_values_supported"]
        assert parse_discovery(document, "https://id.example.com").id_token_signing_algs == ()

    def test_a_non_object_is_not_a_discovery_document(self) -> None:
        with pytest.raises(OidcError):
            parse_discovery(["nope"], "https://id.example.com")  # ty: ignore[invalid-argument-type]


class TestAuthorizationUrl:
    def test_every_parameter_of_the_code_flow_is_present(self) -> None:
        metadata = parse_discovery(discovery_document(), "https://id.example.com")
        url = build_authorization_url(
            metadata,
            client_id="progress",
            redirect_uri="https://progress.example.com/api/v1/auth/oidc/callback",
            state="state-123",
            nonce="nonce-456",
            code_challenge="challenge-789",
            scope="openid profile email",
        )
        parsed = urlparse(url)
        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://id.example.com/authorize"
        assert parse_qs(parsed.query) == {
            "response_type": ["code"],
            "client_id": ["progress"],
            "redirect_uri": ["https://progress.example.com/api/v1/auth/oidc/callback"],
            "scope": ["openid profile email"],
            "state": ["state-123"],
            "nonce": ["nonce-456"],
            "code_challenge": ["challenge-789"],
            "code_challenge_method": ["S256"],
        }


class TestBuildIdentity:
    metadata = ProviderMetadata(
        issuer="https://id.example.com",
        authorization_endpoint="https://id.example.com/authorize",
        token_endpoint="https://id.example.com/token",
        jwks_uri="https://id.example.com/.well-known/jwks.json",
    )

    def test_id_token_and_userinfo_claims_merge_with_userinfo_winning(self) -> None:
        identity = build_identity(
            self.metadata,
            {
                "iss": "https://id.example.com",
                "sub": "user-1",
                "email": "old@example.com",
                "email_verified": True,
                "preferred_username": "alice",
                "picture": "https://id.example.com/api/users/user-1/profile-picture.png",
                "groups": ["admins", "devs"],
            },
            {"sub": "user-1", "email": "new@example.com", "name": "Alice Example"},
        )
        assert identity.issuer == "https://id.example.com"
        assert identity.sub == "user-1"
        assert identity.email == "new@example.com"
        assert identity.email_verified is True
        assert identity.name == "Alice Example"
        assert identity.preferred_username == "alice"
        assert identity.picture == "https://id.example.com/api/users/user-1/profile-picture.png"
        assert identity.groups == ("admins", "devs")

    def test_email_is_verified_only_by_a_boolean_true(self) -> None:
        base = {"iss": "https://id.example.com", "sub": "user-1", "email": "a@example.com"}
        assert build_identity(self.metadata, {**base, "email_verified": True}, {}).email_verified is True
        assert build_identity(self.metadata, {**base, "email_verified": "true"}, {}).email_verified is False
        assert build_identity(self.metadata, base, {}).email_verified is False

    def test_name_falls_back_to_display_name_then_to_given_and_family_name(self) -> None:
        base = {"iss": "https://id.example.com", "sub": "user-1"}
        assert build_identity(self.metadata, {**base, "display_name": "Alice"}, {}).name == "Alice"
        assert build_identity(self.metadata, {**base, "name": "Alice", "display_name": "Al"}, {}).name == "Alice"
        built = build_identity(self.metadata, {**base, "given_name": "Alice", "family_name": "Example"}, {})
        assert built.name == "Alice Example"

    def test_groups_accept_a_list_or_a_space_separated_string(self) -> None:
        base = {"iss": "https://id.example.com", "sub": "user-1"}
        assert build_identity(self.metadata, {**base, "groups": "admins devs"}, {}).groups == ("admins", "devs")
        assert build_identity(self.metadata, {**base, "groups": ["a", " b ", ""]}, {}).groups == ("a", "b")
        assert build_identity(self.metadata, base, {}).groups == ()

    def test_a_userinfo_subject_other_than_the_id_token_is_refused(self) -> None:
        with pytest.raises(OidcError) as excinfo:
            build_identity(self.metadata, {"iss": "https://id.example.com", "sub": "user-1"}, {"sub": "user-2"})
        assert excinfo.value.code == "userinfo_failed"


async def test_peek_never_fetches() -> None:
    assert peek_discovery("https://never-contacted.example.com") is None
