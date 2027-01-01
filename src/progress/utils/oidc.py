"""OpenID Connect relying-party client: discovery, PKCE, code exchange, ID-token verification.

Pure protocol helpers over aiohttp and PyJWT with no project state: the routes
in ``progress.api.routes.oidc`` orchestrate the browser round trip and
``progress.runtime.auth`` maps a verified identity onto a local account.
Discovery documents and key sets are cached per issuer for the event loop, so a
provider that is down fails the sign-in that needs it instead of every render.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import secrets
from time import monotonic
from typing import Any
from urllib.parse import quote, urlencode
import weakref

import aiohttp
import jwt

OIDC_TIMEOUT = aiohttp.ClientTimeout(total=8)
DISCOVERY_TTL_SECONDS = 3600.0
POCKET_ID_DOCUMENTATION = "https://pocket-id.org/docs"
SUPPORTED_ID_TOKEN_ALGS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"})
DEFAULT_RETURN_PATH = "/reports"

_DISCOVERY_PATH = "/.well-known/openid-configuration"


class OidcError(Exception):
    """A sign-in failure carrying a stable ``code`` the SPA can render."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ProviderMetadata:
    """The discovery document fields a code flow needs."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    userinfo_endpoint: str = ""
    end_session_endpoint: str = ""
    scopes_supported: tuple[str, ...] = ()
    id_token_signing_algs: tuple[str, ...] = ()
    service_documentation: str = ""

    @property
    def is_pocket_id(self) -> bool:
        return self.service_documentation.rstrip("/") == POCKET_ID_DOCUMENTATION

    @property
    def name(self) -> str:
        return "Pocket ID" if self.is_pocket_id else "OpenID Connect"

    @property
    def client_setup_url(self) -> str:
        """Where an administrator registers Progress as a client of this provider."""
        if self.is_pocket_id:
            return f"{self.issuer}/settings/admin/clients?new"
        return self.issuer


@dataclass(frozen=True)
class Identity:
    """A verified end user as the provider asserts them."""

    issuer: str
    sub: str
    email: str = ""
    email_verified: bool = False
    name: str = ""
    preferred_username: str = ""
    picture: str = ""
    groups: tuple[str, ...] = field(default_factory=tuple)


def parse_discovery(document: dict[str, Any], issuer_url: str) -> ProviderMetadata:
    """Validate a discovery document fetched from ``issuer_url``.

    The document's ``issuer`` must equal ``issuer_url`` (OIDC Discovery §4.3) —
    a trailing slash on either side is tolerated because the two are otherwise
    the same identifier.
    """
    if not isinstance(document, dict):
        raise OidcError("discovery_invalid", "the discovery document is not a JSON object")
    required = ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri")
    missing = [key for key in required if not isinstance(document.get(key), str) or not document[key]]
    if missing:
        raise OidcError("discovery_invalid", f"the discovery document lacks {', '.join(missing)}")
    issuer = document["issuer"]
    if issuer.rstrip("/") != issuer_url.rstrip("/"):
        raise OidcError("issuer_mismatch", f"the provider at {issuer_url} identifies as {issuer}")
    algs = tuple(a for a in _string_list(document.get("id_token_signing_alg_values_supported")) if a)
    if algs and not set(algs) & SUPPORTED_ID_TOKEN_ALGS:
        raise OidcError(
            "discovery_invalid",
            f"none of the provider's signing algorithms is supported ({', '.join(algs)})",
        )
    return ProviderMetadata(
        issuer=issuer,
        authorization_endpoint=document["authorization_endpoint"],
        token_endpoint=document["token_endpoint"],
        jwks_uri=document["jwks_uri"],
        userinfo_endpoint=document.get("userinfo_endpoint") or "",
        end_session_endpoint=document.get("end_session_endpoint") or "",
        scopes_supported=tuple(_string_list(document.get("scopes_supported"))),
        id_token_signing_algs=algs,
        service_documentation=document.get("service_documentation") or "",
    )


async def discover(session: aiohttp.ClientSession, issuer_url: str, *, fresh: bool = False) -> ProviderMetadata:
    """Fetch (and cache) the discovery document of ``issuer_url``."""
    cache = _loop_cache("discovery")
    cached = cache.get(issuer_url)
    if cached and not fresh and cached[0] > monotonic():
        return cached[1]
    lock = _loop_locks().setdefault(issuer_url, asyncio.Lock())
    async with lock:
        cached = cache.get(issuer_url)
        if cached and not fresh and cached[0] > monotonic():
            return cached[1]
        document = await _request_json(
            session,
            "GET",
            f"{issuer_url}{_DISCOVERY_PATH}",
            error_code="provider_unreachable",
            invalid_code="discovery_invalid",
        )
        metadata = parse_discovery(document, issuer_url)
        cache[issuer_url] = (monotonic() + DISCOVERY_TTL_SECONDS, metadata)
        return metadata


def peek_discovery(issuer_url: str) -> ProviderMetadata | None:
    """The cached discovery document of ``issuer_url`` if one is fresh; never fetches."""
    cached = _loop_cache("discovery").get(issuer_url)
    return cached[1] if cached and cached[0] > monotonic() else None


def invalidate_discovery(issuer_url: str) -> None:
    """Drop the cached discovery document and key set of ``issuer_url``."""
    _loop_cache("discovery").pop(issuer_url, None)
    _loop_cache("jwks").pop(issuer_url, None)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def hash_binding(raw: str | None) -> str:
    """Hash of the browser-binding cookie value; ``None`` hashes to a fixed sentinel."""
    return hash_token(raw or "")


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(verifier, challenge)`` for RFC 7636 S256."""
    verifier = new_token() + new_token()
    return verifier, pkce_challenge(verifier)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def build_authorization_url(
    metadata: ProviderMetadata,
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
    scope: str,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "state": state,
        "nonce": nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{metadata.authorization_endpoint}?{urlencode(params)}"


def safe_return_path(value: str | None) -> str:
    """A same-origin path the SPA may navigate to after sign-in, or the default."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return DEFAULT_RETURN_PATH
    if any(ch in value for ch in "\r\n\t"):
        return DEFAULT_RETURN_PATH
    return value


async def exchange_code(
    session: aiohttp.ClientSession,
    metadata: ProviderMetadata,
    *,
    code: str,
    redirect_uri: str,
    client_id: str,
    client_secret: str,
    code_verifier: str,
) -> dict[str, Any]:
    """Redeem an authorization code (with PKCE) for the provider's token response."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    headers = {"Accept": "application/json"}
    if client_secret:
        credentials = f"{quote(client_id, safe='')}:{quote(client_secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()
        form.pop("client_id")
    tokens = await _request_json(
        session,
        "POST",
        metadata.token_endpoint,
        data=form,
        headers=headers,
        error_code="exchange_failed",
        invalid_code="exchange_failed",
    )
    if not isinstance(tokens.get("id_token"), str) or not isinstance(tokens.get("access_token"), str):
        raise OidcError("exchange_failed", "the token response lacks an ID token or an access token")
    return tokens


async def fetch_userinfo(
    session: aiohttp.ClientSession, metadata: ProviderMetadata, access_token: str
) -> dict[str, Any]:
    """Fetch the userinfo claims of ``access_token``; ``{}`` when the provider publishes none."""
    if not metadata.userinfo_endpoint:
        return {}
    claims = await _request_json(
        session,
        "GET",
        metadata.userinfo_endpoint,
        headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        error_code="userinfo_failed",
        invalid_code="userinfo_failed",
    )
    if not isinstance(claims, dict):
        raise OidcError("userinfo_failed", "the userinfo response is not a JSON object")
    return claims


async def verify_id_token(
    session: aiohttp.ClientSession,
    metadata: ProviderMetadata,
    token: str,
    *,
    client_id: str,
    nonce: str,
) -> dict[str, Any]:
    """Verify an ID token's signature, issuer, audience, expiry and nonce; return its claims."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as e:
        raise OidcError("id_token_invalid", "the ID token cannot be decoded") from e
    alg = header.get("alg")
    if alg not in SUPPORTED_ID_TOKEN_ALGS:
        raise OidcError("id_token_invalid", f"unsupported ID token signing algorithm {alg!r}")
    key = await _signing_key(session, metadata, header.get("kid"), alg)
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=client_id,
            issuer=metadata.issuer,
            options={"require": ["exp", "iat", "iss", "sub", "aud"]},
        )
    except jwt.PyJWTError as e:
        raise OidcError("id_token_invalid", f"the ID token failed verification: {e}") from e
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise OidcError("id_token_invalid", "the ID token has no subject")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OidcError("id_token_invalid", "the ID token was issued for another sign-in attempt")
    return claims


def build_identity(metadata: ProviderMetadata, id_token: dict[str, Any], userinfo: dict[str, Any]) -> Identity:
    """Merge ID-token and userinfo claims into one :class:`Identity` (userinfo wins)."""
    if userinfo and userinfo.get("sub") != id_token.get("sub"):
        raise OidcError("userinfo_failed", "the userinfo subject differs from the ID token")
    claims = {**id_token, **{k: v for k, v in userinfo.items() if v is not None}}

    def text(*keys: str) -> str:
        for key in keys:
            value = claims.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    given = [part for part in (text("given_name"), text("family_name")) if part]
    return Identity(
        issuer=metadata.issuer,
        sub=id_token["sub"],
        email=text("email"),
        email_verified=claims.get("email_verified") is True,
        name=text("name", "display_name") or " ".join(given),
        preferred_username=text("preferred_username"),
        picture=text("picture"),
        groups=tuple(_string_list(claims.get("groups"))),
    )


async def _signing_key(
    session: aiohttp.ClientSession,
    metadata: ProviderMetadata,
    kid: Any,
    alg: str,
) -> Any:
    keys = await fetch_jwks(session, metadata)
    key = keys.get(kid) if isinstance(kid, str) else None
    if key is None:
        keys = await fetch_jwks(session, metadata, fresh=True)
        key = keys.get(kid) if isinstance(kid, str) else None
    if key is None:
        raise OidcError("id_token_invalid", "the provider's key set has no key for the ID token")
    try:
        return jwt.PyJWK(key, algorithm=alg).key
    except (jwt.PyJWTError, ValueError, TypeError) as e:
        raise OidcError("id_token_invalid", "the provider's signing key is unusable") from e


async def fetch_jwks(
    session: aiohttp.ClientSession,
    metadata: ProviderMetadata,
    *,
    fresh: bool = False,
) -> dict[str, dict[str, Any]]:
    """The provider's signing keys by ``kid``, cached per issuer until a refresh is asked for."""
    cache = _loop_cache("jwks")
    cached = cache.get(metadata.issuer)
    if cached and not fresh and cached[0] > monotonic():
        return cached[1]
    document = await _request_json(
        session,
        "GET",
        metadata.jwks_uri,
        error_code="provider_unreachable",
        invalid_code="discovery_invalid",
    )
    raw_keys = document.get("keys") if isinstance(document, dict) else None
    keys: dict[str, dict[str, Any]] = {}
    for item in raw_keys if isinstance(raw_keys, list) else []:
        if isinstance(item, dict) and isinstance(item.get("kid"), str):
            keys[item["kid"]] = item
    if not keys:
        raise OidcError("discovery_invalid", "the provider's key set is empty")
    cache[metadata.issuer] = (monotonic() + DISCOVERY_TTL_SECONDS, keys)
    return keys


async def _request_json(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
    error_code: str,
    invalid_code: str,
) -> dict[str, Any]:
    try:
        async with session.request(method, url, headers=headers, data=data, timeout=OIDC_TIMEOUT) as response:
            status = response.status
            body = await response.read()
    except (aiohttp.ClientError, TimeoutError) as e:
        raise OidcError(error_code, f"could not reach the identity provider ({e.__class__.__name__})") from e
    if status != 200:
        detail = _error_description(body)
        raise OidcError(error_code, f"the identity provider answered {status}{f': {detail}' if detail else ''}")
    try:
        return json.loads(body)
    except ValueError as e:
        raise OidcError(invalid_code, "the identity provider returned invalid JSON") from e


def _error_description(body: bytes) -> str:
    try:
        payload = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("error_description", "error", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value[:200]
    return ""


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return value.split()
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


_LOOP_CACHES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, Any]] = weakref.WeakKeyDictionary()


def _loop_state() -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    state = _LOOP_CACHES.get(loop)
    if state is None:
        state = {"discovery": {}, "jwks": {}, "locks": {}}
        _LOOP_CACHES[loop] = state
    return state


def _loop_cache(name: str) -> dict[str, Any]:
    return _loop_state()[name]


def _loop_locks() -> dict[str, asyncio.Lock]:
    return _loop_state()["locks"]


__all__ = [
    "DEFAULT_RETURN_PATH",
    "OIDC_TIMEOUT",
    "SUPPORTED_ID_TOKEN_ALGS",
    "Identity",
    "OidcError",
    "ProviderMetadata",
    "build_authorization_url",
    "build_identity",
    "discover",
    "exchange_code",
    "fetch_jwks",
    "fetch_userinfo",
    "generate_pkce_pair",
    "hash_binding",
    "hash_token",
    "invalidate_discovery",
    "new_token",
    "parse_discovery",
    "peek_discovery",
    "pkce_challenge",
    "safe_return_path",
    "verify_id_token",
]
