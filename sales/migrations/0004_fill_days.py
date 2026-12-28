from django.db import migrations
from django.utils import timezone


def fill_days(apps, schema_editor):
    """Put everything sold so far on the day it happened."""
    models = {name: apps.get_model("sales", name) for name in
              ("Day", "Shift", "Order", "Payment", "Cancellation")}
    known = {}

    def day_on(branch_id, date):
        if (branch_id, date) not in known:
            known[branch_id, date] = models["Day"].objects.get_or_create(
                branch_id=branch_id, date=date
            )[0].pk
        return known[branch_id, date]

    def put(rows, branch_and_date):
        for row in rows.iterator():
            row.day_id = day_on(*branch_and_date(row))
            row.save(update_fields=["day"])

    put(models["Shift"].objects.all(), lambda s: (s.branch_id, timezone.localdate(s.opened_at)))
    put(models["Order"].objects.all(), lambda o: (o.branch_id, o.business_date))
    # A sale's payment is on the day of the sale, and a refund on the day it was given back.
    put(
        models["Payment"].objects.select_related("order"),
        lambda p: (
            p.order.branch_id,
            timezone.localdate(p.at) if p.amount < 0 else p.order.business_date,
        ),
    )
    put(
        models["Cancellation"].objects.select_related("order"),
        lambda c: (c.order.branch_id, timezone.localdate(c.at)),
    )


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0003_days"),
    ]

    operations = [
        migrations.RunPython(fill_days, migrations.RunPython.noop),
    ]
