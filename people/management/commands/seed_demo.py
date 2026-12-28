import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from business.models import Branch
from menu.models import Category, Extra, MenuItem
from people.models import User, check_sign_in_pin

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

# Prices are in cedis. The real ones come from the eatery.
EXTRAS = [
    ("Shito", 0, ["Jollof rice", "Waakye", "Plain rice and stew", "Banku and tilapia"]),
    ("Gari", 0, ["Waakye"]),
    ("Pepper", 0, ["Banku and tilapia"]),
    ("Salad", 5, ["Jollof rice", "Waakye", "Plain rice and stew"]),
    ("Spaghetti", 5, ["Waakye"]),
    ("Extra egg", 5, ["Jollof rice", "Waakye", "Plain rice and stew"]),
    ("Plantain", 8, ["Jollof rice", "Plain rice and stew"]),
    ("Wele", 8, ["Waakye"]),
]


def random_pin():
    while True:
        pin = f"{secrets.randbelow(10_000):04}"
        try:
            check_sign_in_pin(pin)
        except ValidationError:
            continue
        return pin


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
            self.stdout.write("There is already a menu or sample staff, so none was added.")
            self.add_extras()
            self.give_pins()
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
        self.add_extras()
        MenuItem.objects.get(name="Plain rice and stew").sold_out_at.add(branch)

        password = f"enono-{secrets.randbelow(9000) + 1000}"
        for username, first, last, role in STAFF:
            user = User(
                username=username, first_name=first, last_name=last, role=role, branch=branch
            )
            user.set_unusable_password()
            user.save()
        if not User.objects.filter(role=User.Role.OWNER).exists():
            User.objects.create_superuser("owner", password=password)
            self.stdout.write(f"Added an owner too. Username owner, password {password}")
        self.stdout.write("Added the sample menu and three sample staff.")
        self.give_pins()

    def add_extras(self):
        """Give the sample dishes that are on the menu something to add, if there is nothing yet."""
        if Extra.objects.exists():
            return
        for position, (name, price, dishes) in enumerate(EXTRAS):
            if items := MenuItem.objects.filter(name__in=dishes):
                extra = Extra.objects.create(name=name, price=price * 100, position=position)
                extra.items.set(items)
        self.stdout.write(f"Added {Extra.objects.count()} sample extras, such as shito.")

    def give_pins(self):
        """Give the sample staff PINs, unless they have them, and show them this once."""
        for user in User.objects.filter(username__in=[s[0] for s in STAFF], sign_in_pin=""):
            pin = random_pin()
            user.set_sign_in_pin(pin)
            line = f"  {user.first_name:<6} {user.role:<8} sign-in PIN {pin}"
            if user.role == User.Role.MANAGER:
                manager_pin = f"{secrets.randbelow(900_000) + 100_000}"
                user.set_pin(manager_pin)
                line += f", new manager PIN {manager_pin}"
            user.save()
            self.stdout.write(line)
