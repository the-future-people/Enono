from datetime import date

from django.db import migrations


def add_starting_data(apps, schema_editor):
    apps.get_model("business", "Branch").objects.create(name="Main branch")

    TaxRule = apps.get_model("business", "TaxRule")
    start = date(2026, 1, 1)
    for name, rate_bp, is_active in [
        ("VAT", 1500, True),
        ("NHIL", 250, True),
        ("GETFund", 250, True),
        # Off until the owner confirms the eatery is licensed by the Ghana Tourism Authority.
        ("Tourism levy", 100, False),
    ]:
        TaxRule.objects.create(name=name, rate_bp=rate_bp, starts_on=start, is_active=is_active)


class Migration(migrations.Migration):
    dependencies = [("business", "0001_initial")]

    operations = [migrations.RunPython(add_starting_data, migrations.RunPython.noop)]
