from django import forms
from django.contrib import admin

from .models import Category, Extra, MenuItem, Option


class CedisField(forms.DecimalField):
    """Typed in cedis, stored in pesewas, so nobody has to think in pesewas."""

    def __init__(self, **kwargs):
        super().__init__(min_value=0, max_digits=9, decimal_places=2, **kwargs)

    def prepare_value(self, value):
        return f"{value // 100}.{value % 100:02d}" if isinstance(value, int) else value

    def clean(self, value):
        amount = super().clean(value)
        return None if amount is None else int(amount * 100)

    def has_changed(self, initial, data):
        return super().has_changed(self.prepare_value(initial), data)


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
