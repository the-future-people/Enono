"""The rules for a day: what it adds up to, closing it, and putting a closed one right."""

from collections import defaultdict

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from business.models import Business
from people.auth import approver_for

from . import drawers
from .models import Comment, Correction, Day, DayClosing, Expense, Payment, Shift

TODAY_CLOSED = "Today is closed. A manager can open it again."
NOT_OPEN = "Today isn't open yet. It opens with the first shift."

CLOSED = Exists(DayClosing.objects.filter(day=OuterRef("pk"), reopened_at=None))


def day_on(branch, date):
    return Day.objects.get_or_create(branch=branch, date=date)[0]


def _lock(day):
    """Hold a day, so it can't be closed halfway through a change."""
    return Day.objects.select_for_update().get(pk=day.pk)


def closing_of(day):
    return day.closings.filter(reopened_at=None).first()


def open_today(branch):
    """Today, for something new. Call inside a transaction."""
    day = _lock(day_on(branch, timezone.localdate()))
    if closing_of(day):
        raise ValidationError(TODAY_CLOSED)
    return day


def is_closed(branch, date):
    return DayClosing.objects.filter(day__branch=branch, day__date=date, reopened_at=None).exists()


def first_unclosed(branch):
    """The oldest day somebody still has to close, or None."""
    return (
        Day.objects.filter(~CLOSED, branch=branch)
        .order_by("date")
        .values_list("date", flat=True)
        .first()
    )


def find_day(user, date):
    """The day someone may write on, locked. Cashiers write on today only."""
    today = timezone.localdate()
    if date != today and not user.is_manager:
        raise PermissionDenied("Only a manager can change an earlier day.")
    day = Day.objects.select_for_update().filter(branch=user.branch_id, date=date).first()
    if not day:
        raise ValidationError(NOT_OPEN if date == today else "Nothing happened on that day.")
    return day


def _open_day(user, date):
    day = find_day(user, date)
    if closing_of(day):
        raise ValidationError(TODAY_CLOSED if date == timezone.localdate() else "It is closed.")
    return day


# Adding up


def add_up(days):
    """What each of these days came to, by its key."""
    totals = defaultdict(
        lambda: {
            "taken": dict.fromkeys(Payment.Method.values, 0),
            "refunds": dict.fromkeys(Payment.Method.values, 0),
            "expenses": dict.fromkeys(Expense.Method.values, 0),
            "corrections": 0,
        }
    )
    payments = Payment.objects.filter(day__in=days).order_by().values("day", "method")
    for row in payments.annotate(
        taken=Sum("amount", filter=Q(amount__gt=0)), back=Sum("amount", filter=Q(amount__lt=0))
    ):
        totals[row["day"]]["taken"][row["method"]] = row["taken"] or 0
        totals[row["day"]]["refunds"][row["method"]] = -(row["back"] or 0)
    expenses = Expense.objects.filter(day__in=days, voided_at=None).order_by()
    for row in expenses.values("day", "method").annotate(sum=Sum("amount")):
        totals[row["day"]]["expenses"][row["method"]] = row["sum"]
    corrections = Correction.objects.filter(day__in=days).order_by()
    for row in corrections.values("day").annotate(sum=Sum("amount")):
        totals[row["day"]]["corrections"] = row["sum"]
    return totals


def cash_left(totals):
    """Cash a day should have, without the drawers' starting cash.

    Corrections are left out: that money was missing or over on the earlier day, not in today's
    drawers.
    """
    return totals["taken"]["cash"] - totals["refunds"]["cash"] - totals["expenses"]["cash"]


# Writing on a day. Each form carries an ID, so a retry after a lost reply adds nothing twice.


