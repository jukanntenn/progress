"""CoreConfig: top-level aggregate root for project configuration.

- Ansible class (config.toml, :ro): only ``state_home``.
- Core Web class (DB config table section="core"): user preferences, credentials,
  business tuning. Loaded from DB at runtime, optionally seeded from
  ``config.db.toml``.
- Plugin config (DB config table section=plugin name): each integration owns its
  own Pydantic config model.

All secret fields use ``pydantic.SecretStr`` so ``model_dump_json()`` emits
``**********`` automatically (no hand-written masking).

Domain config models live in their respective packages
(Django app-style): ``NotificationConfig`` in ``cli/notifications/``,
``ObservabilityConfig`` in ``observability/``.
"""

from __future__ import annotations

from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings

from progress.cli.notifications.config import NotificationConfig
from progress.observability.config import ObservabilityConfig


class GitHubConfig(BaseModel):
    """GitHub credentials (Web class, user-editable)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "integrations", "ui_order": 10},
    )
    gh_token: SecretStr = Field(
        default=SecretStr(""),
        title="GitHub Access Token",
        description="Personal access token for GitHub API calls. Requires `repo` read scope. "
        "Create one at GitHub Settings → Developer settings → Personal access tokens.",
        examples=["ghp_xxxxxxxxxxxx"],
    )
    proxy: str = Field(
        default="",
        title="HTTP Proxy",
        description="Optional HTTP(S) proxy for reaching GitHub. Leave empty for direct connection.",
        examples=["http://127.0.0.1:7890"],
    )


class AnalysisConfig(BaseModel):
    """Pydantic AI provider/model configuration (Web class).

    ``concurrency`` is the per-integration run concurrency. It
    controls how many repos/trackers/types an integration processes in
    parallel; AI calls themselves are still serialized by a global semaphore
    (``AI_CONCURRENCY`` constant in ``cli/ai/agent.py``).
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "integrations", "ui_order": 20},
    )
    provider: str = Field(
        default="",
        title="AI Provider",
        description="The model provider used for AI analysis.",
        examples=["openai", "deepseek"],
    )
    model: str = Field(
        default="",
        title="AI Model",
        description="Specific model identifier to use for analysis.",
        examples=["gpt-4o", "deepseek-chat"],
        json_schema_extra={"ui_group": "integrations", "ui_order": 40},
    )
    api_key: SecretStr = Field(
        default=SecretStr(""),
        title="AI API Key",
        description="Secret key for authenticating with the AI provider.",
    )
    base_url: str = Field(
        default="",
        title="API Base URL",
        description="Custom API endpoint. Leave empty to use the provider's default.",
        examples=["https://api.openai.com/v1"],
    )
    language: str = Field(
        default="en",
        title="Report Language",
        description="Language the AI uses when generating analysis reports.",
        examples=["en", "zh-Hans"],
    )
    concurrency: int = Field(
        default=1,
        ge=1,
        le=10,
        title="Concurrency",
        description="Number of integrations processed in parallel. Higher values speed up runs "
        "but increase AI resource usage and rate-limit risk. Range 1–10.",
        examples=[1, 2, 3],
    )


class MarkpostConfig(BaseModel):
    """MarkPost publishing target (Web class)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "system", "ui_order": 10},
    )
    enabled: bool = Field(
        default=False,
        title="Publish to MarkPost",
        description="When enabled, reports are published to the configured MarkPost instance.",
    )
    url: SecretStr = Field(
        default=SecretStr(""),
        title="MarkPost URL",
        description="Base URL of the MarkPost publishing endpoint.",
        examples=["https://markpost.example.com"],
    )
    max_batch_size: int = Field(
        default=1_048_576,
        title="Max Batch Size",
        description="Maximum payload size in bytes when publishing to MarkPost.",
        examples=[1_048_576],
    )


class WebConfig(BaseModel):
    """Public-facing web base URL (used for report back-links)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "system", "ui_order": 40},
    )
    base_url: str = Field(
        default="",
        title="Public Web Base URL",
        description="Public-facing base URL of this instance, used for back-links in notifications and RSS.",
        examples=["https://progress.example.com"],
    )


