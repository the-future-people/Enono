import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.utils import timezone

from business.models import Branch

SESSION_LENGTH = timedelta(hours=16)


class StaffManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra):
        extra["role"] = User.Role.OWNER
        extra.setdefault("branch", Branch.objects.filter(is_active=True).order_by("pk").first())
        return super().create_superuser(username, email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "owner"
        MANAGER = "manager"
        CASHIER = "cashier"
        KITCHEN = "kitchen"

    role = models.CharField(max_length=10, choices=Role, default=Role.CASHIER)
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="staff",
        help_text="Where this person works. Needed before they can use the till.",
    )
    pin = models.CharField(max_length=128, blank=True, editable=False)
    failed_logins = models.PositiveSmallIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    # Counted apart from sign-ins, so wrong PINs at a till can't lock a manager out of their own.
    failed_pins = models.PositiveSmallIntegerField(default=0, editable=False)
    pin_locked_until = models.DateTimeField(null=True, blank=True, editable=False)

    objects = StaffManager()

    def __str__(self):
        return self.display_name

    def save(self, *args, **kwargs):
        # The role alone decides who reaches the owner's admin pages.
        self.is_staff = self.is_superuser = self.role == self.Role.OWNER
        if kwargs.get("update_fields") and "role" in kwargs["update_fields"]:
            kwargs["update_fields"] = {*kwargs["update_fields"], "is_staff", "is_superuser"}
        super().save(*args, **kwargs)

    def set_pin(self, pin):
        self.pin = make_password(pin)
        self.failed_pins = 0
        self.pin_locked_until = None

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    @property
    def is_manager(self):
        return self.role in {self.Role.OWNER, self.Role.MANAGER}

    @property
    def can_sell(self):
        return self.role != self.Role.KITCHEN


class DeviceSession(models.Model):
    """A signed-in till, tablet or phone. Only a hash of its token is stored."""

    token_hash = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="device_sessions")
    # Changes with the password, so a new password signs every device out.
    password_stamp = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def start(cls, user):
        now = timezone.now()
        cls.objects.filter(user=user, expires_at__lte=now).delete()
        token = secrets.token_urlsafe(32)
        cls.objects.create(
            token_hash=cls.hash(token),
            user=user,
            password_stamp=user.get_session_auth_hash(),
            expires_at=now + SESSION_LENGTH,
        )
        return token
