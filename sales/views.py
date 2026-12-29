from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from business.models import Business, TaxRule
from menu.api import menu_json
from people.auth import CanSell, RunsTheDay, WorksAtBranch, approver_for, approvers_at
from people.models import User
from people.views import user_json

from . import days, drawers, services
from .models import Order, OrderEvent, Shift
from .serializers import (
    STOP_SHOWN,
    ApprovalInput,
    CancelInput,
    CloseShiftInput,
    CountInput,
    OpenShiftInput,
    OrderInput,
    ReceiveInput,
    ReferenceInput,
    ReviewInput,
    StatusInput,
    order_json,
)

FINISHED = [Order.Status.COMPLETED, Order.Status.CANCELLED]


def read(serializer, request):
    data = serializer(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


def load_orders():
    return Order.objects.select_related("cancellation__approved_by").prefetch_related(
        "lines__item", "payments__approved_by", "events"
    )


def order_response(user, order):
    return Response(order_json(load_orders().get(pk=order.pk), with_money=user.can_sell))


def shift_json(shift, user):
    """An open shift leaves out what is expected in the drawer, so the count is honest."""
    data = {
        "id": str(shift.pk),
        "openedAt": shift.opened_at,
        "openingFloat": shift.opening_float,
        "explanation": shift.explanation,
        "result": None,
    }
    if shift.closed_at:
        data["result"] = {
            "taken": shift.taken(),
            "expenses": shift.spent(),
            "expectedCash": shift.expected_cash(),
            "countedCash": shift.counted_cash,
            "closedAt": shift.closed_at,
            "closedBy": (shift.counted_by or shift.cashier).display_name,
            "closing": drawers.closing_json(shift, user),
        }
    return data


@api_view(["GET"])
@permission_classes([WorksAtBranch])
def start(request):
    """Everything the till needs to keep selling on its own."""
    user = request.user
    data = {
        "user": user_json(user),
        "branch": {"name": user.branch.name, "phone": user.branch.phone},
    }
    if not user.can_sell:
        return Response(data)
    business = Business.current()
    today = timezone.localdate()
    shift = Shift.objects.filter(cashier=user, closed_at__isnull=True).first()
    # Shown until the next one opens.
    last_shift = not shift and Shift.objects.filter(cashier=user, closed_at__date=today).first()
    rules = TaxRule.on(today) if business.vat_registered else []
    return Response(
        data
        | {
            "business": {
                "name": business.name,
                "tin": business.tin,
                "pricesIncludeTax": business.prices_include_tax,
                "expenseLimit": business.expense_limit,
                "taxes": [{"name": rule.name, "rateBp": rule.rate_bp} for rule in rules],
            },
            "menu": menu_json(user.branch),
            "tables": [str(number + 1) for number in range(user.branch.table_count)],
            "shift": shift_json(shift, user) if shift else None,
            "lastShift": shift_json(last_shift, user) if last_shift else None,
            "nextNumber": {"date": today, "number": services.next_number(user.branch, today)},
            "approvers": [
                {"id": approver.pk, "name": approver.display_name}
                for approver in approvers_at(user.branch)
            ],
            "unclosed": days.first_unclosed(user.branch),
            "dayClosed": days.is_closed(user.branch, today),
            "shiftsToDo": drawers.to_do(user) if user.is_manager else [],
        }
    )


# Shifts


@api_view(["POST"])
@permission_classes([CanSell])
def open_shift(request):
    data = read(OpenShiftInput, request)
    shift = services.open_shift(request.user, data["id"], data["openingFloat"])
    return Response(shift_json(shift, request.user))


@api_view(["GET"])
@permission_classes([CanSell])
def loose_ends(request, pk):
    return Response(drawers.loose_ends(request.user, pk))


@api_view(["POST"])
@permission_classes([CanSell])
def check_count(request, pk):
    data = read(CountInput, request)
    return Response(drawers.check_count(request.user, pk, data["id"], data["cash"]))


@api_view(["POST"])
@permission_classes([CanSell])
def close_shift(request, pk):
    data = read(CloseShiftInput, request)
    shift = drawers.close_shift(request.user, pk, data["explanation"])
    return Response(shift_json(shift, request.user))


@api_view(["POST"])
@permission_classes([RunsTheDay])
def receive_cash(request, pk):
    data = read(ReceiveInput, request)
    return Response(
        shift_json(drawers.receive_cash(request.user, pk, data["amount"]), request.user)
    )


@api_view(["POST"])
@permission_classes([RunsTheDay])
def review_shift(request, pk):
    data = read(ReviewInput, request)
    return Response(shift_json(drawers.review_shift(request.user, pk, data["note"]), request.user))


# Orders


@api_view(["GET", "POST"])
@permission_classes([WorksAtBranch])
def orders(request):
    user = request.user
    if request.method == "POST":
        if not user.can_sell:
            raise PermissionDenied("Kitchen staff can't use the till.")
        return order_response(user, services.place_order(user, read(OrderInput, request)))

    # Today's orders, plus any left unfinished around midnight.
    today = timezone.localdate()
    recent = Q(placed_at__gte=timezone.now() - timedelta(hours=24)) & ~Q(status__in=FINISHED)
    found = load_orders().filter(branch=user.branch)
    if user.role == User.Role.KITCHEN:
        stopped = Q(cancellation__at__gte=timezone.now() - STOP_SHOWN)
        handed_out = OrderEvent.objects.filter(status=Order.Status.COMPLETED, at__date=today)
        collected = Q(status=Order.Status.COMPLETED, pk__in=handed_out.values("order"))
        found = found.filter(recent | stopped | collected)
    else:
        found = found.filter(Q(day__date=today) | recent)
    return Response([order_json(order, with_money=user.can_sell) for order in found])


@api_view(["POST"])
@permission_classes([WorksAtBranch])
def move_order(request, pk):
    data = read(StatusInput, request)
    order = services.move_order(request.user, pk, data["status"], data["back"])
    return order_response(request.user, order)


@api_view(["POST"])
@permission_classes([CanSell])
def cancel_order(request, pk):
    data = read(CancelInput, request)
    approver = approver_for(request.user, data["approver"], data["pin"])
    return order_response(
        request.user, services.cancel_order(request.user, approver, pk, data["reason"])
    )


# Mobile money


@api_view(["POST"])
@permission_classes([CanSell])
def check_reference(request):
    """Whether a transaction ID was used before, asked before the sale is made."""
    return Response({"usedOn": services.used_on(read(ReferenceInput, request)["reference"])})


@api_view(["POST"])
@permission_classes([CanSell])
def approve_momo(request):
    data = read(ApprovalInput, request)
    approver = approver_for(request.user, data["approver"], data["pin"])
    return Response(
        {
            "approval": services.approve_momo(data["order"], approver),
            "approvedBy": approver.display_name,
        }
    )


@api_view(["POST"])
@permission_classes([CanSell])
def add_reference(request, pk):
    reference = read(ReferenceInput, request)["reference"]
    return order_response(request.user, services.add_reference(request.user, pk, reference))