class OidcConfig(BaseModel):
    """OpenID Connect single sign-on (Web class).

    Progress is the relying party of one OpenID Connect provider (Pocket ID,
    Authentik, Keycloak, …). ``enabled`` switches it on together with
    ``issuer_url`` and ``client_id``; an empty ``client_secret`` makes Progress
    a public client that authenticates with PKCE alone.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra={"ui_widget": "oidc-setup"})

    enabled: bool = Field(
        default=False,
        title="Enable Single Sign-On",
        description="Let users sign in through the OpenID Connect provider configured here.",
    )
    issuer_url: str = Field(
        default="",
        title="Issuer URL",
        description="Base URL of the identity provider, without a trailing slash. Progress reads "
        "`/.well-known/openid-configuration` from it.",
        examples=["https://id.example.com"],
    )
    client_id: str = Field(
        default="",
        title="Client ID",
        description="Client identifier the provider issued for Progress.",
    )
    client_secret: SecretStr = Field(
        default=SecretStr(""),
        title="Client Secret",
        description="Secret of a confidential client. Leave empty for a public client, which "
        "authenticates with PKCE alone.",
    )
    redirect_url: str = Field(
        default="",
        title="Redirect URL",
        description="Callback URL registered at the provider. Leave empty to derive it from the public web base URL.",
        examples=["https://progress.example.com/api/v1/auth/oidc/callback"],
    )
    scopes: str = Field(
        default="openid profile email",
        title="Scopes",
        description="Space-separated scopes requested from the provider. `openid` is required.",
        examples=["openid profile email", "openid profile email groups"],
    )
    provider_name: str = Field(
        default="",
        title="Provider Name",
        description="Label on the sign-in button. Leave empty to use the provider's detected name.",
        examples=["Pocket ID"],
    )
    auto_provision: bool = Field(
        default=True,
        title="Create Accounts Automatically",
        description="Create a local account on a user's first sign-in. When off, only accounts "
        "provisioned ahead of time or linked from the Account page can sign in.",
    )
    link_by_email: bool = Field(
        default=False,
        title="Link by Verified Email",
        description="On a first sign-in, attach the provider identity to the existing local account "
        "holding the same email — only when the provider reports the email as verified.",
    )
    superuser_groups: list[str] = Field(
        default_factory=list,
        title="Superuser Groups",
        description="Provider groups whose members are superusers. When set, superuser status follows "
        "the provider's groups on every sign-in; when empty, Progress never changes roles at sign-in.",
    )
    allow_password_login: bool = Field(
        default=True,
        title="Allow Password Sign-In",
        description="Keep the username and password form on the sign-in page. Cannot be turned off "
        "while no superuser can sign in with single sign-on.",
    )

    @field_validator("issuer_url")
    @classmethod
    def normalize_issuer(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @field_validator("scopes")
    @classmethod
    def require_openid_scope(cls, v: str) -> str:
        scopes = v.split()
        if scopes and "openid" not in scopes:
            raise ValueError("scopes must include openid")
        return " ".join(scopes)

    @model_validator(mode="after")
    def require_client_when_enabled(self) -> OidcConfig:
        if self.enabled:
            if not self.issuer_url:
                raise ValueError("issuer_url is required when single sign-on is enabled")
            if not self.client_id:
                raise ValueError("client_id is required when single sign-on is enabled")
        return self


class AuthConfig(BaseModel):
    """Authentication configuration (Web class).

    When ``enabled`` is ``True`` (default), all non-public API endpoints require
    a valid Bearer JWT. ``secret_key`` signs the JWTs; if left empty at startup
    a random key is generated, persisted to the DB config, and used thereafter.
    ``oidc`` configures single sign-on through an OpenID Connect provider.
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "system", "ui_order": 50},
    )
    enabled: bool = Field(
        default=True,
        title="Enable Authentication",
        description="When enabled, all non-public API endpoints require a valid Bearer token.",
    )
    secret_key: SecretStr = Field(
        default=SecretStr(""),
        title="JWT Secret Key",
        description="Secret used to sign access and refresh tokens. A random key is generated "
        "on first boot if left empty.",
    )
    access_token_expire_minutes: int = Field(
        default=30,
        ge=1,
        title="Access Token Lifetime",
        description="Lifetime of access tokens in minutes. Range ≥1.",
        examples=[30],
    )
    refresh_token_expire_days: int = Field(
        default=30,
        ge=1,
        title="Refresh Token Lifetime",
        description="Lifetime of refresh tokens in days. Range ≥1.",
        examples=[30],
    )
    initial_admin_username: str = Field(
        default="admin",
        title="Initial Admin Username",
        description="Username of the superuser created on first boot when authentication is "
        "enabled and the users table is empty.",
        examples=["admin"],
    )
    initial_admin_password: SecretStr = Field(
        default=SecretStr(""),
        title="Initial Admin Password",
        description="Password of the initial superuser. A random password is printed to the logs if left empty.",
    )
    oidc: OidcConfig = Field(default_factory=OidcConfig)


