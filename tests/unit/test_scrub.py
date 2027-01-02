"""Unit tests for ``progress.observability.scrub``."""

from __future__ import annotations

import pytest

from progress.observability.scrub import scrub_event, scrub_secrets, scrub_secrets_processor

TOKEN_URL = "https://x-access-token:ghp_SECRET@github.com/acme/app.git"
CLEAN_URL = "https://github.com/acme/app.git"


class TestScrubSecretKeys:
    @pytest.mark.parametrize(
        "key",
        [
            "gh_token",
            "token",
            "password",
            "secret",
            "authorization",
            "webhook_url",
            "dsn",
            "api_key",
            "apikey",
            "api_secret",
            "access_token",
            "refresh_token",
            "client_secret",
            "private_key",
            "session_token",
            "cookie",
            "set_cookie",
            "csrftoken",
            "credentials",
        ],
    )
    def test_known_secret_key_redacted(self, key: str) -> None:
        out = scrub_secrets({key: "super-secret-value"})
        assert out[key] == "[REDACTED]"

    def test_partial_match_redacted(self) -> None:
        out = scrub_secrets({"my_token_field": "value"})
        assert out["my_token_field"] == "[REDACTED]"

    def test_case_insensitive(self) -> None:
        out = scrub_secrets({"API_KEY": "v"})
        assert out["API_KEY"] == "[REDACTED]"

    def test_non_secret_key_preserved(self) -> None:
        out = scrub_secrets({"username": "alice", "id": 42})
        assert out["username"] == "alice"
        assert out["id"] == 42

    def test_non_string_key_does_not_raise(self) -> None:
        assert scrub_secrets({1: "x", None: "y"}) == {1: "x", None: "y"}


class TestScrubNested:
    def test_dict_in_dict(self) -> None:
        out = scrub_secrets({"outer": {"token": "x", "name": "y"}})
        assert out["outer"]["token"] == "[REDACTED]"
        assert out["outer"]["name"] == "y"

    def test_list_of_dicts(self) -> None:
        out = scrub_secrets({"items": [{"token": "a"}, {"name": "b"}]})
        assert out["items"][0]["token"] == "[REDACTED]"
        assert out["items"][1]["name"] == "b"

    def test_tuple(self) -> None:
        out = scrub_secrets(({"token": "x"}, "plain"))
        assert out[0]["token"] == "[REDACTED]"
        assert out[1] == "plain"

    def test_scalar_passthrough(self) -> None:
        assert scrub_secrets(42) == 42
        assert scrub_secrets(None) is None
        assert scrub_secrets(True) is True


class TestScrubUrl:
    def test_strips_credentials_from_url(self) -> None:
        assert scrub_secrets(TOKEN_URL) == CLEAN_URL

    def test_url_with_port(self) -> None:
        assert scrub_secrets("https://user:pass@host:8080/path") == "https://host:8080/path"

    def test_strips_credentials_inside_a_message(self) -> None:
        message = f"clone attempt 1/3 failed for acme/app: git clone {TOKEN_URL} /tmp/repo failed (exit=128): fatal"
        assert scrub_secrets(message) == message.replace(TOKEN_URL, CLEAN_URL)

    def test_two_urls_in_one_message(self) -> None:
        message = f"clone {TOKEN_URL} then push {TOKEN_URL}"
        assert scrub_secrets(message) == f"clone {CLEAN_URL} then push {CLEAN_URL}"

    def test_multiple_at_signs_strip_through_the_last(self) -> None:
        assert scrub_secrets("https://user:p@a@host/path") == "https://host/path"

    def test_credentials_at_end_of_string(self) -> None:
        assert scrub_secrets("retrying https://user:pass@host") == "retrying https://host"

    def test_ipv6_host_survives(self) -> None:
        assert scrub_secrets("https://user:pass@[::1]:8080/path") == "https://[::1]:8080/path"

    def test_invalid_port_does_not_raise(self) -> None:
        assert scrub_secrets("https://user:pass@host:not-a-port/path") == "https://host:not-a-port/path"

    def test_url_without_credentials_unchanged(self) -> None:
        assert scrub_secrets(CLEAN_URL) == CLEAN_URL

    def test_non_url_string_unchanged(self) -> None:
        assert scrub_secrets("just a string") == "just a string"

    def test_string_with_no_scheme_unchanged(self) -> None:
        assert scrub_secrets("user:pass@host") == "user:pass@host"

    def test_at_sign_in_path_unchanged(self) -> None:
        assert scrub_secrets("https://example.com/@mention") == "https://example.com/@mention"

    def test_string_with_space_without_credentials_unchanged(self) -> None:
        value = "https://example.com/ with space"
        assert scrub_secrets(value) == value


