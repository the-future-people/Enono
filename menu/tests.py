from django.test import TestCase

from business.models import Branch
from people.models import User

from .models import Category, Extra, MenuItem


class MenuAdminTests(TestCase):
    def test_owner_types_prices_in_cedis(self):
        owner = User.objects.create_superuser("boss", password="long-enough-pw")
        self.client.force_login(owner)
        category = Category.objects.create(name="Rice")
        response = self.client.post(
            "/admin/menu/menuitem/add/",
            {
                "category": category.pk,
                "name": "Jollof",
                "price": "35.50",
                "position": 0,
                "is_active": "on",
                "options-TOTAL_FORMS": 1,
                "options-INITIAL_FORMS": 0,
                "options-0-name": "Chicken",
                "options-0-extra": "5",
                "options-0-position": 0,
            },
        )
        self.assertEqual(response.status_code, 302)
        item = MenuItem.objects.get()
        self.assertEqual((item.price, item.options.get().extra), (3550, 500))
        self.assertEqual(item.picture, "")
        page = self.client.get(f"/admin/menu/menuitem/{item.pk}/change/")
        self.assertContains(page, 'value="35.50"')

    def test_owner_adds_an_extra(self):
        self.client.force_login(User.objects.create_superuser("boss", password="long-enough-pw"))
        form = {"name": "Salad", "price": "5", "position": 0, "is_active": "on"}
        self.assertEqual(self.client.post("/admin/menu/extra/add/", form).status_code, 302)
        self.assertEqual(str(Extra.objects.get()), "Salad, GH₵ 5.00")


class SoldOutTests(TestCase):
    def test_sold_out_is_per_branch(self):
        osu, tema = (Branch.objects.create(name=n) for n in ("Osu", "Tema"))
        item = MenuItem.objects.create(
            category=Category.objects.create(name="Rice"), name="Jollof", price=3500
        )
        item.sold_out_at.add(osu)
        self.assertFalse(tema.sold_out_items.exists())
