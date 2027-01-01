import functools
from json import dumps, loads

from tortoise import fields, migrations
from tortoise.migrations import operations as ops
from tortoise.migrations.constraints import UniqueConstraint

from progress.utils.timezone import now_utc


class Migration(migrations.Migration):
    dependencies = [("core", "0002_add_user_model")]

    initial = False

    operations = [
        ops.CreateModel(
            name="AuthHandoff",
            fields=[
                ("id", fields.IntField(generated=True, primary_key=True, unique=True, db_index=True)),
                ("kind", fields.CharField(max_length=16)),
                ("token_hash", fields.CharField(unique=True, db_index=True, max_length=64)),
                ("binding_hash", fields.CharField(max_length=64)),
                (
                    "payload",
                    fields.JSONField(
                        default=dict, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads
                    ),
                ),
                ("expires_at", fields.DatetimeField(auto_now=False, auto_now_add=False)),
                ("created_at", fields.DatetimeField(default=now_utc, auto_now=False, auto_now_add=False)),
                ("updated_at", fields.DatetimeField(default=now_utc, auto_now=False, auto_now_add=False)),
            ],
            options={
                "table": "auth_handoffs",
                "app": "core",
                "pk_attr": "id",
                "table_description": "Single-use, short-lived artifact of a browser sign-in hand-off.",
            },
            bases=["BaseModel"],
        ),
        ops.AddField(
            model_name="User",
            name="avatar_url",
            field=fields.CharField(default="", max_length=512),
        ),
        ops.AddField(
            model_name="User",
            name="display_name",
            field=fields.CharField(default="", max_length=128),
        ),
        ops.AddField(
            model_name="User",
            name="oidc_issuer",
            field=fields.CharField(null=True, max_length=255),
        ),
        ops.AddField(
            model_name="User",
            name="oidc_sub",
            field=fields.CharField(null=True, max_length=255),
        ),
        ops.AddConstraint(
            model_name="User",
            constraint=UniqueConstraint(fields=("oidc_issuer", "oidc_sub"), name=None),
        ),
    ]