class TestScrubCredentialValues:
    """PROGRESS-7 shipped ``OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer%20<token>``
    to Bugsink in a captured env local: the key name carries no marker and the
    value is not URL userinfo, so neither earlier rule saw it."""

    OTLP_HEADERS = "Authorization=Bearer%20" + "1b1d" * 16

    def test_percent_encoded_authorization_header_list(self) -> None:
        assert scrub_secrets({"OTEL_EXPORTER_OTLP_HEADERS": self.OTLP_HEADERS}) == {
            "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=[REDACTED]"
        }

    def test_authorization_header_forms(self) -> None:
        assert scrub_secrets("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.e30.sig") == "Authorization: [REDACTED]"
        assert scrub_secrets("Authorization: Basic dXNlcjpwYXNz") == "Authorization: [REDACTED]"
        assert scrub_secrets("Proxy-Authorization=abc123") == "Proxy-Authorization=[REDACTED]"
        assert (
            scrub_secrets("request with Authorization: Custom abc failed") == "request with Authorization: [REDACTED]"
        )

    def test_authorization_inside_a_structured_string(self) -> None:
        assert scrub_secrets("headers={'Authorization': 'Bearer ghp_XYZ'}") == "headers={'Authorization': '[REDACTED]'}"
        assert (
            scrub_secrets('{"Authorization": "Bearer ghp_XYZ", "x": "y"}')
            == '{"Authorization": "[REDACTED]", "x": "y"}'
        )

    def test_bearer_token_alone(self) -> None:
        assert scrub_secrets("request with Bearer ghp_XYZ rejected") == "request with Bearer [REDACTED] rejected"
        assert scrub_secrets("Bearer%20abc.def-123") == "Bearer%20[REDACTED]"

    @pytest.mark.parametrize(
        "text",
        [
            "access_token=eyJhbGci",
            '{"access_token": "eyJhbGci", "token_type": "bearer"}',
            "https://example.com/cb?refresh_token=abc&state=1",
            "api_key=sk-123,other=1",
            "api-key: abc123",
            "client_secret=abc",
            "password: hunter2",
            "Authorization=Bearer%20" + "1b1d" * 16,
        ],
    )
    def test_secret_assignment_values(self, text: str) -> None:
        assert "[REDACTED]" in scrub_secrets(text)
        assert scrub_secrets(text) == scrub_secrets(scrub_secrets(text))

    @pytest.mark.parametrize(
        "text",
        [
            "WWW-Authenticate: Bearer",
            "Authorization header missing",
            "max_tokens=1000 next_token=abc",
            "run summary: repo[status=partial reports=19 events=0]",
            "repo vrtmrz/obsidian-livesync: processing (branch=main)",
            "commit_count: 2, current_commit: 869894ac",
        ],
    )
    def test_non_credential_string_unchanged(self, text: str) -> None:
        assert scrub_secrets(text) == text


class TestScrubAdapters:
    def test_scrub_event_returns_a_redacted_copy(self) -> None:
        event = {"extra": {"password": "x"}, "message": f"failed on {TOKEN_URL}"}
        out = scrub_event(event, {"some": "hint"})
        assert out["extra"]["password"] == "[REDACTED]"
        assert out["message"] == f"failed on {CLEAN_URL}"
        assert event["extra"]["password"] == "x"

    def test_processor_signature(self) -> None:
        event_dict = {"token": "x", "msg": "hi"}
        out = scrub_secrets_processor(None, "info", event_dict)
        assert out["token"] == "[REDACTED]"
        assert out["msg"] == "hi"
