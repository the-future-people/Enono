from django.contrib import admin

from .models import Cancellation, Order, OrderEvent, OrderLine, Payment, Shift


class ReadOnly:
    """The owner can look at sales here. Nobody can change or delete them."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class LineInline(ReadOnly, admin.TabularInline):
    model = OrderLine


class PaymentInline(ReadOnly, admin.TabularInline):
    model = Payment


class CancellationInline(ReadOnly, admin.TabularInline):
    model = Cancellation


class EventInline(ReadOnly, admin.TabularInline):
    model = OrderEvent


def cedis(amount):
    return f"GH₵ {amount / 100:,.2f}"


@admin.register(Order)
class OrderAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["number", "placed_at", "branch", "cashier", "status", "amount", "review"]
    list_filter = [
        "branch",
        "channel",
        "status",
        "business_date",
        "payments__needs_reference",
        "cashier",
    ]
    list_select_related = ["branch", "cashier"]
    search_fields = ["name", "phone", "payments__reference"]
    inlines = [LineInline, PaymentInline, CancellationInline, EventInline]

    @admin.display(description="Total", ordering="total")
    def amount(self, order):
        return cedis(order.total)


@admin.register(Shift)
class ShiftAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["cashier", "branch", "opened_at", "closed_at", "difference", "explanation"]
    list_filter = ["branch", "cashier"]
    list_select_related = ["branch", "cashier"]

    @admin.display
    def difference(self, shift):
        if shift.counted_cash is None:
            return "Open"
        return cedis(shift.counted_cash - shift.expected_cash())
