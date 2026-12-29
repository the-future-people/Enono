"""The rules for closing a shift: counting the drawer, handing over the cash, and looking back.

A cashier closes alone. The first count that doesn't match says only that, so nobody can type the
right answer without counting. Every count is kept.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from people.models import User

from .models import Order, Shift, ShiftCount

NOTES = [20000, 10000, 5000, 2000, 1000, 500, 200, 100]
COINS = [200, 100, 50, 20, 10, 5]
PIECES = {f"note-{value}": value for value in NOTES} | {f"coin-{value}": value for value in COINS}

# From this much short or over, a manager has to look at it afterwards.
REVIEW_FROM = 500


class Changed(APIException):
    """The till answers this one by asking for a new count."""

    status_code = 409
    default_detail = "Something was sold or paid after you counted. Please count once more."


def find_shift(user, shift_id):
    """Your own shift, or as a manager any at your branch. Locked, so call it in a transaction."""
    shifts = Shift.objects.select_for_update().filter(branch=user.branch_id)
    if not user.is_manager:
        shifts = shifts.filter(cashier=user)
    shift = shifts.filter(pk=shift_id).first()
    if not shift:
        raise NotFound("That shift isn't yours." if not user.is_manager else "No such shift.")
    return shift


def can_review(user, shift):
    """Nobody signs off their own count, except the owner."""
    return user.role == User.Role.OWNER or (user.is_manager and shift.counted_by_id != user.pk)


@transaction.atomic
def loose_ends(user, shift_id):
    """What the cashier may still want to finish. None of it stops them."""
    shift = find_shift(user, shift_id)
    done = [Order.Status.COMPLETED, Order.Status.CANCELLED]
    orders = shift.orders.order_by("number")
    without_id = orders.exclude(status=Order.Status.CANCELLED).filter(
        payments__needs_reference=True
    )
    return {
        "waiting": [order.number for order in orders.exclude(status__in=done)],
        "withoutId": [
            {"id": str(order.pk), "number": order.number, "amount": order.total}
            for order in without_id.distinct()
        ],
        "expenses": [
            {"id": str(expense.pk), "what": expense.what, "amount": expense.amount}
            for expense in shift.expenses.filter(voided_at=None)
        ],
    }


@transaction.atomic
def check_count(user, shift_id, count_id, cash):
    """Keep a count and say whether it matches. Only from the second one on, by how much."""
    shift = find_shift(user, shift_id)
    if shift.closed_at:
        raise ValidationError("This shift is already closed.")
    count = shift.counts.filter(pk=count_id).first()  # A retry after a lost reply.
    if not count:
        count = ShiftCount.objects.create(
            id=count_id,
            shift=shift,
            cash={piece: number for piece, number in cash.items() if number},
            total=sum(PIECES[piece] * number for piece, number in cash.items()),
            expected=shift.expected_cash(),
            by=user,
        )
    difference = count.total - count.expected
    if difference and count.pk == shift.counts.first().pk:
        return {"again": True}
    return {
        "again": False,
        "difference": difference,
        "toReview": abs(difference) >= REVIEW_FROM,
    }


@transaction.atomic
def close_shift(user, shift_id, explanation):
    """Close on the last count: the starting cash stays, the rest is for the manager."""
    shift = find_shift(user, shift_id)
    if shift.closed_at:  # A retry after a lost reply.
        return shift
    count = shift.counts.last()
    if not count:
        # A till that hasn't been updated yet still sends one amount.
        raise ValidationError("Tap Update now at the top of the screen, then close your shift.")
    if count.expected != shift.expected_cash():
        raise Changed()
    difference = count.total - count.expected
    if difference and shift.counts.count() == 1:
        raise ValidationError("Count the cash once more first.")
    if difference and not explanation:
        raise ValidationError("Say what explains the difference.")
    now = timezone.now()
    shift.closed_at = now
    shift.counted_cash = count.total
    shift.counted_by = user
    shift.explanation = explanation if difference else ""
    shift.left_in_drawer = min(count.total, shift.opening_float)
    shift.handed_over = count.total - shift.left_in_drawer
    shift.needs_review = abs(difference) >= REVIEW_FROM
    if user.is_manager:  # They have the cash in their hands.
        shift.received_by, shift.received_at = user, now
        shift.received_cash = shift.handed_over
    shift.save()
    return shift


def look_again(shift):
    """The expected cash of a closed shift changed, by a late sale or a crossed out expense."""
    if shift.handed_over is None or shift.reviewed_at:
        return
    shift.needs_review = abs(shift.counted_cash - shift.expected_cash()) >= REVIEW_FROM
    shift.save(update_fields=["needs_review"])


def _closed_shift(user, shift_id):
    shift = find_shift(user, shift_id)
    if shift.handed_over is None:
        raise ValidationError("This shift isn't closed yet.")
    return shift


@transaction.atomic
def receive_cash(user, shift_id, amount):
    shift = _closed_shift(user, shift_id)
    if shift.received_at:
        if shift.received_by_id == user.pk and shift.received_cash == amount:
            return shift
        raise ValidationError(f"{shift.received_by.display_name} already received it.")
    shift.received_by, shift.received_at, shift.received_cash = user, timezone.now(), amount
    shift.save()
    return shift


@transaction.atomic
def review_shift(user, shift_id, note):
    shift = _closed_shift(user, shift_id)
    if not can_review(user, shift):
        raise PermissionDenied("You counted this drawer, so the owner has to look at it.")
    if not shift.reviewed_at:
        shift.reviewed_by, shift.reviewed_at, shift.review_note = user, timezone.now(), note
        shift.needs_review = False
        shift.save()
    return shift


def to_do(user):
    """Closed shifts this person still has to look at or take the cash of, oldest first."""
    found = Shift.objects.filter(Shift.UNFINISHED, branch=user.branch_id)
    rows = []
    for shift in found.select_related("cashier", "day").order_by("closed_at"):
        to_review = shift.needs_review and can_review(user, shift)
        to_receive = 0 if shift.received_at else shift.handed_over
        if to_review or to_receive:
            rows.append(
                {
                    "id": str(shift.pk),
                    "name": shift.cashier.display_name,
                    "date": shift.day.date,
                    "difference": shift.counted_cash - shift.expected_cash(),
                    "why": shift.explanation,
                    "toReview": to_review,
                    "toReceive": to_receive,
                }
            )
    return rows


def closing_json(shift, user):
    """None for a shift that is open, or was closed before drawers were counted this way."""
    if shift.handed_over is None:
        return None
    data = {
        "counts": [count.cash for count in shift.counts.all()],
        "left": shift.left_in_drawer,
        "handedOver": shift.handed_over,
        "received": shift.received_at
        and {
            "by": shift.received_by.display_name,
            "at": shift.received_at,
            "amount": shift.received_cash,
        },
        "reviewed": None,
        "toReview": False,
        "canReview": False,
    }
    if user.is_manager:  # What a manager found is not for the cashier's slip.
        data["reviewed"] = shift.reviewed_at and {
            "by": shift.reviewed_by.display_name,
            "at": shift.reviewed_at,
            "note": shift.review_note,
        }
        data["toReview"] = shift.needs_review
        data["canReview"] = can_review(user, shift)
    return data
