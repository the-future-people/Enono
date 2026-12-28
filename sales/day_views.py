from datetime import date as Date

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from people.auth import CanSell

from . import days
from .models import Day, Expense, Order
from .serializers import MAX_AMOUNT, Amount
from .views import read

LONGEST = 366


class DateConverter:
    """A date in an address, such as 2026-12-28."""

    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value):
        return Date.fromisoformat(value)

    def to_url(self, value):
        return value.isoformat()


class RunsTheDay(CanSell):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        self.message = "Only a manager or the owner can do this."
        return request.user.is_manager


class ExpenseInput(serializers.Serializer):
    id = serializers.UUIDField()
    what = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(Expense.Kind.choices)
    amount = Amount(min_value=1)
    method = serializers.ChoiceField(Expense.Method.choices)
    shift = serializers.UUIDField(allow_null=True, default=None)
    approver = serializers.IntegerField(allow_null=True, default=None)
    pin = serializers.CharField(max_length=20, allow_blank=True, default="")


class CommentInput(serializers.Serializer):
    id = serializers.UUIDField()
    text = serializers.CharField(max_length=300)


class CorrectionInput(serializers.Serializer):
    id = serializers.UUIDField()
    text = serializers.CharField(max_length=300)
    amount = Amount(min_value=-MAX_AMOUNT)
    method = serializers.ChoiceField(Expense.Method.choices)


class CloseInput(serializers.Serializer):
    counted = Amount()
    # What the sheet showed, in case a sale arrived in between.
    expected = serializers.IntegerField()
    explanation = serializers.CharField(max_length=300, allow_blank=True, default="")


class ReasonInput(serializers.Serializer):
    reason = serializers.CharField(max_length=300)


class RangeInput(serializers.Serializer):
    first = serializers.DateField()
    last = serializers.DateField()

    def validate(self, data):
        if not 0 <= (data["last"] - data["first"]).days < LONGEST:
            raise serializers.ValidationError("Ask for a year at most.")
        return data


def state_of(date, day, closing):
    if closing:
        return "closed"
    if not day:
        return "not_open"
    return "open" if date == timezone.localdate() else "unclosed"


def name_of(person):
    return person.display_name if person else ""


def expense_json(expense):
    return {
        "id": str(expense.pk),
        "what": expense.what,
        "kind": expense.kind,
        "amount": expense.amount,
        "method": expense.method,
        "drawer": expense.shift.cashier.display_name if expense.shift else "",
        "by": expense.added_by.display_name,
        "at": expense.at,
        "approvedBy": name_of(expense.approved_by),
        "mistake": {"by": expense.voided_by.display_name, "why": expense.void_reason}
        if expense.voided_at
        else None,
    }


def comment_json(comment):
    return {
        "id": str(comment.pk),
        "text": comment.text,
        "by": comment.by.display_name,
        "at": comment.at,
    }


def correction_json(correction):
    return {
        "id": str(correction.pk),
        "forDay": correction.for_day.date,
        "writtenOn": correction.day.date,
        "text": correction.text,
        "amount": correction.amount,
        "method": correction.method,
        "by": correction.by.display_name,
        "at": correction.at,
    }


def shift_json(shift):
    return {
        "id": str(shift.pk),
        "name": shift.cashier.display_name,
        "openedAt": shift.opened_at,
        "openingFloat": shift.opening_float,
        "closed": shift.closed_at
        and {
            "at": shift.closed_at,
            "by": (shift.counted_by or shift.cashier).display_name,
            "counted": shift.counted_cash,
            "expected": shift.expected_cash(),
            "why": shift.explanation,
        },
    }


def refund_json(payment):
    return {
        "id": payment.pk,
        "order": payment.order.number,
        "soldOn": payment.order.day.date,
        "amount": -payment.amount,
        "method": payment.method,
        "reason": payment.order.cancellation.reason,
        "by": name_of(payment.taken_by),
        "at": payment.at,
    }


