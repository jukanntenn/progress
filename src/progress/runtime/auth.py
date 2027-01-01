"""Auth entry + bootstrap: JWT secret + initial superuser (PRFC phase 1/3).

``bootstrap_auth`` moved here from ``progress.api.auth_bootstrap`` — it has
no FastAPI dependency (db + config + security only), and the runtime layer
must not import the api layer (import-linter contract 3). It mutates the
merged config in place (generating and persisting a secret when empty), so
the webserver entry injects the ``authReady`` marker this module's entry
provides — the one ordering an in-place mutation cannot express through
``config`` alone. Sunk into the base tree (cron-only deployments bootstrap
on first run too).

The single sign-in half maps an identity an OpenID Connect provider verified
(:class:`progress.utils.oidc.Identity`) onto a local account, and stores the
single-use hand-offs a browser sign-in round trip needs (:class:`AuthHandoff`).
"""

from __future__ import annotations

from datetime import timedelta
import hmac
import logging
import re
import secrets

from pydantic import BaseModel, SecretStr
from tortoise.exceptions import IntegrityError

from progress.config.root import CoreConfig
from progress.db import _dump_plaintext, get_config, set_config
from progress.db.models import AuthHandoff, User
from progress.errors import ConfigException
from progress.kernel import Definition, Entry
from progress.utils.oidc import Identity, OidcError, hash_token, new_token
from progress.utils.security import hash_password
from progress.utils.timezone import now_utc

logger = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
CODE_TTL = timedelta(seconds=60)
LINK_TTL = timedelta(minutes=5)

_USERNAME_PATTERN = re.compile(r"[^A-Za-z0-9._-]")


class AuthReady(Definition):
    service_name = "authReady"


def make_auth_entry() -> Entry:
    async def _apply(ctx, config) -> None:
        cfg = ctx.config
        await bootstrap_auth(cfg)
        ctx.provide(AuthReady, True)

    return Entry(id="auth", plugin=_apply, inject=["config"])


async def bootstrap_auth(cfg: CoreConfig) -> CoreConfig:
    """Ensure a JWT secret exists and seed the initial admin if needed.

    Returns the (possibly updated) config so the caller can store it back on
    ``app.state.cfg``. Safe to call on every startup — both steps are no-ops
    once the secret + admin exist.
    """
    cfg = await _ensure_secret_key(cfg)
    if cfg.auth.enabled:
        await _ensure_admin_user(cfg)
    return cfg


async def _ensure_secret_key(cfg: CoreConfig) -> CoreConfig:
    """Generate + persist a secret key if none is configured."""
    if cfg.auth.secret_key.get_secret_value():
        return cfg
    generated = secrets.token_urlsafe(32)
    logger.warning("auth.secret_key was empty; generated a random key and persisted it to the DB config")
    cfg.auth.secret_key = SecretStr(generated)
    await _persist_core_field(cfg, "auth", cfg.auth)
    return cfg


async def _ensure_admin_user(cfg: CoreConfig) -> None:
    """Create the initial superuser when the users table is empty."""
    if await User.all().count() > 0:
        return
    username = cfg.auth.initial_admin_username or "admin"
    password = cfg.auth.initial_admin_password.get_secret_value()
    generated = False
    if not password:
        password = secrets.token_urlsafe(16)
        generated = True
    await User.create(
        username=username,
        hashed_password=hash_password(password),
        is_active=True,
        is_superuser=True,
    )
    if generated:
        logger.warning(
            "created initial admin user %r with a randomly generated password: %s",
            username,
            password,
        )
        logger.warning(
            "this password is shown only once; change it via the API or "
            "`progress users reset-password` after first login"
        )
    else:
        logger.info("created initial admin user %r from configured credentials", username)


async def _persist_core_field(cfg: CoreConfig, field: str, sub_model: BaseModel) -> None:
    """Merge a sub-config's new value (plaintext) back into the DB core section."""
    raw = await get_config("core")
    if not isinstance(raw, dict):
        raw = {}
    raw[field] = _dump_plaintext(sub_model)
    await set_config("core", raw)


async def guard_sign_in_lockout(cfg: CoreConfig) -> None:
    """Refuse a core config that would leave no way into the Web UI.

    Password sign-in can only be turned off while single sign-on is fully
    configured and an active superuser already holds a provider identity.
    """
    oidc = cfg.auth.oidc
    if not cfg.auth.enabled or oidc.allow_password_login:
        return
    if not (oidc.enabled and oidc.issuer_url and oidc.client_id):
        raise _lockout_refusal("password sign-in cannot be disabled until single sign-on is configured")
    linked = await User.filter(is_superuser=True, is_active=True, oidc_sub__not_isnull=True).exists()
    if not linked:
        raise _lockout_refusal(
            "no superuser can sign in with single sign-on yet; link your account from the Account settings page first"
        )


def _lockout_refusal(message: str) -> ConfigException:
    return ConfigException(f"invalid config for section 'core':\n  - auth.oidc.allow_password_login: {message}")


async def create_handoff(kind: str, payload: dict[str, object], *, binding_hash: str, ttl: timedelta) -> str:
    """Store a single-use hand-off bound to one browser; return the token that redeems it."""
    await AuthHandoff.filter(expires_at__lte=now_utc()).delete()
    raw = new_token()
    await AuthHandoff.create(
        kind=kind,
        token_hash=hash_token(raw),
        binding_hash=binding_hash,
        payload=payload,
        expires_at=now_utc() + ttl,
    )
    return raw


