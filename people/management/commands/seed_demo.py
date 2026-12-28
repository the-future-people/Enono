import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from business.models import Branch
from menu.models import Category, MenuItem
from people.models import User

# The sample menu from the mockup. Prices are in cedis.
MENU = {
    "Rice": [
        ("Jollof rice", 45, "tomato_rice", ["Chicken", "Fish", "Egg"]),
        ("Waakye", 40, "waakye", ["Egg", "Fish", "Beef"]),
        ("Plain rice and stew", 38, "white_rice", ["Chicken", "Fish"]),
    ],
    "Swallow": [
        ("Banku and tilapia", 70, "grilled_fish", []),
        ("Fufu and light soup", 60, "soup", ["Goat", "Chicken"]),
    ],
    "Sides": [("Kelewele", 20, "plantain", []), ("Coleslaw", 10, "salad", [])],
    "Drinks": [
        ("Sobolo", 10, "red_drink", []),
        ("Bottled water", 5, "water", []),
        ("Malt", 12, "dark_drink", []),
    ],
}
STAFF = [
    ("yaw", "Yaw", "Boateng", User.Role.CASHIER),
    ("efua", "Efua", "Mensah", User.Role.MANAGER),
    ("kwame", "Kwame", "Asare", User.Role.KITCHEN),
]


class Command(BaseCommand):
    help = "Add the mockup's sample menu and staff, for trying Enono on your own computer."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Sample data is only for local work, with DEBUG=1.")
        if MenuItem.objects.exists() or User.objects.filter(username__in=[s[0] for s in STAFF]):
            self.stdout.write("There is already a menu or sample staff, so nothing was added.")
            return
        branch = Branch.objects.order_by("pk").first()
        for place, (name, items) in enumerate(MENU.items()):
            category = Category.objects.create(name=name, position=place)
            for position, (item, price, picture, options_) in enumerate(items):
                row = MenuItem.objects.create(
                    category=category,
                    name=item,
                    price=price * 100,
                    picture=picture,
                    position=position,
                )
                for order, option in enumerate(options_):
                    row.options.create(name=option, position=order)
        MenuItem.objects.get(name="Plain rice and stew").sold_out_at.add(branch)

        password = f"enono-{secrets.randbelow(9000) + 1000}"
        pin = f"{secrets.randbelow(900_000) + 100_000}"
        for username, first, last, role in STAFF:
            user = User(
                username=username, first_name=first, last_name=last, role=role, branch=branch
            )
            user.set_password(password)
            if role == User.Role.MANAGER:
                user.set_pin(pin)
            user.save()
        if not User.objects.filter(role=User.Role.OWNER).exists():
            User.objects.create_superuser("owner", password=password)
            self.stdout.write("Added an owner too. Username owner, with the password below.")
        self.stdout.write(
            "Added the sample menu and three sample staff.\n"
            "  yaw    cashier\n"
            f"  efua   manager, PIN {pin}\n"
            "  kwame  kitchen\n"
            f"  Password for all three: {password}"
        )
