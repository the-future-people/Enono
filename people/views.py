from django.core.exceptions import ValidationError as BadPin
from django.db import transaction
from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from business.models import Branch

from .auth import (
    DeviceAuthentication,
    IsApprovedDevice,
    IsOwner,
    approvers_at,
    check_approver,
    check_pin_sign_in,
    check_sign_in,
    staff_at,
)
from .models import Device, DeviceSession, StaffHelp, check_sign_in_pin, new_token


class SignInInput(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class DeviceInput(serializers.Serializer):
    name = serializers.CharField(max_length=60)
    kind = serializers.ChoiceField(Device.Kind.choices)
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.filter(is_active=True))


class PinInput(serializers.Serializer):
    user = serializers.IntegerField()
    pin = serializers.CharField(max_length=20)


class HelpInput(serializers.Serializer):
    manager = serializers.IntegerField()
    managerPin = serializers.CharField(max_length=20)
    user = serializers.IntegerField()
    # Left out to only check the manager's PIN.
    action = serializers.ChoiceField(StaffHelp.Action.choices, required=False)
    newPin = serializers.CharField(max_length=20, default="")


def read(serializer, request):
    data = serializer(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


def user_json(user):
    return {
        "id": user.pk,
        "username": user.username,
        "name": user.display_name,
        "role": user.role,
    }


def device_json(device):
    """What an approved device shows before anyone signs in."""

    def person(user):
        return {
            "id": user.pk,
            "name": user.first_name or user.display_name,
            "role": user.role,
            "picture": user.picture,
        }

    return {
        "name": device.name,
        "kind": device.kind,
        "branch": device.branch.name,
        "staff": [
            person(user) | {"hasPin": bool(user.sign_in_pin), "locked": user.pin_locked}
            for user in staff_at(device)
        ],
        "managers": [person(user) for user in approvers_at(device.branch)],
    }


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def sign_in(request):
    """The owner's sign-in. Staff use a PIN on an approved device."""
    user = check_sign_in(request, **read(SignInInput, request))
    return Response({"token": DeviceSession.start(user), "user": user_json(user)})


@api_view(["POST"])
def sign_out(request):
    request.auth.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET", "POST"])
@permission_classes([IsOwner])
def devices(request):
    """The branches a device can belong to, and approving the device that asks."""
    if request.method == "GET":
        branches = Branch.objects.filter(is_active=True)
        return Response({"branches": [{"id": b.pk, "name": b.name} for b in branches]})
    token, token_hash = new_token()
    device = Device.objects.create(
        **read(DeviceInput, request), token_hash=token_hash, approved_by=request.user
    )
    return Response({"token": token, "device": device_json(device)})


@api_view(["GET"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsApprovedDevice])
def device(request):
    return Response(device_json(request.auth))


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsApprovedDevice])
def device_sign_in(request):
    data = read(PinInput, request)
    user = check_pin_sign_in(request.auth, data["user"], data["pin"])
    return Response({"token": DeviceSession.start(user, request.auth), "user": user_json(user)})


@api_view(["POST"])
@authentication_classes([DeviceAuthentication])
@permission_classes([IsApprovedDevice])
def device_help(request):
    """A manager unlocks someone at the till, or lets them pick a new PIN."""
    data = read(HelpInput, request)
    manager = check_approver(request.auth.branch, data["manager"], data["managerPin"])
    action = data.get("action")
    if not action:
        return Response({"ok": True})
    with transaction.atomic():
        person = (
            staff_at(request.auth).select_for_update(of=("self",)).filter(pk=data["user"]).first()
        )
        if not person:
            raise ValidationError("That person can't sign in on this device.")
        if action == StaffHelp.Action.NEW_PIN:
            try:
                check_sign_in_pin(data["newPin"])
            except BadPin as error:
                raise ValidationError(error.message) from error
            person.set_sign_in_pin(data["newPin"])
        else:
            person.unlock()
        person.save(update_fields=["sign_in_pin", "failed_sign_ins", "pin_locked"])
        StaffHelp.objects.create(action=action, person=person, manager=manager, device=request.auth)
    return Response({"ok": True})