async def consume_handoff(kind: str, raw: str, *, binding_hash: str) -> dict[str, object] | None:
    """Return the payload of a live hand-off presented by its own browser, and delete it."""
    row = await AuthHandoff.filter(kind=kind, token_hash=hash_token(raw)).first()
    if row is None:
        return None
    await row.delete()
    payload = row.payload if isinstance(row.payload, dict) else None
    expired = row.expires_at <= now_utc()
    foreign = not hmac.compare_digest(row.binding_hash, binding_hash)
    if payload is None or expired or foreign:
        return None
    return payload


async def resolve_oidc_user(cfg: CoreConfig, identity: Identity) -> User:
    """Map a verified provider identity to an active local account.

    The identity is the ``(issuer, sub)`` pair. A first sign-in may adopt an
    existing account holding the same verified email (``link_by_email``) or
    provision a new one (``auto_provision``); an account bound to another
    identity is never re-bound.
    """
    settings = cfg.auth.oidc
    user = await User.filter(oidc_issuer=identity.issuer, oidc_sub=identity.sub).first()
    if user is None and settings.link_by_email and identity.email_verified and identity.email:
        user = await _adopt_by_email(identity)
    if user is None:
        if not settings.auto_provision:
            raise OidcError(
                "sign_in_refused",
                "no account is linked to this identity and automatic account creation is off",
            )
        user = await _provision_user(identity)
    if not user.is_active:
        raise OidcError("account_disabled", "this account has been deactivated")
    if user.oidc_sub is None:
        await _bind_identity(user, identity)
    await _sync_profile(user, identity, settings.superuser_groups)
    return user


async def link_oidc_identity(user: User, identity: Identity) -> None:
    """Bind ``identity`` to the signed-in ``user`` unless another account holds it."""
    holder = await User.filter(oidc_issuer=identity.issuer, oidc_sub=identity.sub).exclude(id=user.id).first()
    if holder is not None:
        raise OidcError("identity_in_use", "this provider identity is already linked to another account")
    await _bind_identity(user, identity)
    await _sync_profile(user, identity, ())


async def unlink_oidc_identity(user: User) -> None:
    """Drop the provider identity of ``user``; an account needs a password to fall back on."""
    if not user.hashed_password:
        raise OidcError("password_required", "set a password before unlinking the provider identity")
    user.oidc_issuer = None
    user.oidc_sub = None
    await user.save(update_fields=["oidc_issuer", "oidc_sub"])


async def _adopt_by_email(identity: Identity) -> User | None:
    matches = await User.filter(email__iexact=identity.email, oidc_sub__isnull=True)
    if len(matches) > 1:
        raise OidcError(
            "sign_in_refused",
            "several local accounts hold this email; link the account from the Account settings page instead",
        )
    return matches[0] if matches else None


async def _bind_identity(user: User, identity: Identity) -> None:
    user.oidc_issuer = identity.issuer
    user.oidc_sub = identity.sub
    await user.save(update_fields=["oidc_issuer", "oidc_sub"])


async def _sync_profile(user: User, identity: Identity, superuser_groups: list[str] | tuple[str, ...]) -> None:
    changes: list[str] = []
    if identity.name and identity.name != user.display_name:
        user.display_name = identity.name[:128]
        changes.append("display_name")
    if identity.picture and identity.picture != user.avatar_url:
        user.avatar_url = identity.picture[:512]
        changes.append("avatar_url")
    email_taken = await User.filter(email__iexact=identity.email).exclude(id=user.id).exists()
    if identity.email and identity.email.lower() != user.email.lower() and not email_taken:
        user.email = identity.email[:255]
        changes.append("email")
    if superuser_groups:
        is_superuser = bool(set(identity.groups) & set(superuser_groups))
        if is_superuser != user.is_superuser:
            user.is_superuser = is_superuser
            changes.append("is_superuser")
    if changes:
        await user.save(update_fields=changes)


async def _provision_user(identity: Identity) -> User:
    username = await _available_username(_derive_username(identity))
    try:
        return await User.create(
            username=username,
            email=identity.email[:255],
            hashed_password="",
            is_active=True,
            is_superuser=False,
            display_name=identity.name[:128],
            avatar_url=identity.picture[:512],
            oidc_issuer=identity.issuer,
            oidc_sub=identity.sub,
        )
    except IntegrityError:
        existing = await User.filter(oidc_issuer=identity.issuer, oidc_sub=identity.sub).first()
        if existing is not None:
            return existing
        raise OidcError("sign_in_refused", "could not allocate a username for this identity") from None


def _derive_username(identity: Identity) -> str:
    base = identity.preferred_username or identity.email.partition("@")[0] or f"user-{identity.sub[:8]}"
    cleaned = _USERNAME_PATTERN.sub("-", base).strip(".")[:64]
    return cleaned or f"user-{identity.sub[:8]}"


async def _available_username(base: str) -> str:
    if not await User.filter(username=base).exists():
        return base
    for suffix in range(2, 100):
        candidate = f"{base[: 64 - len(str(suffix)) - 1]}-{suffix}"
        if not await User.filter(username=candidate).exists():
            return candidate
    raise OidcError("sign_in_refused", "could not allocate a username for this identity")


__all__ = [
    "bootstrap_auth",
    "consume_handoff",
    "create_handoff",
    "guard_sign_in_lockout",
    "link_oidc_identity",
    "resolve_oidc_user",
    "unlink_oidc_identity",
]
