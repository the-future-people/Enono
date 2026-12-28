"""The rules for selling, cancelling and closing a shift."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from business.models import Branch, Business, TaxRule
from business.tax import work_out
from menu.models import MenuItem, Option
from people.models import User

from .models import Cancellation, Order, OrderEvent, OrderLine, Payment, Shift

CLOCK_SLACK = timedelta(minutes=5)

STEPS = [
    Order.Status.NEW,
    Order.Status.ACCEPTED,
    Order.Status.PREPARING,
    Order.Status.READY,
    Order.Status.COMPLETED,
]
# Managers may do both.
STEPS_BY_ROLE = {
    User.Role.CASHIER: {Order.Status.ACCEPTED, Order.Status.COMPLETED},
    User.Role.KITCHEN: {Order.Status.PREPARING, Order.Status.READY},
}
# A wrong tap in the kitchen can be put back, until the order is handed over.
STEPS_BACK = {
    Order.Status.PREPARING: Order.Status.ACCEPTED,
    Order.Status.READY: Order.Status.PREPARING,
}


# Shifts


@transaction.atomic
def open_shift(user, shift_id, opening_float):
    # Holding the person's row stops two quick requests both opening one.
    User.objects.select_for_update().get(pk=user.pk)
    existing = Shift.objects.filter(pk=shift_id).first()
    if existing:
        if existing.cashier_id != user.pk:
            raise PermissionDenied("That shift belongs to someone else.")
        return existing
    if Shift.objects.filter(cashier=user, closed_at__isnull=True).exists():
        raise ValidationError("You already have an open shift.")
    return Shift.objects.create(
        id=shift_id,
        branch=user.branch,
        cashier=user,
        opened_at=timezone.now(),
        opening_float=opening_float,
    )


def _own_shift(user, shift_id):
    """The person's own shift, locked so it can't be closed halfway through a sale."""
    shift = Shift.objects.select_for_update().filter(pk=shift_id, cashier=user).first()
    if not shift:
        raise NotFound("That shift isn't yours.")
    return shift


@transaction.atomic
def close_shift(user, shift_id, counted_cash):
    shift = _own_shift(user, shift_id)
    if not shift.closed_at:  # A retry after a lost reply keeps the first count.
        shift.closed_at = timezone.now()
        shift.counted_cash = counted_cash
        shift.save()
    return shift


@transaction.atomic
def explain_shift(user, shift_id, explanation):
    shift = _own_shift(user, shift_id)
    if not shift.closed_at:
        raise ValidationError("Close the shift first.")
    if shift.explanation and shift.explanation != explanation:
        raise ValidationError("This shift already has an explanation.")
    shift.explanation = explanation
    shift.save()
    return shift


# Orders


def _sold_at(claimed, shift):
    """The till's time, kept within what is possible if its clock is wrong."""
    now = timezone.now()
    if claimed > now + CLOCK_SLACK:
        return now
    return max(claimed, shift.opened_at)


def _build_lines(lines):
    """Turn the till's lines into rows, noting where they differ from the menu.

    The till may have sold from an older menu while offline. The customer has
    already paid that price, so it is kept and the sale is marked for review.
    """
    items = MenuItem.objects.in_bulk([line["item"] for line in lines])
    options = Option.objects.in_bulk([line["optionId"] for line in lines if line["optionId"]])
    rows, problems = [], []
    for line in lines:
        item, option = items.get(line["item"]), options.get(line["optionId"])
        price = item.price + (option.extra if option else 0) if item else None
        wrong_option = line["optionId"] and (not option or option.item_id != line["item"])
        if price != line["unitPrice"] or wrong_option:
            problems.append(f"{line['name'][:40]} was not sold at its menu price.")
        rows.append(
            OrderLine(
                item=item,
                name=item.name if item else line["name"],
                option=line["option"],
                unit_price=line["unitPrice"],
                quantity=line["quantity"],
            )
        )
    return rows, problems


def _work_out_tax(subtotal, charged, day):
    business = Business.current()
    rules = list(TaxRule.on(day)) if business.vat_registered else []
    rates = [rule.rate_bp for rule in rules]
    net, amounts, total = work_out(subtotal, rates, business.prices_include_tax)
    problems = []
    if total != charged:
        # What the customer paid is a fact, so take the tax out of that.
        net, amounts, total = work_out(charged, rates, inclusive=True)
        problems.append("The total charged differs from the menu total.")
    taxes = [
        {"name": rule.name, "rateBp": rule.rate_bp, "amount": amount}
        for rule, amount in zip(rules, amounts, strict=True)
    ]
    return net, taxes, total, problems


def next_number(branch, day):
    last = Order.objects.filter(branch=branch, business_date=day).aggregate(last=Max("number"))
    return (last["last"] or 0) + 1


