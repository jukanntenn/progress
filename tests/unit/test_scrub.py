"""Unit tests for ``progress.observability.scrub``."""

from __future__ import annotations

from pydantic import BaseModel, SecretStr
import pytest

from progress.observability import scrub
from progress.observability.scrub import register_secrets, scrub_event, scrub_secrets, scrub_secrets_processor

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


KUMA_URL = "http://kuma.example.com:3001/api/push/kUWa3xP9qR7mZ2vT"
KUMA_TOKEN = "kUWa3xP9qR7mZ2vT"
FEISHU_URL = "https://open.feishu.cn/open-apis/bot/v2/hook/3f2a9c1e-7b4d-4e8a-9c0d-5b6f7a8e9d10"
FEISHU_TOKEN = "3f2a9c1e-7b4d-4e8a-9c0d-5b6f7a8e9d10"


class TestKnownSecrets:
    """The registry of configured secret values filled by ``register_secrets``."""

    def test_bare_value_hidden_wherever_it_appears(self) -> None:
        register_secrets("ghp_16charactertoken")
        assert scrub_secrets("clone failed for ghp_16charactertoken: 401") == "clone failed for [REDACTED]: 401"

    def test_secret_url_keeps_origin_public_path_and_query(self) -> None:
        register_secrets(KUMA_URL)
        assert (
            scrub_secrets(f"GET {KUMA_URL}?status=up&msg=run+ok")
            == "GET http://kuma.example.com:3001/api/push/[REDACTED]?status=up&msg=run+ok"
        )

    def test_public_path_words_survive_next_to_the_token(self) -> None:
        register_secrets(FEISHU_URL)
        assert scrub_secrets(FEISHU_URL) == "https://open.feishu.cn/open-apis/bot/v2/hook/[REDACTED]"

    def test_token_hidden_on_its_own(self) -> None:
        register_secrets(KUMA_URL)
        assert scrub_secrets(f"push to /api/push/{KUMA_TOKEN} timed out") == "push to /api/push/[REDACTED] timed out"

    def test_token_covers_a_variant_of_the_url(self) -> None:
        register_secrets(KUMA_URL)
        assert (
            scrub_secrets(f"https://kuma.example.com/api/push/{KUMA_TOKEN}")
            == "https://kuma.example.com/api/push/[REDACTED]"
        )

    def test_letter_only_token_hides_inside_its_url(self) -> None:
        register_secrets("https://markpost.example.com/uploadtoken")
        assert (
            scrub_secrets("POST https://markpost.example.com/uploadtoken")
            == "POST https://markpost.example.com/[REDACTED]"
        )
        assert scrub_secrets("uploadtoken") == "uploadtoken"

    def test_userinfo_never_reaches_the_stand_in(self) -> None:
        register_secrets("https://user:hunter2@host.example.com/api/push/token12345")
        assert (
            scrub_secrets("https://user:hunter2@host.example.com/api/push/token12345")
            == "https://host.example.com/api/push/[REDACTED]"
        )

    def test_short_and_masked_values_are_skipped(self) -> None:
        register_secrets({"password": "abc", "token": "**********"})
        assert scrub_secrets("abc ********** kept") == "abc ********** kept"

    def test_model_registers_secret_str_and_secret_named_values(self) -> None:
        class Channel(BaseModel):
            name: str
            webhook_url: SecretStr

        class Cfg(BaseModel):
            api_key: SecretStr
            channel: Channel
            language: str

        register_secrets(
            Cfg(
                api_key=SecretStr("sk-abcdefghijklmnop"),
                channel=Channel(name="jobs", webhook_url=SecretStr(KUMA_URL)),
                language="zh-Hans",
            )
        )
        assert scrub_secrets({"msg": "sk-abcdefghijklmnop /api/push/kUWa3xP9qR7mZ2vT jobs zh-Hans"}) == {
            "msg": "[REDACTED] /api/push/[REDACTED] jobs zh-Hans"
        }

    def test_mapping_registers_secret_named_keys_only(self) -> None:
        register_secrets(
            {
                "base_url": "http://localhost:18080",
                "api_key": "real_api_key_123",
                "tokens": ["nested_token_987"],
                "language": "zh-Hans",
            }
        )
        assert (
            scrub_secrets("http://localhost:18080 real_api_key_123 nested_token_987 zh-Hans")
            == "http://localhost:18080 [REDACTED] [REDACTED] zh-Hans"
        )

    def test_longer_secret_wins_over_its_substring(self) -> None:
        register_secrets("abcdefgh")
        register_secrets("abcdefghij")
        assert scrub_secrets("abcdefghij") == "[REDACTED]"

    def test_registration_is_idempotent(self) -> None:
        register_secrets(KUMA_URL)
        before = dict(scrub._known_secrets)
        register_secrets(KUMA_URL)
        assert scrub._known_secrets == before

    def test_non_string_values_do_not_raise(self) -> None:
        register_secrets({"token": 123456789, "password": None, "secret": {"nested": ["qwertyuiop", 7]}})
        assert scrub_secrets("qwertyuiop 123456789") == "qwertyuiop 123456789"
