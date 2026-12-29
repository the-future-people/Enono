from datetime import timedelta

from django.contrib.auth import authenticate
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import AnonymousUser
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission

from .models import Device, DeviceSession, User, hash_token

MAX_MISSES = 5
LOCK_LENGTH = timedelta(minutes=5)
PIN_LOCK_LENGTH = timedelta(minutes=15)


def _count_miss(user, counter, lock, length):
    """Add a miss in the database itself, so guesses sent together all count."""
    row = User.objects.filter(pk=user.pk)
    row.update(**{counter: F(counter) + 1})
    row.filter(**{f"{counter}__gte": MAX_MISSES}).update(
        **{counter: 0, lock: timezone.now() + length}
    )


def _is_locked(until):
    return bool(until and until > timezone.now())


class LockoutBackend(ModelBackend):
    """Password sign-in that locks an account for a while after repeated misses.

    Used by the till and by the admin pages alike.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        account = User.objects.filter(username=username).first()
        if account and _is_locked(account.locked_until):
            return None
        user = super().authenticate(request, username=username, password=password, **kwargs)
        if user:
            if user.failed_logins or user.locked_until:
                User.objects.filter(pk=user.pk).update(failed_logins=0, locked_until=None)
        elif account:
            _count_miss(account, "failed_logins", "locked_until", LOCK_LENGTH)
        return user


def check_sign_in(request, username, password):
    """Return the owner, or raise a message the till can show."""
    user = authenticate(request, username=username, password=password)
    if user and user.role != User.Role.OWNER:
        raise ValidationError("Only the owner signs in here. Staff tap their name and enter a PIN.")
    if user:
        return user
    account = User.objects.filter(username=username).first()
    if account and _is_locked(account.locked_until):
        raise ValidationError("Too many wrong passwords. Try again in 5 minutes.")
    raise ValidationError("That username and password don't match.")


def staff_at(device):
    """Whose names a device shows. The owner uses a password instead."""
    staff = User.objects.filter(branch=device.branch, is_active=True).exclude(role=User.Role.OWNER)
    if device.kind == Device.Kind.KITCHEN:
        staff = staff.filter(role__in=[User.Role.KITCHEN, User.Role.MANAGER])
    return staff.order_by("first_name", "last_name", "username")


LOCKED = "Locked. Ask a manager to unlock you."


def check_pin_sign_in(device, user_id, pin):
    """Return who signed in with this PIN, or raise a message the till can show."""
    # The row stays locked while it is checked, so guesses sent together all count.
    with transaction.atomic():
        user = staff_at(device).select_for_update(of=("self",)).filter(pk=user_id).first()
        if not user:
            raise ValidationError("You can't sign in on this device.")
        if user.pin_locked:
            raise ValidationError(LOCKED)
        if not user.sign_in_pin:
            raise ValidationError("You need a PIN first. Ask a manager.")
        right = check_password(pin, user.sign_in_pin)
        user.failed_sign_ins = 0 if right else user.failed_sign_ins + 1
        user.pin_locked = user.failed_sign_ins >= MAX_MISSES
        user.save(update_fields=["failed_sign_ins", "pin_locked"])
    if right:
        return user
    if user.pin_locked:
        raise ValidationError(LOCKED)
    left = MAX_MISSES - user.failed_sign_ins
    raise ValidationError(f"Wrong PIN. {left} {'try' if left == 1 else 'tries'} left.")


def approvers_at(branch):
    """Managers of this branch and owners who have set a PIN."""
    return User.objects.filter(
        Q(role=User.Role.MANAGER, branch=branch) | Q(role=User.Role.OWNER), is_active=True
    ).exclude(pin="")


def approver_for(user, approver_id, pin):
    """Who approves something: a manager for themselves, or one typing a PIN at the till."""
    if user.is_manager:
        return user
    return check_approver(user.branch, approver_id, pin)


def check_approver(branch, approver_id, pin):
    """The manager or owner this PIN belongs to."""
    approver = approvers_at(branch).filter(pk=approver_id).first()
    if not approver:
        raise PermissionDenied("A manager needs to approve this.")
    if _is_locked(approver.pin_locked_until):
        raise ValidationError("Too many wrong PINs. Try again in 15 minutes.")
    if not check_password(pin, approver.pin):
        _count_miss(approver, "failed_pins", "pin_locked_until", PIN_LOCK_LENGTH)
        raise ValidationError("That PIN is wrong.")
    if approver.failed_pins or approver.pin_locked_until:
        User.objects.filter(pk=approver.pk).update(failed_pins=0, pin_locked_until=None)
    return approver


def _token(request, kind):
    parts = get_authorization_header(request).decode("latin-1").split()
    return parts[1] if len(parts) == 2 and parts[0].lower() == kind else None


class DeviceAuthentication(BaseAuthentication):
    """An approved device with nobody signed in yet. request.auth is the device."""

    def authenticate_header(self, request):
        return "Device"

    def authenticate(self, request):
        token = _token(request, "device")
        if not token:
            return None
        device = (
            Device.objects.select_related("branch")
            .filter(token_hash=hash_token(token), is_active=True, branch__is_active=True)
            .first()
        )
        if not device:
            raise AuthenticationFailed("The owner needs to approve this device.")
        return AnonymousUser(), device


class IsApprovedDevice(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.auth, Device)


class TokenAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        token = _token(request, "bearer")
        if not token:
            return None
        session = (
            DeviceSession.objects.select_related("user__branch", "device")
            .filter(token_hash=hash_token(token), expires_at__gt=timezone.now())
            .first()
        )
        if not session or not session.is_good:
            raise AuthenticationFailed("Please sign in again.")
        return session.user, session


class IsOwner(BasePermission):
    message = "Only the owner can do this."

    def has_permission(self, request, view):
        return request.user.is_authenticated and request.user.role == User.Role.OWNER


class WorksAtBranch(BasePermission):
    message = "The owner needs to set your branch first."

    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.branch_id)


class CanSell(WorksAtBranch):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        self.message = "Kitchen staff can't use the till."
        return request.user.can_sell


class RunsTheDay(CanSell):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        self.message = "Only a manager or the owner can do this."
        return request.user.is_manager
