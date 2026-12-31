from tortoise import migrations
from tortoise.indexes import Index
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("core", "0002_add_user_model")]

    initial = False

    operations = [
        ops.AddIndex(
            model_name="Report",
            index=Index(fields=["repo_id", "created_at"]),
        ),
        ops.AddIndex(
            model_name="Report",
            index=Index(fields=["created_at"]),
        ),
    ]
