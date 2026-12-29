"""What the till may send, and what it gets back."""

from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers

from .drawers import PIECES
from .models import Order, Payment

MAX_AMOUNT = 100_000_000  # GH₵ 1,000,000. Anything above is a typing mistake.
# How long the kitchen is told to stop cooking an order that was cancelled.
STOP_SHOWN = timedelta(hours=2)


class Amount(serializers.IntegerField):
    def __init__(self, min_value=0, **kwargs):
        super().__init__(min_value=min_value, max_value=MAX_AMOUNT, **kwargs)


class ExtraInput(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField(max_length=40)
    price = Amount()


class LineInput(serializers.Serializer):
    item = serializers.IntegerField()
    optionId = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(max_length=80)
    option = serializers.CharField(max_length=60, allow_blank=True)
    # A till that hasn't been updated yet sends none of the fields with a default.
    extras = ExtraInput(many=True, default=list)
    unitPrice = Amount()
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class PaymentInput(serializers.Serializer):
    method = serializers.ChoiceField(Payment.Method.choices)
    amount = Amount(min_value=1)
    given = Amount(allow_null=True, default=None)
    # None: from a till that doesn't ask for it yet. Empty: it was asked for and left out.
    reference = serializers.CharField(
        max_length=40, allow_blank=True, allow_null=True, default=None
    )
    approval = serializers.CharField(max_length=400, allow_blank=True, default="")

    def validate(self, data):
        if data["given"] is not None and data["given"] < data["amount"]:
            raise serializers.ValidationError("The cash given is less than the payment.")
        return data


class OrderInput(serializers.Serializer):
    id = serializers.UUIDField()
    shift = serializers.UUIDField()
    number = serializers.IntegerField(min_value=1, max_value=99_999)
    # Whether staff have already seen that number, and may have printed it.
    numberShown = serializers.BooleanField(default=False)
    service = serializers.ChoiceField(Order.Service.choices)
    table = serializers.CharField(max_length=20, allow_blank=True, default="")
    name = serializers.CharField(max_length=80, allow_blank=True)
    phone = serializers.CharField(max_length=20, allow_blank=True, default="")
    note = serializers.CharField(max_length=200, allow_blank=True)
    lines = LineInput(many=True, allow_empty=False)
    total = Amount()
    placedAt = serializers.DateTimeField()
    payments = PaymentInput(many=True)


class StatusInput(serializers.Serializer):
    status = serializers.ChoiceField(
        [Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.COMPLETED]
    )
    # Undoing the last step, rather than doing the next one.
    back = serializers.BooleanField(default=False)


class CancelInput(serializers.Serializer):
    reason = serializers.CharField(max_length=200)
    approver = serializers.IntegerField(allow_null=True, default=None)
    pin = serializers.CharField(max_length=20, allow_blank=True, default="")


class ReferenceInput(serializers.Serializer):
    reference = serializers.RegexField(
        r"^[A-Z0-9]{6,20}$",
        error_messages={"invalid": "A transaction ID has 6 to 20 letters and numbers."},
    )


class ApprovalInput(serializers.Serializer):
    order = serializers.UUIDField()
    approver = serializers.IntegerField(allow_null=True, default=None)
    pin = serializers.CharField(max_length=20, allow_blank=True, default="")


class OpenShiftInput(serializers.Serializer):
    id = serializers.UUIDField()
    openingFloat = Amount()


class CountInput(serializers.Serializer):
    id = serializers.UUIDField()
    # How many of each note and coin, such as {"note-2000": 3}.
    cash = serializers.DictField(child=serializers.IntegerField(min_value=0, max_value=9_999))

    def validate_cash(self, cash):
        if cash.keys() - PIECES.keys():
            raise serializers.ValidationError("There is no such note or coin.")
        return cash


class CloseShiftInput(serializers.Serializer):
    explanation = serializers.CharField(max_length=300, allow_blank=True, default="")


class ReceiveInput(serializers.Serializer):
    amount = Amount()


class ReviewInput(serializers.Serializer):
    note = serializers.CharField(max_length=300, allow_blank=True, default="")


def stopped_at(order):
    """Where a cancelled order was in the kitchen, while cooks still need to know."""
    if order.status != Order.Status.CANCELLED:
        return ""
    if order.cancellation.at < timezone.now() - STOP_SHOWN:
        return ""
    before = [event.status for event in order.events.all() if event.status != order.status]
    return before[-1] if before and before[-1] != Order.Status.NEW else ""


def collected_at(order):
    """When the customer got it. The last time counts, if it was put back in between."""
    if order.status != Order.Status.COMPLETED:
        return ""
    return [event.at for event in order.events.all() if event.status == order.status][-1]


def order_json(order, with_money):
    data = {
        "id": str(order.pk),
        "number": order.number,
        "channel": order.channel,
        "service": order.service,
        "status": order.status,
        "stoppedAt": stopped_at(order),
        "collectedAt": collected_at(order),
        "table": order.table,
        "name": order.name,
        "note": order.note,
        "placedAt": order.placed_at,
        "lines": [
            {
                "name": line.name,
                "option": line.option,
                "extras": [extra["name"] for extra in line.extras],
                "quantity": line.quantity,
                "picture": line.item.picture if line.item else "",
            }
            for line in order.lines.all()
        ],
    }
    if not with_money:
        return data
    for line_data, line in zip(data["lines"], order.lines.all(), strict=True):
        line_data["total"] = line.unit_price * line.quantity
        line_data["extrasTotal"] = line.quantity * sum(e["price"] for e in line.extras)
    cancellation = getattr(order, "cancellation", None)
    return data | {
        "phone": order.phone,
        "total": order.total,
        "taxes": [{"name": tax["name"], "amount": tax["amount"]} for tax in order.taxes],
        "payments": [
            {
                "method": payment.method,
                "amount": payment.amount,
                "given": payment.given,
                "reference": payment.reference,
                "needsReference": payment.needs_reference,
                "approvedBy": payment.approved_by.display_name if payment.approved_by else "",
            }
            for payment in order.payments.all()
        ],
        "review": order.review,
        "cancellation": cancellation
        and {
            "reason": cancellation.reason,
            "refunded": cancellation.refunded,
            "approvedBy": cancellation.approved_by.display_name,
        },
    }