def sheet_json(user, date):
    day = Day.objects.filter(branch=user.branch_id, date=date).first()
    closing = day and days.closing_of(day)
    data = {"date": date, "state": state_of(date, day, closing), "expenses": [], "comments": []}
    expenses, comments = [], []
    if day:
        expenses = day.expenses.select_related(
            "shift__cashier", "added_by", "approved_by", "voided_by"
        )
        comments = day.comments.select_related("by")
    if not user.is_manager:
        # A cashier sees their own notes, and nothing that gives away the count.
        if day:
            expenses = expenses.filter(Q(added_by=user) | Q(shift__cashier=user))
            comments = comments.filter(by=user)
        return data | {
            "expenses": [expense_json(expense) for expense in expenses],
            "comments": [comment_json(comment) for comment in comments],
        }

    key = day.pk if day else None
    totals = days.add_up([key])[key]
    data |= {
        "expenses": [expense_json(expense) for expense in expenses],
        "comments": [comment_json(comment) for comment in comments],
        "totals": totals,
        "cashLeft": days.cash_left(totals),
        "orders": {"total": 0, "collected": 0, "waiting": 0, "cancelled": 0, "withoutId": 0},
        "refunds": [],
        "corrections": [],
        "correctedBy": [],
        "shifts": [],
        "late": [],
        "close": None,
        "reopened": [],
    }
    if not day:
        return data
    done, cancelled = Q(status=Order.Status.COMPLETED), Q(status=Order.Status.CANCELLED)
    data["orders"] = day.orders.aggregate(
        total=Count("pk"),
        collected=Count("pk", filter=done),
        waiting=Count("pk", filter=~done & ~cancelled),
        cancelled=Count("pk", filter=cancelled),
    ) | {
        "withoutId": day.orders.exclude(cancelled)
        .filter(payments__needs_reference=True)
        .distinct()
        .count()
    }
    refunds = day.payments.filter(amount__lt=0).order_by("at", "id")
    data["refunds"] = [
        refund_json(payment)
        for payment in refunds.select_related("order__day", "order__cancellation", "taken_by")
    ]
    for name, found in (("corrections", day.corrections), ("correctedBy", day.corrected_by)):
        rows = found.select_related("day", "for_day", "by")
        data[name] = [correction_json(correction) for correction in rows]
    shifts = day.shifts.select_related("cashier", "counted_by").order_by("opened_at")
    data["shifts"] = [shift_json(shift) for shift in shifts]
    if closing:
        data["close"] = {
            "at": closing.closed_at,
            "by": closing.closed_by.display_name,
            "counted": closing.counted_cash,
            "expected": closing.expected_cash,
            "why": closing.explanation,
        }
        data["late"] = [
            {"order": order.number, "amount": order.total, "at": order.received_at}
            for order in day.orders.filter(received_at__gt=closing.closed_at).order_by("number")
        ]
    data["reopened"] = [
        {"at": old.reopened_at, "by": name_of(old.reopened_by), "why": old.reopen_reason}
        for old in day.closings.exclude(reopened_at=None).select_related("reopened_by")
    ]
    return data


@api_view(["GET"])
@permission_classes([CanSell])
def sheet(request, date):
    if not request.user.is_manager and date != timezone.localdate():
        raise PermissionDenied("Only a manager can see an earlier day.")
    return Response(sheet_json(request.user, date))


@api_view(["GET"])
@permission_classes([RunsTheDay])
def totals(request):
    """Every day in a range that something happened on. The screens group them."""
    data = RangeInput(data=request.query_params)
    data.is_valid(raise_exception=True)
    between = (data.validated_data["first"], data.validated_data["last"])
    found = Day.objects.filter(branch=request.user.branch_id, date__range=between)
    found = found.annotate(is_closed=days.CLOSED).order_by("date")
    sums = days.add_up(found.values("pk"))
    return Response(
        [
            {"date": day.date, "state": state_of(day.date, day, day.is_closed), **sums[day.pk]}
            for day in found
        ]
    )


@api_view(["POST"])
@permission_classes([CanSell])
def add_expense(request, date):
    days.add_expense(request.user, date, read(ExpenseInput, request))
    return Response(sheet_json(request.user, date))


@api_view(["POST"])
@permission_classes([RunsTheDay])
def void_expense(request, pk):
    day = days.void_expense(request.user, pk, read(ReasonInput, request)["reason"])
    return Response(sheet_json(request.user, day.date))


@api_view(["POST"])
@permission_classes([CanSell])
def add_comment(request, date):
    days.add_comment(request.user, date, read(CommentInput, request))
    return Response(sheet_json(request.user, date))


@api_view(["POST"])
@permission_classes([RunsTheDay])
def add_correction(request, date):
    days.add_correction(request.user, date, read(CorrectionInput, request))
    return Response(sheet_json(request.user, date))


@api_view(["POST"])
@permission_classes([RunsTheDay])
def close(request, date):
    if date > timezone.localdate():
        raise ValidationError("That day hasn't come yet.")
    days.close_day(request.user, date, read(CloseInput, request))
    return Response(sheet_json(request.user, date))


@api_view(["POST"])
@permission_classes([RunsTheDay])
def reopen(request, date):
    days.reopen_day(request.user, date, read(ReasonInput, request)["reason"])
    return Response(sheet_json(request.user, date))
