import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0004_fill_days"),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="order", name="order_number_per_day"),
        migrations.RemoveField(model_name="order", name="business_date"),
        migrations.AlterField(
            model_name="order",
            name="day",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="orders",
                to="sales.day",
            ),
        ),
        migrations.AlterField(
            model_name="shift",
            name="day",
            field=models.ForeignKey(
                help_text="The day it was opened.",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="shifts",
                to="sales.day",
            ),
        ),
        migrations.AlterField(
            model_name="payment",
            name="day",
            field=models.ForeignKey(
                help_text="For money given back, the day it was given back.",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="payments",
                to="sales.day",
            ),
        ),
        migrations.AlterField(
            model_name="cancellation",
            name="day",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="cancellations",
                to="sales.day",
            ),
        ),
        migrations.AddConstraint(
            model_name="order",
            constraint=models.UniqueConstraint(
                fields=("day", "number"), name="order_number_per_day"
            ),
        ),
    ]
