import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from business.models import Branch

SESSION_LENGTH = timedelta(hours=16)


def check_sign_in_pin(pin):
    """Refuse anything but 4 digits, and runs such as 1111, 1234 and 4321."""
    if not (len(pin) == 4 and pin.isascii() and pin.isdigit()):
        raise ValidationError("Use exactly 4 digits.")
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:], strict=False)}
    if len(steps) == 1 and steps <= {-1, 0, 1}:
        raise ValidationError("Too easy to guess. Pick another.")


def new_token():
    """A random token, and the hash of it that is stored."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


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

    class Picture(models.TextChoices):
        """Shown beside a name, so nobody has to read to find theirs. The frontend draws them."""

        PINEAPPLE = "pineapple"
        PEPPER = "pepper"
        FISH = "fish"
        TOMATO = "tomato"
        CORN = "corn"
        EGG = "egg"
        PLANTAIN = "plantain"
        SOBOLO = "sobolo"

    role = models.CharField(max_length=10, choices=Role, default=Role.CASHIER)
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="staff",
        help_text="Where this person works. Needed before they can use the till.",
    )
    picture = models.CharField(
        max_length=10,
        choices=Picture,
        blank=True,
        help_text="Shown beside their name. Leave empty to get one nobody else has, if there is.",
    )
    # What staff type to sign in on an approved device.
    sign_in_pin = models.CharField(max_length=128, blank=True, editable=False)
    failed_sign_ins = models.PositiveSmallIntegerField(default=0, editable=False)
    pin_locked = models.BooleanField(
        "locked out",
        default=False,
        help_text="Set after 5 wrong sign-in PINs. A manager can also clear it at the till.",
    )
    # What managers and owners type to approve something at a till.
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
        if not self.picture and not kwargs.get("update_fields"):
            self.picture = self._free_picture()
        super().save(*args, **kwargs)

    def _free_picture(self):
        """The picture the fewest colleagues have."""
        used = list(
            User.objects.filter(branch=self.branch, is_active=True).values_list(
                "picture", flat=True
            )
        )
        return min(self.Picture.values, key=used.count)

    def set_sign_in_pin(self, pin):
        self.sign_in_pin = make_password(pin)
        self.unlock()

    def unlock(self):
        self.failed_sign_ins = 0
        self.pin_locked = False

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


class Device(models.Model):
    """A till, tablet or phone the owner approved. Sign-in PINs work nowhere else."""

    class Kind(models.TextChoices):
        TILL = "till"
        KITCHEN = "kitchen", "Kitchen screen"

    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.TILL)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="devices")
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    is_active = models.BooleanField(
        "approved",
        default=True,
        help_text="Untick to remove this device. Whoever is signed in there is signed out at once.",
    )
    approved_by = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name="+", editable=False
    )
    approved_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-approved_at"]

    def __str__(self):
        return self.name


class StaffHelp(models.Model):
    """A record of each time a manager unlocked someone or changed their sign-in PIN."""

    class Action(models.TextChoices):
        UNLOCK = "unlock", "Unlocked"
        NEW_PIN = "new_pin", "Set a new PIN"

    action = models.CharField(max_length=10, choices=Action)
    person = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    manager = models.ForeignKey(User, on_delete=models.PROTECT, related_name="+")
    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField("when", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "PIN change"

    def __str__(self):
        return f"{self.get_action_display()}: {self.person}"


class DeviceSession(models.Model):
    """Someone signed in on a till, tablet or phone. Only a hash of its token is stored."""

    token_hash = models.CharField(max_length=64, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="device_sessions")
    # Empty when the owner signed in with a password, which needs no approved device.
    device = models.ForeignKey(Device, on_delete=models.CASCADE, null=True, related_name="sessions")
    # Changes with the password or PIN they signed in with, so a new one signs them out.
    password_stamp = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    @staticmethod
    def stamp(user, device):
        if device:
            return salted_hmac(
                "enono.sign-in-pin", user.sign_in_pin, algorithm="sha256"
            ).hexdigest()
        return user.get_session_auth_hash()

    @classmethod
    def start(cls, user, device=None):
        now = timezone.now()
        cls.objects.filter(user=user, expires_at__lte=now).delete()
        token, token_hash = new_token()
        cls.objects.create(
            token_hash=token_hash,
            user=user,
            device=device,
            password_stamp=cls.stamp(user, device),
            expires_at=now + SESSION_LENGTH,
        )
        return token

    @property
    def is_good(self):
        # Only the owner may be signed in without an approved device.
        place_is_good = self.device.is_active if self.device else self.user.role == User.Role.OWNER
        return (
            self.user.is_active
            and place_is_good
            and constant_time_compare(self.password_stamp, self.stamp(self.user, self.device))
        )