class ScheduleConfig(BaseModel):
    """In-process scheduled runs (PRFC 2026-08-31 phase 4).

    ``cron`` drives the ``scheduled-run`` consumer on the serve tree via
    ``ctx.scheduler`` (croniter, local time, per-entry mutex, no catch-up).
    Empty means no scheduled runs — the container's ``PROGRESS_SCHEDULE_CRON``
    env var is the compatibility fallback.
    """

    model_config = ConfigDict(extra="forbid", json_schema_extra={"ui_group": "schedule", "ui_order": 90})

    cron: str = Field(
        default="",
        title="Schedule (cron)",
        description="Cron expression for scheduled pipeline runs inside the serve process (empty disables).",
        examples=["0 6 * * *", "*/30 * * * *"],
    )


class CoreConfig(BaseSettings):
    """Top-level aggregate root.

    Uses ``pydantic-settings`` ``BaseSettings`` for proper
    configuration management with env variable overrides and TOML file support.

    Only ``state_home`` is loaded from the Ansible-class file (``config.toml``);
    all other fields are populated from the DB ``config`` table (section="core")
    at runtime, optionally seeded from ``config.db.toml``.
    """

    model_config = ConfigDict(
        extra="forbid",
        env_prefix="PROGRESS_",  # ty:ignore[invalid-key]
        env_nested_delimiter="__",  # ty:ignore[invalid-key]
    )
    state_home: str = "data"
    language: str = Field(
        default="en",
        title="Language",
        description="UI and report language. Changing this also switches the running interface immediately.",
        examples=["en", "zh-Hans"],
        json_schema_extra={"ui_group": "preferences", "ui_order": 10},
    )
    timezone: str = Field(
        default="UTC",
        title="Timezone",
        description="Timezone used for report timestamps and scheduling. Must be an IANA zone identifier.",
        examples=["UTC", "Asia/Shanghai"],
        json_schema_extra={"ui_group": "preferences", "ui_order": 20},
    )
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    markpost: MarkpostConfig = Field(default_factory=MarkpostConfig)
    notification: NotificationConfig = Field(default_factory=NotificationConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    web: WebConfig = Field(default_factory=WebConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)

    @field_validator("timezone", mode="before")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        if v not in available_timezones():
            raise ValueError(f"Invalid timezone: '{v}'")
        return v

    @field_validator("language", mode="before")
    @classmethod
    def normalize_language(cls, v: str) -> str:
        return _normalize_bcp47(v) if v else v


def _normalize_bcp47(tag: str) -> str:
    """Normalize a language tag to BCP-47 canonical casing.

    Sub-tags are cased per their role: the primary language is lowercased, a
    4-letter script sub-tag is title-cased (``Hans``), and a 2-letter region is
    uppercased. This matches what ``Intl.getCanonicalLocales`` produces in the
    browser (and what i18next uses to key its resource bundles), so the value
    stored in the DB round-trips with the SPA without case-mismatch fallbacks.
    Examples: ``zh-hans``/``ZH-HANS`` → ``zh-Hans``; ``pt-br`` → ``pt-BR``;
    ``en`` → ``en``.
    """
    parts = tag.split("-")
    if not parts:
        return tag
    parts[0] = parts[0].lower()
    for i in range(1, len(parts)):
        sub = parts[i]
        parts[i] = sub.capitalize() if len(sub) == 4 else sub.upper()
    return "-".join(parts)
