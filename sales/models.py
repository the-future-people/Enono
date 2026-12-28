"""Orders, money and shifts.

Every amount is whole pesewas. An order carries an ID made on the till, so sending
it twice can never record it twice. Nothing is deleted: a cancelled order stays, and
the money given back is a new payment below zero.
"""

import uuid

from django.db import models
from django.db.models import Q, Sum
from django.utils.dateformat import format as date_text

from business.models import Branch
from menu.models import MenuItem
from people.models import User


class Shift(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="shifts")
    cashier = models.ForeignKey(User, on_delete=models.PROTECT, related_name="shifts")
    opened_at = models.DateTimeField()
    opening_float = models.PositiveIntegerField()
    closed_at = models.DateTimeField(null=True, blank=True)
    counted_cash = models.PositiveIntegerField(null=True, blank=True)
    explanation = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-opened_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cashier"],
                condition=Q(closed_at__isnull=True),
                name="one_open_shift_per_cashier",
            ),
        ]

    def __str__(self):
        return f"{self.cashier}, {date_text(self.opened_at, 'j M Y, g:i A')}"

    def taken(self):
        """Money kept per method, worked out from the payments so a late sale still counts."""
        sums = self.payments.order_by().values("method").annotate(sum=Sum("amount"))
        return dict.fromkeys(Payment.Method.values, 0) | {row["method"]: row["sum"] for row in sums}

    def expected_cash(self):
        return self.opening_float + self.taken()[Payment.Method.CASH]


class Order(models.Model):
    class Channel(models.TextChoices):
        COUNTER = "counter"
        WEBSITE = "website"
        WHATSAPP = "whatsapp", "WhatsApp"

    class Service(models.TextChoices):
        EAT_IN = "eat_in"
        TAKEAWAY = "takeaway"

    class Status(models.TextChoices):
        NEW = "new"
        ACCEPTED = "accepted"
        PREPARING = "preparing"
        READY = "ready"
        COMPLETED = "completed"
        CANCELLED = "cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="orders")
    business_date = models.DateField()
    number = models.PositiveIntegerField(help_text="Starts at 1 each day.")
    channel = models.CharField(max_length=10, choices=Channel, default=Channel.COUNTER)
    service = models.CharField(max_length=10, choices=Service)
    status = models.CharField(max_length=10, choices=Status, default=Status.NEW)
    shift = models.ForeignKey(
        Shift, on_delete=models.PROTECT, null=True, blank=True, related_name="orders"
    )
    cashier = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="orders"
    )
    table = models.CharField(max_length=20, blank=True)
    name = models.CharField(
        max_length=80,
        blank=True,
        help_text="The customer. Orders from before there was a table field may have it here.",
    )
    phone = models.CharField(max_length=20, blank=True)
    note = models.CharField(max_length=200, blank=True)

    net = models.PositiveBigIntegerField()
    taxes = models.JSONField(default=list, help_text="Name, rate and amount when it was sold.")
    total = models.PositiveBigIntegerField()

    placed_at = models.DateTimeField(help_text="When it was sold, by the till's clock.")
    received_at = models.DateTimeField(auto_now_add=True)
    review = models.CharField(
        max_length=300, blank=True, help_text="Why a manager should look at this sale."
    )

    class Meta:
        ordering = ["-placed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "business_date", "number"], name="order_number_per_day"
            )
        ]

    def __str__(self):
        return f"Order {self.number}, {self.business_date:%d %b %Y}"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="lines")
    item = models.ForeignKey(MenuItem, on_delete=models.PROTECT, null=True, blank=True)
    # Copied from the menu when sold, so later changes there leave old sales alone.
    name = models.CharField(max_length=80)
    option = models.CharField(max_length=60, blank=True)
    extras = models.JSONField(default=list, blank=True, help_text="Name and price of each.")
    unit_price = models.PositiveIntegerField(help_text="With the option and extras.")
    quantity = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.quantity} × {self.name}"


class OrderEvent(models.Model):
    """Each step an order went through, and who moved it."""

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="events")
    status = models.CharField(max_length=10, choices=Order.Status)
    by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.status


class Payment(models.Model):
    """Money in, or given back when the amount is below zero."""

    class Method(models.TextChoices):
        CASH = "cash"
        MOMO = "momo", "Mobile money"
        CARD = "card"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    shift = models.ForeignKey(
        Shift, on_delete=models.PROTECT, null=True, blank=True, related_name="payments"
    )
    method = models.CharField(max_length=10, choices=Method)
    amount = models.BigIntegerField()
    given = models.PositiveBigIntegerField(
        null=True, blank=True, help_text="Cash handed over, before change."
    )
    reference = models.CharField(
        "transaction ID",
        max_length=40,
        blank=True,
        db_index=True,
        help_text="From the mobile money message.",
    )
    needs_reference = models.BooleanField(
        "transaction ID missing", default=False, help_text="Sold before the message came."
    )
    taken_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="+")
    approved_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Let it through without a transaction ID, or with one used before.",
    )
    at = models.DateTimeField()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.method} {self.amount / 100:.2f}"


class Cancellation(models.Model):
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="cancellation")
    reason = models.CharField(max_length=200)
    refunded = models.PositiveBigIntegerField()
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.reason