@transaction.atomic
def add_expense(user, date, data):
    if Expense.objects.filter(pk=data["id"], added_by=user).exists():
        return
    shift = None
    if data["method"] == Expense.Method.CASH:
        # Shifts are locked before the day, as cancelling an order does, so the two can't deadlock.
        shift = (
            Shift.objects.select_for_update()
            .filter(pk=data["shift"], branch=user.branch_id, closed_at=None)
            .first()
        )
        if not shift or not (user.is_manager or shift.cashier_id == user.pk):
            raise ValidationError("Open a shift first, so the money comes out of a drawer.")
    day = _open_day(user, date)
    approver = None
    if not user.is_manager and data["amount"] > Business.current().expense_limit:
        approver = approver_for(user, data["approver"], data["pin"])
    Expense.objects.create(
        id=data["id"],
        day=day,
        what=data["what"],
        kind=data["kind"],
        amount=data["amount"],
        method=data["method"],
        shift=shift,
        added_by=user,
        approved_by=approver,
    )


@transaction.atomic
def void_expense(user, expense_id, reason):
    """Cross out a mistake. Gives back the day it was on."""
    expense = Expense.objects.filter(pk=expense_id, day__branch=user.branch_id).first()
    if not expense:
        raise NotFound("That expense doesn't exist.")
    # The shift is locked before the day, as everywhere else.
    shift = expense.shift_id and Shift.objects.select_for_update().get(pk=expense.shift_id)
    day = _open_day(user, expense.day.date)
    # Only the first one counts, and the day's lock keeps a second one waiting.
    Expense.objects.filter(pk=expense.pk, voided_at=None).update(
        voided_at=timezone.now(), voided_by=user, void_reason=reason
    )
    if shift and shift.closed_at:
        drawers.look_again(shift)
    return day


@transaction.atomic
def add_comment(user, date, data):
    if not Comment.objects.filter(pk=data["id"], by=user).exists():
        Comment.objects.create(id=data["id"], day=_open_day(user, date), text=data["text"], by=user)


@transaction.atomic
def add_correction(user, date, data):
    """Put a closed day right, on today's sheet."""
    if Correction.objects.filter(pk=data["id"], by=user).exists():
        return
    today = timezone.localdate()
    if date >= today:
        raise ValidationError("Today can be opened again instead.")
    wrong = find_day(user, date)
    if not closing_of(wrong):
        raise ValidationError("That day isn't closed, so change it there.")
    Correction.objects.create(
        id=data["id"],
        day=_open_day(user, today),
        for_day=wrong,
        text=data["text"],
        amount=data["amount"],
        method=data["method"] if data["amount"] else "",
        by=user,
    )


# Closing


@transaction.atomic
def close_day(user, date, data):
    day = find_day(user, date)
    if closing := closing_of(day):
        # A retry after a lost reply.
        if closing.closed_by_id == user.pk and closing.counted_cash == data["counted"]:
            return
        raise ValidationError(f"{closing.closed_by.display_name} has already closed this day.")
    if day.shifts.filter(closed_at=None).exists():
        raise ValidationError("Every shift has to be counted first.")
    totals = add_up([day.pk])[day.pk]
    # Below zero, expenses used some of the starting cash, and nothing is left to count.
    expected = max(0, cash_left(totals))
    if expected != data["expected"]:
        raise ValidationError("The sheet changed while you were counting. Check the count again.")
    if data["counted"] != expected and not data["explanation"]:
        raise ValidationError("Say what explains the difference.")
    DayClosing.objects.create(
        day=day,
        closed_at=timezone.now(),
        closed_by=user,
        counted_cash=data["counted"],
        expected_cash=expected,
        explanation=data["explanation"] if data["counted"] != expected else "",
        totals=totals,
    )


@transaction.atomic
def reopen_day(user, date, reason):
    if date != timezone.localdate():
        raise ValidationError("Only today can be opened again. Add a correction instead.")
    closing = closing_of(find_day(user, date))
    if closing:
        closing.reopened_at = timezone.now()
        closing.reopened_by = user
        closing.reopen_reason = reason
        closing.save()
