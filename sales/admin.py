from django.contrib import admin

from .models import (
    Cancellation,
    Comment,
    Correction,
    Day,
    DayClosing,
    Expense,
    Order,
    OrderEvent,
    OrderLine,
    Payment,
    Shift,
    ShiftCount,
)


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
        "day__date",
        "payments__needs_reference",
        "cashier",
    ]
    list_select_related = ["branch", "cashier", "day"]
    search_fields = ["name", "phone", "payments__reference"]
    inlines = [LineInline, PaymentInline, CancellationInline, EventInline]

    @admin.display(description="Total", ordering="total")
    def amount(self, order):
        return cedis(order.total)


class CountInline(ReadOnly, admin.TabularInline):
    model = ShiftCount


@admin.register(Shift)
class ShiftAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["cashier", "branch", "opened_at", "closed_at", "difference", "explanation"]
    list_filter = ["branch", "needs_review", "cashier"]
    inlines = [CountInline]
    list_select_related = ["branch", "cashier"]

    @admin.display
    def difference(self, shift):
        if shift.counted_cash is None:
            return "Open"
        return cedis(shift.counted_cash - shift.expected_cash())


class ClosingInline(ReadOnly, admin.TabularInline):
    model = DayClosing


class CommentInline(ReadOnly, admin.TabularInline):
    model = Comment


@admin.register(Day)
class DayAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["__str__", "branch"]
    list_filter = ["branch"]
    date_hierarchy = "date"
    inlines = [ClosingInline, CommentInline]


@admin.register(Expense)
class ExpenseAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["what", "day", "kind", "price", "method", "added_by", "void_reason"]
    list_filter = ["day__branch", "kind", "method", "day__date"]
    list_select_related = ["day", "added_by"]
    search_fields = ["what"]

    @admin.display(description="Amount", ordering="amount")
    def price(self, expense):
        return cedis(expense.amount)


@admin.register(Correction)
class CorrectionAdmin(ReadOnly, admin.ModelAdmin):
    list_display = ["text", "for_day", "day", "money", "by"]
    list_select_related = ["day", "for_day", "by"]

    @admin.display(description="Amount", ordering="amount")
    def money(self, correction):
        return cedis(correction.amount)
