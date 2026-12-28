from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm
from django.contrib.auth.models import Group
from django.core.validators import RegexValidator

from .models import User

admin.site.unregister(Group)
admin.site.site_header = "Enono"
admin.site.site_title = "Enono"
admin.site.index_title = "Owner settings"


class StaffForm(UserChangeForm):
    new_pin = forms.CharField(
        label="New PIN",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
        validators=[RegexValidator(r"^\d{6}$", "Use exactly 6 digits.")],
        help_text="6 digits. For managers and owners, to approve cancelled orders at the till. "
        "Leave empty to keep the current one.",
    )


@admin.register(User)
class StaffAdmin(UserAdmin):
    form = StaffForm
    list_display = ["username", "first_name", "last_name", "role", "branch", "is_active"]
    list_filter = ["role", "branch", "is_active"]
    fieldsets = [
        (None, {"fields": ["username", "password"]}),
        ("Person", {"fields": ["first_name", "last_name"]}),
        ("Work", {"fields": ["role", "branch", "new_pin", "is_active"]}),
    ]
    add_fieldsets = [
        (
            None,
            {
                "fields": [
                    "username",
                    "first_name",
                    "last_name",
                    "role",
                    "branch",
                    "usable_password",
                    "password1",
                    "password2",
                ]
            },
        ),
    ]
    filter_horizontal = []

    def save_model(self, request, obj, form, change):
        if form.cleaned_data.get("new_pin"):
            obj.set_pin(form.cleaned_data["new_pin"])
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        # Leavers are switched off, so their sales keep their name.
        return False
