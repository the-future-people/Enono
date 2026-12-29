"""Days, orders, money and shifts.

Every amount is whole pesewas. An order carries an ID made on the till, so sending
it twice can never record it twice. Nothing is deleted: a cancelled order stays, and
the money given back is a new payment below zero.

Everything belongs to a day. Weeks, months and years are worked out from its date, because a
week can cross two months.
"""

import uuid

from django.db import models
from django.db.models import Q, Sum
from django.utils.dateformat import format as date_text

from business.models import Branch
from menu.models import MenuItem
from people.models import User


class Day(models.Model):
    """One day at one branch. It is made when the first thing happens on it."""

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="days")
    date = models.DateField()

    class Meta:
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["branch", "date"], name="one_day_per_date")]

    def __str__(self):
        return date_text(self.date, "D j M Y")


class DayClosing(models.Model):
    """The count at the end of a day. Opening the day again ends it, but keeps it."""

    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="closings")
    closed_at = models.DateTimeField()
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    counted_cash = models.PositiveBigIntegerField(help_text="Without the drawers' starting cash.")
    expected_cash = models.BigIntegerField()
    explanation = models.CharField(max_length=300, blank=True)
    totals = models.JSONField(help_text="What the sheet said when the day was closed.")
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    reopen_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["day"], condition=Q(reopened_at__isnull=True), name="one_closing_per_day"
            )
        ]

    def __str__(self):
        return f"{self.day}, closed"


class Shift(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="shifts")
    day = models.ForeignKey(
        Day, on_delete=models.PROTECT, related_name="shifts", help_text="The day it was opened."
    )
    cashier = models.ForeignKey(User, on_delete=models.PROTECT, related_name="shifts")
    opened_at = models.DateTimeField()
    opening_float = models.PositiveIntegerField()
    closed_at = models.DateTimeField(null=True, blank=True)
    counted_cash = models.PositiveIntegerField(null=True, blank=True)
    counted_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="A manager, when the cashier left without counting.",
    )
    explanation = models.CharField(max_length=300, blank=True)
    left_in_drawer = models.PositiveIntegerField(null=True, blank=True)
    handed_over = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="For the manager. Empty if it was closed before this was asked.",
    )
    received_cash = models.PositiveIntegerField(null=True, blank=True)
    received_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    received_at = models.DateTimeField(null=True, blank=True)
    needs_review = models.BooleanField(
        default=False, help_text="Too much short or over, and nobody has looked at it yet."
    )
    reviewed_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=300, blank=True)

    # Closed, with something left for a manager to do.
    UNFINISHED = Q(needs_review=True) | Q(received_at=None, handed_over__gt=0)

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
        return self.opening_float + self.taken()[Payment.Method.CASH] - self.spent()

    def spent(self):
        """Cash paid out of this drawer."""
        return self.expenses.filter(voided_at=None).aggregate(sum=Sum("amount"))["sum"] or 0


class ShiftCount(models.Model):
    """One count of a drawer. The till makes its ID, so a retry isn't a second count."""

    id = models.UUIDField(primary_key=True, editable=False)
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name="counts")
    cash = models.JSONField(help_text="How many of each note and coin.")
    total = models.PositiveIntegerField()
    expected = models.IntegerField(help_text="What should have been there at that moment.")
    by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return f"{self.total / 100:.2f}"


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
    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="orders")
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
            models.UniqueConstraint(fields=["day", "number"], name="order_number_per_day")
        ]

    def __str__(self):
        return f"Order {self.number}, {self.day}"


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
    day = models.ForeignKey(
        Day,
        on_delete=models.PROTECT,
        related_name="payments",
        help_text="For money given back, the day it was given back.",
    )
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
    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="cancellations")
    reason = models.CharField(max_length=200)
    refunded = models.PositiveBigIntegerField()
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.reason


class Expense(models.Model):
    """Money paid out. A mistake is crossed out and stops counting, but is never deleted."""

    class Kind(models.TextChoices):
        INGREDIENTS = "ingredients"
        GAS = "gas"
        TRANSPORT = "transport"
        REPAIRS = "repairs"
        STAFF = "staff"
        OTHER = "other"

    class Method(models.TextChoices):
        CASH = "cash"
        MOMO = "momo", "Mobile money"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="expenses")
    what = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind)
    amount = models.PositiveBigIntegerField()
    method = models.CharField(max_length=10, choices=Method)
    shift = models.ForeignKey(
        Shift,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="expenses",
        help_text="Whose drawer the cash came out of.",
    )
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    at = models.DateTimeField(auto_now_add=True)
    voided_at = models.DateTimeField("crossed out at", null=True, blank=True)
    voided_by = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    void_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(method="cash", shift__isnull=False)
                | Q(method="momo", shift__isnull=True),
                name="cash_expense_has_a_drawer",
            )
        ]

    def __str__(self):
        return self.what


class Comment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="comments")
    text = models.CharField(max_length=300)
    by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return self.text


class Correction(models.Model):
    """Puts right an earlier day that is closed. It counts on the day it is written."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="corrections")
    for_day = models.ForeignKey(Day, on_delete=models.PROTECT, related_name="corrected_by")
    text = models.CharField(max_length=300)
    amount = models.BigIntegerField(help_text="Below zero when money went out.")
    method = models.CharField(max_length=10, choices=Expense.Method, blank=True)
    by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]

    def __str__(self):
        return self.text
