from tortoise import fields

from progress.db.base import BaseModel
from progress.utils.timezone import now_utc

#: A sign-in round trip waiting for the identity provider to call back.
KIND_STATE = "oidc_state"
#: The tokens of a finished sign-in, waiting for the SPA to pick them up.
KIND_CODE = "oidc_code"
#: Permission for a signed-in user to start the account-linking round trip.
KIND_LINK = "oidc_link"


class AuthHandoff(BaseModel):
    """Single-use, short-lived artifact of a browser sign-in hand-off.

    Rows are keyed by the SHA-256 of the random token the browser carries
    (state, ticket or code), bound to the browser through a cookie hash, and
    deleted the first time they are presented.
    """

    id = fields.IntField(primary_key=True)
    kind = fields.CharField(max_length=16)
    token_hash = fields.CharField(max_length=64, unique=True, index=True)
    binding_hash = fields.CharField(max_length=64)
    payload = fields.JSONField(default=dict)
    expires_at = fields.DatetimeField()
    created_at = fields.DatetimeField(default=now_utc)
    updated_at = fields.DatetimeField(default=now_utc)

    class Meta:
        table = "auth_handoffs"


__all__ = ["KIND_CODE", "KIND_LINK", "KIND_STATE", "AuthHandoff"]
