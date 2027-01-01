"""Shared Pydantic response models.

Per:
- All responses declare a ``response_model`` (Pydantic) for runtime validation
  + complete OpenAPI schema (the frontend's single source of truth).
- Unified pagination shape: ``{items, page, page_size, total, has_next}``.
- Unified error envelope: ``{"error": {"code", "message", "details"}}``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ErrorDetail(BaseModel):
    """Error envelope payload."""

    model_config = ConfigDict(extra="forbid")
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    """Top-level error envelope: ``{"error": {...}}``."""

    model_config = ConfigDict(extra="forbid")
    error: ErrorDetail


class PaginationMeta(BaseModel):
    """Pagination metadata shared by every list endpoint."""

    model_config = ConfigDict(extra="forbid")
    page: int = Field(ge=1, default=1)
    page_size: int = Field(ge=1, le=100, default=20)
    total: int = Field(ge=0, default=0)
    has_next: bool = False


class PaginatedResponse[T](BaseModel):
    """Unified paginated response shape."""

    model_config = ConfigDict(extra="forbid")
    items: list[T]
    page: int = Field(ge=1, default=1)
    page_size: int = Field(ge=1, le=100, default=20)
    total: int = Field(ge=0, default=0)
    has_next: bool = False


class HealthResponse(BaseModel):
    """Liveness probe response (no auth, no DB hit)."""

    model_config = ConfigDict(extra="forbid")
    status: str = "ok"


class ReadyResponse(BaseModel):
    """Readiness probe response (pings DB)."""

    model_config = ConfigDict(extra="forbid")
    status: str = "ok"
    database: str = "ok"


class VersionResponse(BaseModel):
    """Version info response."""

    model_config = ConfigDict(extra="forbid")
    name: str = "progress"
    version: str = "0.0.1"
    build: str = "undefined"


class IntegrationSummary(BaseModel):
    """One registered integration in ``GET /api/v1/integrations``."""

    model_config = ConfigDict(extra="forbid")
    name: str
    config_schema: dict[str, Any] = Field(default_factory=dict)


class ReportSummary(BaseModel):
    """Lightweight report representation for list responses."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: int
    report_type: str
    title: str
    commit_hash: str
    previous_commit_hash: str | None = None
    commit_count: int
    markpost_url: str | None = None
    created_at: str


class ReportDetail(BaseModel):
    """Full report including rendered HTML content."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: int
    report_type: str
    title: str
    commit_hash: str
    previous_commit_hash: str | None = None
    commit_count: int
    markpost_url: str | None = None
    content: str
    rendered_html: str
    created_at: str


class RawMarkdownResponse(BaseModel):
    """Raw markdown response for ``GET /api/v1/reports/{id}/raw``."""

    model_config = ConfigDict(extra="forbid")
    id: int
    report_type: str
    title: str
    markdown: str


class ConfigSectionResponse(BaseModel):
    """Per-section config dump with secrets masked (SecretStr → ``**********``)."""

    model_config = ConfigDict(extra="forbid")
    section: str
    data: dict[str, Any]


class AllConfigResponse(BaseModel):
    """``{section: data}`` map for ``GET /api/v1/config``."""

    model_config = ConfigDict(extra="forbid")
    core: dict[str, Any] = Field(default_factory=dict)
    plugins: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ConfigSchemaResponse(BaseModel):
    """``{section: JSON Schema}`` map for ``GET /api/v1/config/schema``."""

    model_config = ConfigDict(extra="forbid")
    schemas: dict[str, dict[str, Any]]


class ConfigUpdateRequest(BaseModel):
    """Body for ``PUT /api/v1/config/{section}``."""

    model_config = ConfigDict(extra="forbid")
    data: dict[str, Any]


class ConfigReloadResponse(BaseModel):
    """Acknowledgement for ``POST /api/v1/config/reload``."""

    model_config = ConfigDict(extra="forbid")
    status: str = "ok"
    section: str = "core"


class TestChannelResult(BaseModel):
    """Per-channel outcome of a test notification dispatch."""

    model_config = ConfigDict(extra="forbid")
    channel: str
    ok: bool
    error: str | None = None


class TestNotificationResponse(BaseModel):
    """Aggregated outcome of ``POST /api/v1/config/notifications/test``."""

    model_config = ConfigDict(extra="forbid")
    results: list[TestChannelResult]
    summary: str  # "ok" | "partial_failure" | "no_channels"


class LanguageResponse(BaseModel):
    """Configured UI/notifications language for ``GET /api/v1/config/language``.

    The SPA reads this on boot so its initial locale matches the server's
    ``core.language`` (instead of only honouring localStorage / the browser's
    Accept-Language, which left the UI in English even when zh-Hans was
    configured). Returned unmasked — language is not a secret.
    """

    model_config = ConfigDict(extra="forbid")
    language: str


class LanguageUpdateRequest(BaseModel):
    """Body for ``PUT /api/v1/config/language``.

    A dedicated single-field endpoint (rather than ``PUT /api/v1/config/core``)
    so the language switcher can change language atomically without having to
    round-trip the whole (masked) core section.
    """

    model_config = ConfigDict(extra="forbid")
    language: str


ProviderKind = Literal["pocket-id", "oidc"]


class TokenResponse(BaseModel):
    """A JWT pair; ``return_to`` rides along when single sign-on issues it."""

    model_config = ConfigDict(extra="forbid")

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    return_to: str = ""


class RefreshRequest(BaseModel):
    """Body for ``POST /api/v1/auth/refresh``."""

    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(min_length=1)


class UserResponse(BaseModel):
    """The authenticated user's profile and how it can sign in."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    username: str
    email: str
    is_active: bool
    is_superuser: bool
    display_name: str
    avatar_url: str
    has_password: bool
    oidc_issuer: str | None = None


