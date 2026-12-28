import os

from django.core.management.base import BaseCommand, CommandError

from people.models import User


class Command(BaseCommand):
    help = (
        "Create the owner from OWNER_USERNAME and OWNER_PASSWORD. Does nothing once there is "
        "an owner, so it can run on every deploy."
    )

    def handle(self, *args, **options):
        if User.objects.filter(role=User.Role.OWNER).exists():
            self.stdout.write("There is already an owner.")
            return
        username = os.environ.get("OWNER_USERNAME")
        password = os.environ.get("OWNER_PASSWORD")
        if not (username and password):
            self.stdout.write("Set OWNER_USERNAME and OWNER_PASSWORD to create the owner.")
            return
        if len(password) < 10:
            raise CommandError("OWNER_PASSWORD must be at least 10 characters.")
        User.objects.create_superuser(username, password=password)
        self.stdout.write(f"Created the owner, {username}.")
