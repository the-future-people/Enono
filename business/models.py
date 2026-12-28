from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Q


class Business(models.Model):
    """The eatery itself. There is exactly one row."""

    name = models.CharField(max_length=100, default="Enono")
    tin = models.CharField("TIN", max_length=20, blank=True)
    vat_registered = models.BooleanField(
        "VAT registered",
        default=True,
        help_text="When off, no tax is worked out or stored on new sales.",
    )
    prices_include_tax = models.BooleanField(
        default=True,
        help_text="On: the menu price is what the customer pays. Off: tax is added on top.",
    )

    expense_limit = models.PositiveIntegerField(
        default=10000,
        help_text="Above this, a cashier needs a manager's PIN to record an expense.",
    )

    class Meta:
        verbose_name_plural = "business"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def current(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Branch(models.Model):
    name = models.CharField(max_length=100, unique=True)
    phone = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=200, blank=True)
    table_count = models.PositiveSmallIntegerField(
        "tables",
        default=12,
        validators=[MaxValueValidator(200)],
        help_text="The till shows one button for each. 0: it doesn't ask for a table.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "branches"
        ordering = ["name"]

    def __str__(self):
        return self.name


class TaxRule(models.Model):
    """One tax or levy. To change a rate, end the old rule and add a new one."""

    name = models.CharField(max_length=40)
    rate_bp = models.PositiveIntegerField(
        "rate (hundredths of a percent)", help_text="15% is 1500, 2.5% is 250."
    )
    starts_on = models.DateField()
    ends_on = models.DateField(null=True, blank=True, help_text="Last day it applies.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-rate_bp", "id"]

    def __str__(self):
        return f"{self.name} {self.rate_bp / 100:g}%"

    def clean(self):
        if self.ends_on and self.starts_on and self.ends_on < self.starts_on:
            raise ValidationError({"ends_on": "This is before the start date."})

    @classmethod
    def on(cls, day):
        return cls.objects.filter(
            Q(ends_on__isnull=True) | Q(ends_on__gte=day), is_active=True, starts_on__lte=day
        )