class PasswordProvider(BaseModel):
    """Whether the username and password form is offered."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool


class OidcProviderInfo(BaseModel):
    """The configured single sign-on provider as the sign-in page renders it."""

    model_config = ConfigDict(extra="forbid")
    name: str
    kind: ProviderKind
    start_url: str


class AuthProvidersResponse(BaseModel):
    """Sign-in methods offered by ``GET /api/v1/auth/providers``."""

    model_config = ConfigDict(extra="forbid")
    password: PasswordProvider
    oidc: OidcProviderInfo | None = None


class OidcHandoffRequest(BaseModel):
    """Body for ``POST /api/v1/auth/oidc/token``: the one-time code the callback carried."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=512)


class OidcLinkStartResponse(BaseModel):
    """Where the browser goes to start linking the signed-in account."""

    model_config = ConfigDict(extra="forbid")
    url: str


class OidcDiscoverRequest(BaseModel):
    """Body for ``POST /api/v1/auth/oidc/discover``; an empty issuer asks only for the redirect URI."""

    model_config = ConfigDict(extra="forbid")
    issuer_url: str = Field(default="", max_length=2048)


class OidcProviderDiscovery(BaseModel):
    """What the setup wizard shows about a reachable provider."""

    model_config = ConfigDict(extra="forbid")
    name: str
    kind: ProviderKind
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str = ""
    jwks_uri: str
    end_session_endpoint: str = ""
    scopes: list[str] = Field(default_factory=list)
    signing_algs: list[str] = Field(default_factory=list)
    client_setup_url: str


class OidcDiscoveryResponse(BaseModel):
    """Outcome of the setup wizard's connection check."""

    model_config = ConfigDict(extra="forbid")
    redirect_uri: str
    provider: OidcProviderDiscovery | None = None
    error_code: str | None = None
    error: str | None = None


__all__ = [
    "AllConfigResponse",
    "AuthProvidersResponse",
    "ConfigReloadResponse",
    "ConfigSchemaResponse",
    "ConfigSectionResponse",
    "ConfigUpdateRequest",
    "ErrorDetail",
    "ErrorResponse",
    "HealthResponse",
    "IntegrationSummary",
    "LanguageResponse",
    "LanguageUpdateRequest",
    "OidcDiscoverRequest",
    "OidcDiscoveryResponse",
    "OidcHandoffRequest",
    "OidcLinkStartResponse",
    "OidcProviderDiscovery",
    "OidcProviderInfo",
    "PaginatedResponse",
    "PaginationMeta",
    "PasswordProvider",
    "ProviderKind",
    "RawMarkdownResponse",
    "ReadyResponse",
    "RefreshRequest",
    "ReportDetail",
    "ReportSummary",
    "TestChannelResult",
    "TestNotificationResponse",
    "TokenResponse",
    "UserResponse",
    "VersionResponse",
]
