"""OpenID Connect single sign-in endpoints: the browser round trip and the setup helpers.

- ``GET /api/v1/auth/providers`` (public) — the sign-in methods the sign-in page renders.
- ``GET /api/v1/auth/oidc/start`` — begins a sign-in: a single-use state with PKCE, a browser-binding cookie, and a redirect to the provider.
- ``GET /api/v1/auth/oidc/callback`` — ends it: the code is exchanged server-side, the ID token verified, the identity mapped to an account, and the browser sent to the SPA with a one-time hand-off code, so tokens never travel in a URL.
- ``POST /api/v1/auth/oidc/token`` — swaps the hand-off code for Progress JWTs.
- ``POST /api/v1/auth/oidc/link`` and ``DELETE /api/v1/auth/oidc/identity`` — link or unlink the signed-in account.
- ``POST /api/v1/auth/oidc/discover`` (superuser) — the setup wizard's connection check.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Annotated
from urllib.parse import urlencode

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from progress.api.auth import CurrentSuperuser, CurrentUser, user_response
from progress.api.deps import get_config, get_session
from progress.api.routes._limiter import limiter
from progress.api.routes.auth import issue_tokens
from progress.api.schemas import (
    AuthProvidersResponse,
    OidcDiscoverRequest,
    OidcDiscoveryResponse,
    OidcHandoffRequest,
    OidcLinkStartResponse,
    OidcProviderDiscovery,
    OidcProviderInfo,
    PasswordProvider,
    ProviderKind,
    TokenResponse,
    UserResponse,
)
from progress.config.root import CoreConfig
from progress.db.models import User
from progress.db.models.auth_handoff import KIND_CODE, KIND_LINK, KIND_STATE
from progress.observability import record_business_event
from progress.runtime.auth import (
    CODE_TTL,
    LINK_TTL,
    STATE_TTL,
    consume_handoff,
    create_handoff,
    link_oidc_identity,
    resolve_oidc_user,
    unlink_oidc_identity,
)
from progress.utils.oidc import (
    DEFAULT_RETURN_PATH,
    Identity,
    OidcError,
    ProviderMetadata,
    build_authorization_url,
    build_identity,
    discover,
    exchange_code,
    fetch_jwks,
    fetch_userinfo,
    generate_pkce_pair,
    hash_binding,
    new_token,
    peek_discovery,
    safe_return_path,
    verify_id_token,
)

router = APIRouter(tags=["auth"])

ConfigDep = Annotated[CoreConfig, Depends(get_config)]
SessionDep = Annotated[aiohttp.ClientSession, Depends(get_session)]

COOKIE_NAME = "progress_oidc"
COOKIE_PATH = "/api/v1/auth"
COOKIE_MAX_AGE = 600
CALLBACK_PATH = "/api/v1/auth/oidc/callback"
START_PATH = "/api/v1/auth/oidc/start"
SPA_LOGIN_PATH = "/login"
SPA_CALLBACK_PATH = "/login/callback"
ACCOUNT_PATH = "/settings/account"

_BACKGROUND: set[asyncio.Task[None]] = set()


def redirect_uri_for(request: Request, cfg: CoreConfig) -> str:
    """The callback URL registered at the provider: explicit, then public base URL, then this request's origin."""
    if cfg.auth.oidc.redirect_url:
        return cfg.auth.oidc.redirect_url
    return f"{_public_origin(request, cfg)}{CALLBACK_PATH}"


def _public_origin(request: Request, cfg: CoreConfig) -> str:
    return (cfg.web.base_url or str(request.base_url)).rstrip("/")


def _cookie_secure(request: Request, cfg: CoreConfig) -> bool:
    explicit = cfg.web.base_url or cfg.auth.oidc.redirect_url
    return explicit.startswith("https://") if explicit else request.url.scheme == "https"


