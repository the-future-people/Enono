from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.contrib.auth.models import Group
from django.core.validators import RegexValidator

from .models import Device, StaffHelp, User, check_sign_in_pin

admin.site.unregister(Group)
admin.site.site_header = "Enono"
admin.site.site_title = "Enono"
admin.site.index_title = "Owner settings"


def pin_field(label, validator, help_text):
    return forms.CharField(
        label=label,
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "off", "inputmode": "numeric"}),
        validators=[validator],
        help_text=f"{help_text} Leave empty to keep the current one.",
    )


class PinFields(forms.Form):
    new_sign_in_pin = pin_field(
        "New sign-in PIN",
        check_sign_in_pin,
        "4 digits, to sign in at the till. A manager can also set it there.",
    )
    new_pin = pin_field(
        "New manager PIN",
        RegexValidator(r"^\d{6}$", "Use exactly 6 digits."),
        "6 digits. For managers and owners, to approve cancelled orders and help staff sign in.",
    )


class StaffForm(PinFields, UserChangeForm):
    pass


class NewStaffForm(PinFields, AdminUserCreationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only the owner needs a password.
        self.fields["usable_password"].initial = "false"


@admin.register(User)
class StaffAdmin(UserAdmin):
    form = StaffForm
    add_form = NewStaffForm
    list_display = [
        "username",
        "first_name",
        "last_name",
        "role",
        "branch",
        "pin_locked",
        "is_active",
    ]
    list_filter = ["role", "branch", "is_active"]
    fieldsets = [
        (None, {"fields": ["username", "password"]}),
        ("Person", {"fields": ["first_name", "last_name", "picture"]}),
        ("Work", {"fields": ["role", "branch", "is_active"]}),
        ("Signing in at the till", {"fields": ["new_sign_in_pin", "pin_locked", "new_pin"]}),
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
                    "new_sign_in_pin",
                    "new_pin",
                    "usable_password",
                    "password1",
                    "password2",
                ]
            },
        ),
    ]
    filter_horizontal = []

    def save_model(self, request, obj, form, change):
        if "pin_locked" in form.changed_data and not obj.pin_locked:
            obj.unlock()
        if form.cleaned_data.get("new_sign_in_pin"):
            obj.set_sign_in_pin(form.cleaned_data["new_sign_in_pin"])
        if form.cleaned_data.get("new_pin"):
            obj.set_pin(form.cleaned_data["new_pin"])
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        # Leavers are switched off, so their sales keep their name.
        return False


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    """Devices are approved on the device itself. Here the owner can rename or remove them."""

    list_display = ["name", "kind", "branch", "is_active", "approved_by", "approved_at"]
    list_filter = ["branch", "kind", "is_active"]
    fields = ["name", "kind", "branch", "is_active", "approved_by", "approved_at"]
    readonly_fields = ["approved_by", "approved_at"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StaffHelp)
class StaffHelpAdmin(admin.ModelAdmin):
    list_display = ["created_at", "person", "action", "manager", "device"]
    list_filter = ["action", "device"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
