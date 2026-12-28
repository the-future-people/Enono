from django.db import migrations


def make_superusers_owners(apps, schema_editor):
    """Accounts made with createsuperuser before there were roles belong to the owner."""
    branch = apps.get_model("business", "Branch").objects.order_by("pk").first()
    apps.get_model("people", "User").objects.filter(is_superuser=True).update(
        role="owner", branch=branch
    )


class Migration(migrations.Migration):
    dependencies = [
        ("people", "0002_roles_and_sign_in"),
        ("business", "0002_starting_data"),
    ]

    operations = [migrations.RunPython(make_superusers_owners, migrations.RunPython.noop)]
