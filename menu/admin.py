from django import forms
from django.contrib import admin

from business.forms import CedisField

from .models import Category, Extra, MenuItem, Option


class ItemForm(forms.ModelForm):
    price = CedisField(label="Price (GH₵)")


class ExtraForm(forms.ModelForm):
    price = CedisField(label="Price (GH₵)", initial=0, help_text="0 is free.")


class OptionForm(forms.ModelForm):
    extra = CedisField(label="Extra price (GH₵)", initial=0)


class OptionInline(admin.TabularInline):
    model = Option
    form = OptionForm
    extra = 0


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "position"]


@admin.register(Extra)
class ExtraAdmin(admin.ModelAdmin):
    form = ExtraForm
    list_display = ["__str__", "position", "is_active"]
    search_fields = ["name"]


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    form = ItemForm
    list_display = ["name", "category", "price_cedis", "is_active"]
    list_filter = ["category", "is_active"]
    search_fields = ["name"]
    filter_horizontal = ["extras", "sold_out_at"]
    inlines = [OptionInline]

    @admin.display(description="Price", ordering="price")
    def price_cedis(self, item):
        return f"GH₵ {item.price / 100:,.2f}"

    def has_delete_permission(self, request, obj=None):
        # Taken off the menu with "is active", so old sales still point somewhere.
        return False