def _configured_oidc(cfg: CoreConfig):
    settings = cfg.auth.oidc
    if not cfg.auth.enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Authentication is disabled")
    if not (settings.enabled and settings.issuer_url and settings.client_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Single sign-on is not configured")
    return settings


def _provider_kind(metadata: ProviderMetadata) -> ProviderKind:
    return "pocket-id" if metadata.is_pocket_id else "oidc"


def _spa_redirect(
    request: Request, cfg: CoreConfig, path: str, *, fragment: str = "", **params: str
) -> RedirectResponse:
    query = urlencode({key: value for key, value in params.items() if value})
    suffix = f"?{query}" if query else ""
    suffix += f"#{fragment}" if fragment else ""
    return RedirectResponse(f"{_public_origin(request, cfg)}{path}{suffix}", status_code=status.HTTP_303_SEE_OTHER)


def _refresh_later(session: aiohttp.ClientSession, issuer_url: str) -> None:
    """Warm the discovery cache off the request path so the sign-in page never waits on the provider."""

    async def _refresh() -> None:
        with suppress(OidcError):
            await discover(session, issuer_url)

    task = asyncio.create_task(_refresh())
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


@router.get("/auth/providers", response_model=AuthProvidersResponse)
async def auth_providers(request: Request, cfg: ConfigDep, session: SessionDep) -> AuthProvidersResponse:
    """The sign-in methods offered; the sign-in page renders from this."""
    settings = cfg.auth.oidc
    password = PasswordProvider(enabled=settings.allow_password_login)
    if not cfg.auth.enabled or not (settings.enabled and settings.issuer_url and settings.client_id):
        return AuthProvidersResponse(password=password)
    metadata = peek_discovery(settings.issuer_url)
    if metadata is None:
        _refresh_later(session, settings.issuer_url)
    name = settings.provider_name or (metadata.name if metadata else "") or "Single sign-on"
    return AuthProvidersResponse(
        password=password,
        oidc=OidcProviderInfo(
            name=name,
            kind=_provider_kind(metadata) if metadata else "oidc",
            start_url=f"{_public_origin(request, cfg)}{START_PATH}",
        ),
    )


@router.get("/auth/oidc/start")
@limiter.limit("30 per minute")
async def oidc_start(
    request: Request,
    cfg: ConfigDep,
    session: SessionDep,
    return_to: str = "",
    ticket: str = "",
) -> RedirectResponse:
    """Begin a sign-in round trip — or an account link when a link ticket is presented."""
    settings = _configured_oidc(cfg)
    return_path = safe_return_path(return_to)
    try:
        metadata = await discover(session, settings.issuer_url)
    except OidcError as e:
        record_business_event("progress.auth.oidc.failed", attributes={"reason": e.code, "step": "start"})
        if ticket:
            return _spa_redirect(request, cfg, ACCOUNT_PATH, link_error=e.code)
        return _spa_redirect(request, cfg, SPA_LOGIN_PATH, error=e.code, return_to=return_path)
    payload: dict[str, object] = {"return_to": return_path}
    if ticket:
        link = await consume_handoff(KIND_LINK, ticket, binding_hash=hash_binding(request.cookies.get(COOKIE_NAME)))
        if link is None:
            return _spa_redirect(request, cfg, ACCOUNT_PATH, link_error="link_expired")
        payload["link_user_id"] = link["user_id"]
    verifier, challenge = generate_pkce_pair()
    nonce = new_token()
    payload.update(nonce=nonce, code_verifier=verifier)
    binding = new_token()
    state = await create_handoff(KIND_STATE, payload, binding_hash=hash_binding(binding), ttl=STATE_TTL)
    response = RedirectResponse(
        build_authorization_url(
            metadata,
            client_id=settings.client_id,
            redirect_uri=redirect_uri_for(request, cfg),
            state=state,
            nonce=nonce,
            code_challenge=challenge,
            scope=settings.scopes,
        ),
        status_code=status.HTTP_303_SEE_OTHER,
    )
    response.set_cookie(
        COOKIE_NAME,
        binding,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request, cfg),
        path=COOKIE_PATH,
    )
    return response


@router.get("/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    cfg: ConfigDep,
    session: SessionDep,
    error: str = "",
    code: str = "",
    state: str = "",
    iss: str = "",
) -> RedirectResponse:
    """Finish a sign-in round trip and hand the browser to the SPA."""
    binding_hash = hash_binding(request.cookies.get(COOKIE_NAME))
    payload = await consume_handoff(KIND_STATE, state, binding_hash=binding_hash) if state else None
    if payload is None:
        record_business_event("progress.auth.oidc.failed", attributes={"reason": "state_invalid", "step": "callback"})
        return _spa_redirect(request, cfg, SPA_LOGIN_PATH, error="state_invalid")
    is_link = "link_user_id" in payload
    return_path = str(payload.get("return_to") or DEFAULT_RETURN_PATH)
    settings = cfg.auth.oidc
    try:
        if error:
            raise OidcError("access_denied" if error == "access_denied" else "provider_error", error)
        metadata = await discover(session, settings.issuer_url)
        if iss and iss.rstrip("/") != metadata.issuer.rstrip("/"):
            raise OidcError("id_token_invalid", "the callback names another issuer")
        tokens = await exchange_code(
            session,
            metadata,
            code=code,
            redirect_uri=redirect_uri_for(request, cfg),
            client_id=settings.client_id,
            client_secret=settings.client_secret.get_secret_value(),
            code_verifier=str(payload["code_verifier"]),
        )
        claims = await verify_id_token(
            session, metadata, tokens["id_token"], client_id=settings.client_id, nonce=str(payload["nonce"])
        )
        userinfo = await fetch_userinfo(session, metadata, tokens["access_token"])
        identity = build_identity(metadata, claims, userinfo)
        if is_link:
            await _complete_link(payload, identity)
            record_business_event("progress.auth.oidc.linked", attributes={"provider": _provider_kind(metadata)})
            return _spa_redirect(request, cfg, ACCOUNT_PATH, link="ok")
        user = await resolve_oidc_user(cfg, identity)
    except OidcError as e:
        record_business_event(
            "progress.auth.oidc.failed", attributes={"reason": e.code, "step": "callback", "link": str(is_link)}
        )
        if is_link:
            return _spa_redirect(request, cfg, ACCOUNT_PATH, link_error=e.code)
        if e.code == "access_denied":
            return _spa_redirect(request, cfg, SPA_LOGIN_PATH, return_to=return_path)
        return _spa_redirect(request, cfg, SPA_LOGIN_PATH, error=e.code, return_to=return_path)
    handoff = await create_handoff(
        KIND_CODE, {"user_id": user.id, "return_to": return_path}, binding_hash=binding_hash, ttl=CODE_TTL
    )
    record_business_event("progress.auth.oidc.login", attributes={"provider": _provider_kind(metadata)})
    return _spa_redirect(request, cfg, SPA_CALLBACK_PATH, fragment=f"code={handoff}")


