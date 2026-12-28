"""The rules for selling, cancelling and closing a shift."""

from datetime import timedelta

from django.core import signing
from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone
from django.utils.dateformat import format as date_text
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from business.models import Branch, Business, TaxRule
from business.tax import work_out
from menu.models import Extra, MenuItem, Option
from people.models import User

from .days import day_on, open_today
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
    User.Role.KITCHEN: {Order.Status.PREPARING, Order.Status.READY, Order.Status.COMPLETED},
}
# A wrong tap can be put back.
STEPS_BACK = {
    Order.Status.PREPARING: Order.Status.ACCEPTED,
    Order.Status.READY: Order.Status.PREPARING,
    Order.Status.COMPLETED: Order.Status.READY,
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
        day=open_today(user.branch),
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
    """Count a drawer: your own, or as a manager that of someone who has left."""
    if user.is_manager:
        shifts = Shift.objects.select_for_update().filter(branch=user.branch_id)
        shift = shifts.filter(pk=shift_id).first()
        if not shift:
            raise NotFound("That shift doesn't exist.")
    else:
        shift = _own_shift(user, shift_id)
    if not shift.closed_at:  # A retry after a lost reply keeps the first count.
        shift.closed_at = timezone.now()
        shift.counted_cash = counted_cash
        shift.counted_by = user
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
    extras = Extra.objects.in_bulk([extra["id"] for line in lines for extra in line["extras"]])
    allowed = set(
        MenuItem.extras.through.objects.filter(menuitem__in=items).values_list(
            "menuitem_id", "extra_id"
        )
    )
    rows, problems = [], []
    for line in lines:
        item, option = items.get(line["item"]), options.get(line["optionId"])
        added = [extra["id"] for extra in line["extras"]]
        price = item.price + (option.extra if option else 0) if item else None
        wrong_option = line["optionId"] and (not option or option.item_id != line["item"])
        wrong_extra = any((line["item"], pk) not in allowed for pk in added)
        if item and not wrong_extra:
            price += sum(extras[pk].price for pk in added)
        if price != line["unitPrice"] or wrong_option or wrong_extra:
            problems.append(f"{line['name'][:40]} was not sold at its menu price.")
        rows.append(
            OrderLine(
                item=item,
                name=item.name if item else line["name"],
                option=line["option"],
                extras=[{"name": e["name"], "price": e["price"]} for e in line["extras"]],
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


# Mobile money

APPROVAL = "enono.momo"


def approve_momo(order_id, approver):
    """Proof that a manager let this one sale through. The till sends it along with the sale."""
    return signing.dumps({"order": str(order_id), "approver": approver.pk}, salt=APPROVAL)


def _approver_of(approval, order_id):
    try:
        proof = signing.loads(approval, salt=APPROVAL)
    except signing.BadSignature:
        return None
    if proof["order"] != str(order_id):
        return None
    return User.objects.filter(pk=proof["approver"]).first()


def used_on(reference):
    """The order that already carries this transaction ID, in words."""
    order = Order.objects.filter(payments__reference=reference).order_by("placed_at").first()
    if not order:
        return None
    at = timezone.localtime(order.placed_at)
    day = "today" if at.date() == timezone.localdate() else f"on {at.day} {at:%b %Y}"
    return f"order {order.number}, {day} at {date_text(at, 'g:i A')}"


def _build_payments(order_id, payments):
    """Turn the till's payments into rows. The customer has paid, so none is refused here."""
    rows, problems = [], []
    for payment in payments:
        reference, approval = payment["reference"], payment["approval"]
        row = Payment(method=payment["method"], amount=payment["amount"], given=payment["given"])
        if row.method == Payment.Method.MOMO and reference is not None:
            row.reference = reference
            row.needs_reference = not reference
            row.approved_by = _approver_of(approval, order_id) if approval else None
            used = reference and used_on(reference)
            # Without a connection, the till can't know about other tills' sales.
            if used and not row.approved_by:
                problems.append(f"Its mobile money ID was already on {used}.")
        rows.append(row)
    return rows, problems


@transaction.atomic
def add_reference(user, order_id, reference):
    """Record the transaction ID of a sale made before the message came."""
    order = _order_for(user, order_id)
    payment = order.payments.filter(method=Payment.Method.MOMO, amount__gt=0).first()
    if not payment:
        raise ValidationError("This order wasn't paid with mobile money.")
    if payment.reference == reference:
        return order
    if not payment.needs_reference:
        raise ValidationError("This order already has a transaction ID.")
    if used := used_on(reference):
        raise ValidationError(f"This ID is already on {used}.")
    payment.reference = reference
    payment.needs_reference = False
    payment.save(update_fields=["reference", "needs_reference"])
    return order


def next_number(branch, date):
    last = Order.objects.filter(day__branch=branch, day__date=date).aggregate(last=Max("number"))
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
    date = timezone.localdate(placed_at)
    net, taxes, total, tax_problems = _work_out_tax(
        sum(row.unit_price * row.quantity for row in rows), data["total"], date
    )
    problems += tax_problems
    if sum(payment["amount"] for payment in data["payments"]) != total:
        raise ValidationError("The payments don't add up to the total.")
    payments, payment_problems = _build_payments(data["id"], data["payments"])
    problems += payment_problems
    if shift.closed_at:
        problems.append("It arrived after its shift was closed.")

    # Holding the branch row hands out numbers one at a time. Another till may have
    # used this one while this till was offline.
    Branch.objects.select_for_update().get(pk=shift.branch_id)
    day = day_on(shift.branch, date)
    number = data["number"]
    if Order.objects.filter(day=day, number=number).exists():
        number = next_number(shift.branch, date)
        if data["numberShown"]:
            problems.append(f"Its receipt may say order {data['number']}.")

    order = Order.objects.create(
        id=data["id"],
        branch=shift.branch,
        day=day,
        number=number,
        service=data["service"],
        status=Order.Status.ACCEPTED,
        shift=shift,
        cashier=user,
        table=data["table"],
        name=data["name"],
        phone=data["phone"],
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
    for payment in payments:
        payment.order, payment.day, payment.shift = order, day, shift
        payment.taken_by, payment.at = user, placed_at
    Payment.objects.bulk_create(payments)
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
        now = "collected" if order.status == Order.Status.COMPLETED else order.status
        raise ValidationError(f"This order is {now} now.")
    order.status = status
    order.save(update_fields=["status"])
    OrderEvent.objects.create(order=order, status=status, by=user)
    return order


@transaction.atomic
def cancel_order(user, approver, order_id, reason):
    """Cancel an order that hasn't been collected, giving back what was paid."""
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
        raise ValidationError("This order was already collected.")

    paid = list(order.payments.order_by().values("method").annotate(sum=Sum("amount")))
    if paid and not open_shifts:
        raise ValidationError("Open a shift first, so the money comes out of a drawer.")
    # The money comes out of the drawer of whoever hands it back, if they have one.
    shift = next((s for s in open_shifts if s.cashier_id == user.pk), None) or next(
        iter(open_shifts), None
    )
    # It counts on the day the money goes back, whenever the sale was.
    day = open_today(order.branch)
    for row in paid:
        Payment.objects.create(
            order=order,
            day=day,
            shift=shift,
            method=row["method"],
            amount=-row["sum"],
            taken_by=user,
            at=timezone.now(),
        )
    Cancellation.objects.create(
        order=order,
        day=day,
        reason=reason,
        refunded=sum(row["sum"] for row in paid),
        requested_by=user,
        approved_by=approver,
    )
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    OrderEvent.objects.create(order=order, status=order.status, by=user)
    return order
