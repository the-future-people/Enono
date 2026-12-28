from django.contrib import admin

from .models import Branch, Business, TaxRule


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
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
