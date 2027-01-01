from tortoise import fields

from progress.db.base import BaseModel
from progress.utils.timezone import now_utc


class User(BaseModel):
    id = fields.IntField(primary_key=True)
    username = fields.CharField(max_length=64, unique=True, index=True)
    email = fields.CharField(max_length=255, default="")
    hashed_password = fields.CharField(max_length=255)
    is_active = fields.BooleanField(default=True)
    is_superuser = fields.BooleanField(default=False)
    display_name = fields.CharField(max_length=128, default="")
    avatar_url = fields.CharField(max_length=512, default="")
    oidc_issuer = fields.CharField(max_length=255, null=True)
    oidc_sub = fields.CharField(max_length=255, null=True)
    created_at = fields.DatetimeField(default=now_utc)
    updated_at = fields.DatetimeField(default=now_utc)

    class Meta:
        table = "users"
        unique_together = (("oidc_issuer", "oidc_sub"),)


__all__ = ["User"]
