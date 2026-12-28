from datetime import timedelta

from django.contrib.auth import authenticate
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.hashers import check_password
from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission

from .models import DeviceSession, User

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
    """Return the user, or raise a message the till can show."""
    user = authenticate(request, username=username, password=password)
    if user:
        return user
    account = User.objects.filter(username=username).first()
    if account and _is_locked(account.locked_until):
        raise ValidationError("Too many wrong passwords. Try again in 5 minutes.")
    raise ValidationError("That username and password don't match.")


def approvers_at(branch):
    """Managers of this branch and owners who have set a PIN."""
    return User.objects.filter(
        Q(role=User.Role.MANAGER, branch=branch) | Q(role=User.Role.OWNER), is_active=True
    ).exclude(pin="")


def approver_for(user, approver_id, pin):
    """Who approves a cancellation: a manager for themselves, or one typing a PIN at the till."""
    if user.is_manager:
        return user
    approver = approvers_at(user.branch).filter(pk=approver_id).first()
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


class TokenAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        parts = get_authorization_header(request).decode("latin-1").split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        session = (
            DeviceSession.objects.select_related("user__branch")
            .filter(token_hash=DeviceSession.hash(parts[1]), expires_at__gt=timezone.now())
            .first()
        )
        if (
            not session
            or not session.user.is_active
            or not constant_time_compare(
                session.password_stamp, session.user.get_session_auth_hash()
            )
        ):
            raise AuthenticationFailed("Please sign in again.")
        return session.user, session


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
