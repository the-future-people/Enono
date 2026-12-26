from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Our own user from the first migration, because Django can't easily swap it in later."""
