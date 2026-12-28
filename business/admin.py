from django import forms
from django.contrib import admin

from .forms import CedisField
from .models import Branch, Business, TaxRule


class BusinessForm(forms.ModelForm):
    expense_limit = CedisField(
        label="Expense limit (GH₵)",
        help_text=Business._meta.get_field("expense_limit").help_text,
    )


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    form = BusinessForm
    list_display = ["name", "tin", "vat_registered", "prices_include_tax"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ["name", "phone", "address", "table_count", "is_active"]

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TaxRule)
class TaxRuleAdmin(admin.ModelAdmin):
    list_display = ["name", "rate_bp", "starts_on", "ends_on", "is_active"]