@router.post("/auth/oidc/token", response_model=TokenResponse)
@limiter.limit("30 per minute")
async def oidc_token(request: Request, response: Response, body: OidcHandoffRequest, cfg: ConfigDep) -> TokenResponse:
    """Swap the callback's one-time code for a JWT pair; only the browser that started the sign-in can."""
    payload = await consume_handoff(KIND_CODE, body.code, binding_hash=hash_binding(request.cookies.get(COOKIE_NAME)))
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="The sign-in hand-off is invalid or expired"
        )
    user = await User.filter(id=payload.get("user_id"), is_active=True).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    return issue_tokens(user, cfg).model_copy(
        update={"return_to": str(payload.get("return_to") or DEFAULT_RETURN_PATH)}
    )


@router.post("/auth/oidc/link", response_model=OidcLinkStartResponse)
@limiter.limit("10 per minute")
async def oidc_link(
    request: Request, response: Response, cfg: ConfigDep, current_user: CurrentUser
) -> OidcLinkStartResponse:
    """Permission for a signed-in user to start the account-linking round trip."""
    _configured_oidc(cfg)
    if current_user.oidc_sub is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This account is already linked")
    binding = new_token()
    ticket = await create_handoff(
        KIND_LINK, {"user_id": current_user.id}, binding_hash=hash_binding(binding), ttl=LINK_TTL
    )
    response.set_cookie(
        COOKIE_NAME,
        binding,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request, cfg),
        path=COOKIE_PATH,
    )
    return OidcLinkStartResponse(url=f"{_public_origin(request, cfg)}{START_PATH}?ticket={ticket}")


@router.delete("/auth/oidc/identity", response_model=UserResponse)
@limiter.limit("10 per minute")
async def oidc_unlink(request: Request, current_user: CurrentUser) -> UserResponse:
    """Unlink the provider identity of the signed-in account."""
    try:
        await unlink_oidc_identity(current_user)
    except OidcError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=e.message) from e
    return user_response(current_user)


@router.post("/auth/oidc/discover", response_model=OidcDiscoveryResponse)
@limiter.limit("10 per minute")
async def oidc_discover(
    request: Request, body: OidcDiscoverRequest, cfg: ConfigDep, session: SessionDep, _superuser: CurrentSuperuser
) -> OidcDiscoveryResponse:
    """The setup wizard's connection check: discovery document and key set of ``issuer_url``."""
    redirect_uri = redirect_uri_for(request, cfg)
    issuer = body.issuer_url.strip().rstrip("/")
    if not issuer:
        return OidcDiscoveryResponse(redirect_uri=redirect_uri)
    if not issuer.startswith(("http://", "https://")):
        return OidcDiscoveryResponse(
            redirect_uri=redirect_uri, error_code="discovery_invalid", error="Enter an http:// or https:// URL"
        )
    try:
        metadata = await discover(session, issuer, fresh=True)
        await fetch_jwks(session, metadata, fresh=True)
    except OidcError as e:
        return OidcDiscoveryResponse(redirect_uri=redirect_uri, error_code=e.code, error=e.message)
    return OidcDiscoveryResponse(redirect_uri=redirect_uri, provider=_provider_discovery(metadata))


async def _complete_link(payload: dict[str, object], identity: Identity) -> None:
    user = await User.filter(id=payload["link_user_id"], is_active=True).first()
    if user is None:
        raise OidcError("link_expired", "the account that started the link is no longer available")
    await link_oidc_identity(user, identity)


def _provider_discovery(metadata: ProviderMetadata) -> OidcProviderDiscovery:
    return OidcProviderDiscovery(
        name=metadata.name,
        kind=_provider_kind(metadata),
        issuer=metadata.issuer,
        authorization_endpoint=metadata.authorization_endpoint,
        token_endpoint=metadata.token_endpoint,
        userinfo_endpoint=metadata.userinfo_endpoint,
        jwks_uri=metadata.jwks_uri,
        end_session_endpoint=metadata.end_session_endpoint,
        scopes=list(metadata.scopes_supported),
        signing_algs=list(metadata.id_token_signing_algs),
        client_setup_url=metadata.client_setup_url,
    )


__all__ = ["CALLBACK_PATH", "COOKIE_NAME", "router"]