@transaction.atomic
def place_order(user, data):
    """Record a counter sale. Sending the same one again returns the first."""
    shift = _own_shift(user, data["shift"])
    existing = Order.objects.filter(pk=data["id"]).first()
    if existing:
        if existing.shift_id != shift.pk:
            raise ValidationError("That order was already recorded in another shift.")
        return existing

    rows, problems = _build_lines(data["lines"])
    placed_at = _sold_at(data["placedAt"], shift)
    day = timezone.localdate(placed_at)
    net, taxes, total, tax_problems = _work_out_tax(
        sum(row.unit_price * row.quantity for row in rows), data["total"], day
    )
    problems += tax_problems
    if sum(payment["amount"] for payment in data["payments"]) != total:
        raise ValidationError("The payments don't add up to the total.")
    if shift.closed_at:
        problems.append("It arrived after its shift was closed.")

    # Holding the branch row hands out numbers one at a time. Another till may have
    # used this one while this till was offline.
    Branch.objects.select_for_update().get(pk=shift.branch_id)
    number = data["number"]
    if Order.objects.filter(branch=shift.branch, business_date=day, number=number).exists():
        number = next_number(shift.branch, day)
        if data["numberShown"]:
            problems.append(f"Its receipt may say order {data['number']}.")

    order = Order.objects.create(
        id=data["id"],
        branch=shift.branch,
        business_date=day,
        number=number,
        service=data["service"],
        status=Order.Status.ACCEPTED,
        shift=shift,
        cashier=user,
        name=data["name"],
        note=data["note"],
        net=net,
        taxes=taxes,
        total=total,
        placed_at=placed_at,
        review=" ".join(problems)[:300],
    )
    for row in rows:
        row.order = order
    OrderLine.objects.bulk_create(rows)
    OrderEvent.objects.create(order=order, status=order.status, by=user)
    for payment in data["payments"]:
        Payment.objects.create(order=order, shift=shift, taken_by=user, at=placed_at, **payment)
    return order


def _order_for(user, order_id):
    """An order at this person's branch, locked. Call inside a transaction."""
    order = Order.objects.select_for_update().filter(pk=order_id, branch=user.branch_id).first()
    if not order:
        raise NotFound("That order doesn't exist.")
    return order


@transaction.atomic
def move_order(user, order_id, status, back=False):
    """Move an order one step on, or one step back when asked to.

    Going back is always asked for, so a late tap on an old screen can't undo someone's work.
    """
    # Stepping back undoes the step after it, so it belongs to whoever may do that one.
    step = STEPS[STEPS.index(status) + 1] if back and status in STEPS_BACK.values() else status
    if step not in STEPS_BY_ROLE.get(user.role, STEPS):
        raise PermissionDenied("That step isn't yours to do.")
    order = _order_for(user, order_id)
    if order.status == status:
        return order
    if order.status == Order.Status.CANCELLED:
        raise ValidationError("This order was cancelled.")
    allowed = (
        STEPS_BACK.get(order.status) == status
        if back
        else STEPS.index(status) == STEPS.index(order.status) + 1
    )
    if not allowed:
        raise ValidationError(f"This order is {order.status} now.")
    order.status = status
    order.save(update_fields=["status"])
    OrderEvent.objects.create(order=order, status=status, by=user)
    return order


@transaction.atomic
def cancel_order(user, approver, order_id, reason):
    """Cancel an order that hasn't been handed over, giving back what was paid."""
    # Lock shifts before the order, as a sale does, so the two can't deadlock.
    order_shift = Order.objects.filter(pk=order_id).values("shift_id")
    open_shifts = list(
        Shift.objects.select_for_update()
        .filter(Q(cashier=user) | Q(pk__in=order_shift), closed_at__isnull=True)
        .order_by("pk")
    )
    order = _order_for(user, order_id)
    if order.status == Order.Status.CANCELLED:
        return order
    if order.status == Order.Status.COMPLETED:
        raise ValidationError("This order was already handed over.")

    paid = list(order.payments.order_by().values("method").annotate(sum=Sum("amount")))
    if paid and not open_shifts:
        raise ValidationError("Open a shift first, so the money comes out of a drawer.")
    # The money comes out of the drawer of whoever hands it back, if they have one.
    shift = next((s for s in open_shifts if s.cashier_id == user.pk), None) or next(
        iter(open_shifts), None
    )
    for row in paid:
        Payment.objects.create(
            order=order,
            shift=shift,
            method=row["method"],
            amount=-row["sum"],
            taken_by=user,
            at=timezone.now(),
        )
    Cancellation.objects.create(
        order=order,
        reason=reason,
        refunded=sum(row["sum"] for row in paid),
        requested_by=user,
        approved_by=approver,
    )
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    OrderEvent.objects.create(order=order, status=order.status, by=user)
    return order
