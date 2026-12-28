"""What the till may send, and what it gets back."""

from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers

from .models import Order, Payment

MAX_AMOUNT = 100_000_000  # GH₵ 1,000,000. Anything above is a typing mistake.
# How long the kitchen is told to stop cooking an order that was cancelled.
STOP_SHOWN = timedelta(hours=2)


class Amount(serializers.IntegerField):
    def __init__(self, min_value=0, **kwargs):
        super().__init__(min_value=min_value, max_value=MAX_AMOUNT, **kwargs)


class LineInput(serializers.Serializer):
    item = serializers.IntegerField()
    optionId = serializers.IntegerField(allow_null=True)
    name = serializers.CharField(max_length=80)
    option = serializers.CharField(max_length=60, allow_blank=True)
    unitPrice = Amount()
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class PaymentInput(serializers.Serializer):
    method = serializers.ChoiceField(Payment.Method.choices)
    amount = Amount(min_value=1)
    given = Amount(allow_null=True, default=None)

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
    name = serializers.CharField(max_length=80, allow_blank=True)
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


class OpenShiftInput(serializers.Serializer):
    id = serializers.UUIDField()
    openingFloat = Amount()


class CloseShiftInput(serializers.Serializer):
    countedCash = Amount()


class ExplanationInput(serializers.Serializer):
    explanation = serializers.CharField(max_length=300)


def stopped_at(order):
    """Where a cancelled order was in the kitchen, while cooks still need to know."""
    if order.status != Order.Status.CANCELLED:
        return ""
    if order.cancellation.at < timezone.now() - STOP_SHOWN:
        return ""
    before = [event.status for event in order.events.all() if event.status != order.status]
    return before[-1] if before and before[-1] != Order.Status.NEW else ""


def order_json(order, with_money):
    data = {
        "id": str(order.pk),
        "number": order.number,
        "channel": order.channel,
        "service": order.service,
        "status": order.status,
        "stoppedAt": stopped_at(order),
        "name": order.name,
        "note": order.note,
        "placedAt": order.placed_at,
        "lines": [
            {
                "name": line.name,
                "option": line.option,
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
    cancellation = getattr(order, "cancellation", None)
    return data | {
        "total": order.total,
        "taxes": [{"name": tax["name"], "amount": tax["amount"]} for tax in order.taxes],
        "payments": [
            {"method": payment.method, "amount": payment.amount, "given": payment.given}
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
