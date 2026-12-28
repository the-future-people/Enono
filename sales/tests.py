import uuid
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from business.models import Branch, Business
from menu.models import Category, Extra, MenuItem
from people.models import Device, DeviceSession, User

from .models import Cancellation, Day, Order, OrderEvent, Payment, Shift

PIN = "482913"


class SalesTestCase(TestCase):
    def setUp(self):
        self.branch = Branch.objects.get()
        self.yaw = self.person("yaw", "cashier")
        self.akosua = self.person("akosua", "cashier")
        self.efua = self.person("efua", "manager")
        self.efua.set_pin(PIN)
        self.efua.save()
        self.kwame = self.person("kwame", "kitchen")
        self.device = Device.objects.create(
            name="Till", branch=self.branch, approved_by=self.person("boss", "owner")
        )
        self.jollof = MenuItem.objects.create(
            category=Category.objects.create(name="Rice"), name="Jollof rice", price=4000
        )
        self.chicken = self.jollof.options.create(name="Chicken", extra=500)

    def person(self, name, role):
        return User.objects.create_user(name, password="x", role=role, branch=self.branch)

    def call(self, user, method, path, data=None):
        client = APIClient()
        token = DeviceSession.start(user, None if user.role == "owner" else self.device)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return getattr(client, method)(f"/api/{path}", data, format="json")

    def ok(self, user, method, path, data=None):
        response = self.call(user, method, path, data)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def refused(self, user, method, path, data=None, status=400):
        response = self.call(user, method, path, data)
        self.assertEqual(response.status_code, status, response.data)
        return str(response.data)

    def open_shift(self, user, opening_float=20000):
        data = {"id": str(uuid.uuid4()), "openingFloat": opening_float}
        return self.ok(user, "post", "shifts", data)["id"]

    def sale(self, shift, **changes):
        """One jollof with chicken, GH₵ 45, paid in cash."""
        return {
            "id": str(uuid.uuid4()),
            "shift": shift,
            "number": 1,
            "service": "takeaway",
            "name": "",
            "note": "",
            "lines": [
                {
                    "item": self.jollof.pk,
                    "optionId": self.chicken.pk,
                    "name": "Jollof rice",
                    "option": "Chicken",
                    "unitPrice": 4500,
                    "quantity": 1,
                }
            ],
            "total": 4500,
            "placedAt": timezone.now().isoformat(),
            "payments": [{"method": "cash", "amount": 4500, "given": 5000}],
        } | changes

    def sell(self, user, shift, **changes):
        return self.ok(user, "post", "orders", self.sale(shift, **changes))


class SellingTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)

    def test_sale_keeps_its_price_and_tax(self):
        self.sell(self.yaw, self.shift)
        order = Order.objects.get()
        self.assertEqual((order.total, order.net, order.review), (4500, 3749, ""))
        self.assertEqual([tax["amount"] for tax in order.taxes], [563, 94, 94])
        MenuItem.objects.update(price=9900)
        self.assertEqual(order.lines.get().unit_price, 4500)

    def test_sending_a_sale_twice_records_it_once(self):
        sale = self.sale(self.shift)
        first = self.ok(self.yaw, "post", "orders", sale)
        self.assertEqual(self.ok(self.yaw, "post", "orders", sale), first)
        self.assertEqual((Order.objects.count(), Payment.objects.count()), (1, 1))

    def test_cash_and_mobile_money_together(self):
        payments = [{"method": "cash", "amount": 2000}, {"method": "momo", "amount": 2500}]
        data = self.sell(self.yaw, self.shift, payments=payments)
        self.assertEqual([p["amount"] for p in data["payments"]], [2000, 2500])

    def test_payments_must_match_the_total(self):
        short = [{"method": "cash", "amount": 4000}]
        self.refused(self.yaw, "post", "orders", self.sale(self.shift, payments=short))
        self.refused(self.yaw, "post", "orders", self.sale(self.shift, payments=[]))
        self.assertFalse(Order.objects.exists())

    def test_two_tills_never_share_a_number(self):
        other = self.open_shift(self.akosua)
        self.assertEqual(self.sell(self.yaw, self.shift)["number"], 1)
        quiet = self.sell(self.akosua, other)
        self.assertEqual((quiet["number"], quiet["review"]), (2, ""))
        shown = self.sell(self.akosua, other, numberShown=True)
        self.assertEqual(shown["number"], 3)
        self.assertIn("receipt may say order 1", shown["review"])
        self.assertEqual(self.ok(self.yaw, "get", "start")["nextNumber"]["number"], 4)

    def test_numbers_start_again_each_day(self):
        Shift.objects.update(opened_at=timezone.now() - timedelta(days=2))
        before = (timezone.now() - timedelta(days=1)).isoformat()
        self.assertEqual(self.sell(self.yaw, self.shift, placedAt=before)["number"], 1)
        self.assertEqual(self.sell(self.yaw, self.shift)["number"], 1)

    def test_no_tax_when_not_registered(self):
        Business.objects.update_or_create(pk=1, defaults={"vat_registered": False})
        self.sell(self.yaw, self.shift)
        self.assertEqual((Order.objects.get().net, Order.objects.get().taxes), (4500, []))

    def test_tax_added_on_top(self):
        Business.objects.update_or_create(pk=1, defaults={"prices_include_tax": False})
        payments = [{"method": "card", "amount": 5401}]
        self.sell(self.yaw, self.shift, total=5401, payments=payments)
        order = Order.objects.get()
        self.assertEqual((order.net, order.total, order.review), (4500, 5401, ""))

    def test_sale_from_an_old_menu_is_kept_and_marked(self):
        MenuItem.objects.update(price=5000)
        data = self.sell(self.yaw, self.shift)
        self.assertEqual(data["total"], 4500)
        self.assertIn("Jollof rice was not sold at its menu price", data["review"])

    def test_wrong_total_is_kept_and_marked(self):
        payments = [{"method": "cash", "amount": 4000}]
        data = self.sell(self.yaw, self.shift, total=4000, payments=payments)
        self.assertEqual(data["total"], 4000)
        self.assertIn("differs", data["review"])

    def test_till_clock_in_the_future_is_corrected(self):
        self.sell(self.yaw, self.shift, placedAt=(timezone.now() + timedelta(days=400)).isoformat())
        self.assertEqual(Order.objects.get().day.date, timezone.localdate())

    def test_who_can_sell(self):
        self.refused(self.akosua, "post", "orders", self.sale(self.shift), status=404)
        self.refused(self.kwame, "post", "orders", self.sale(self.shift), status=403)

    def test_kitchen_sees_no_money(self):
        self.sell(self.yaw, self.shift, name="Table 3")
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual(seen["name"], "Table 3")
        self.assertFalse({"total", "payments", "taxes"} & seen.keys())
        self.assertNotIn("total", seen["lines"][0])
        self.assertNotIn("menu", self.ok(self.kwame, "get", "start"))

    def test_another_branch_sees_nothing(self):
        order = self.sell(self.yaw, self.shift)
        User.objects.filter(pk=self.efua.pk).update(branch=Branch.objects.create(name="Tema"))
        self.efua.refresh_from_db()
        self.assertEqual(self.ok(self.efua, "get", "orders"), [])
        path = f"orders/{order['id']}/cancel"
        self.refused(self.efua, "post", path, {"reason": "Wrong order"}, status=404)

    def test_kitchen_cooks_and_the_till_hands_over(self):
        path = f"orders/{self.sell(self.yaw, self.shift)['id']}/status"
        self.refused(self.yaw, "post", path, {"status": "preparing"}, status=403)
        self.refused(self.kwame, "post", path, {"status": "ready"})
        for _ in range(2):  # A second tap on a slow connection changes nothing.
            self.ok(self.kwame, "post", path, {"status": "preparing"})
        self.ok(self.kwame, "post", path, {"status": "ready"})
        self.ok(self.yaw, "post", path, {"status": "completed"})
        self.assertEqual(Order.objects.get().events.count(), 4)

    def test_a_cook_can_put_an_order_back(self):
        path = f"orders/{self.sell(self.yaw, self.shift)['id']}/status"
        back_to_start = {"status": "accepted", "back": True}
        back_to_cooking = {"status": "preparing", "back": True}
        self.ok(self.kwame, "post", path, {"status": "preparing"})
        self.refused(self.yaw, "post", path, back_to_start, status=403)
        self.refused(self.kwame, "post", path, {"status": "accepted"}, status=403)
        for _ in range(2):
            data = self.ok(self.kwame, "post", path, back_to_start)
        self.assertEqual(data["status"], "accepted")
        self.ok(self.kwame, "post", path, {"status": "preparing"})
        self.ok(self.kwame, "post", path, {"status": "ready"})
        self.refused(self.kwame, "post", path, {"status": "preparing"})
        self.refused(self.kwame, "post", path, back_to_start)
        self.ok(self.efua, "post", path, back_to_cooking)
        self.ok(self.kwame, "post", path, {"status": "ready"})
        self.ok(self.yaw, "post", path, {"status": "completed"})
        self.refused(self.kwame, "post", path, back_to_cooking)
        self.ok(self.kwame, "post", path, {"status": "ready", "back": True})
        steps = Order.objects.get().events.values_list("status", flat=True)
        self.assertEqual(
            " ".join(steps),
            "accepted preparing accepted preparing ready preparing ready completed ready",
        )

    def test_a_collected_order_goes_to_the_kitchens_history_for_the_day(self):
        path = f"orders/{self.sell(self.yaw, self.shift)['id']}/status"
        self.refused(self.kwame, "post", path, {"status": "completed"})
        for status in ("preparing", "ready", "completed"):
            data = self.ok(self.kwame, "post", path, {"status": status})
        event = Order.objects.get().events.last()
        self.assertEqual(data["collectedAt"], event.at)
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual((seen["status"], seen["collectedAt"]), ("completed", event.at))

        # Placed before midnight and collected after it still counts as today.
        day_before = timezone.localdate() - timedelta(days=1)
        Order.objects.update(day=Day.objects.create(branch=self.branch, date=day_before))
        self.assertEqual(len(self.ok(self.kwame, "get", "orders")), 1)
        OrderEvent.objects.update(at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.ok(self.kwame, "get", "orders"), [])

    def test_an_order_put_back_from_history_is_ready_again(self):
        path = f"orders/{self.sell(self.yaw, self.shift)['id']}/status"
        for status in ("preparing", "ready", "completed"):
            self.ok(self.kwame, "post", path, {"status": status})
        data = self.ok(self.kwame, "post", path, {"status": "ready", "back": True})
        self.assertEqual((data["status"], data["collectedAt"]), ("ready", ""))

    def test_the_kitchen_gets_a_picture_of_each_dish(self):
        MenuItem.objects.update(picture="waakye")
        self.sell(self.yaw, self.shift)
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual(seen["lines"][0]["picture"], "waakye")


class OrderDetailTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)
        self.shito = Extra.objects.create(name="Shito")
        self.salad = Extra.objects.create(name="Salad", price=500)
        self.jollof.extras.set([self.shito, self.salad])

    def with_extras(self, *extras, unit_price):
        sale = self.sale(self.shift)
        sale["lines"][0] |= {
            "unitPrice": unit_price,
            "quantity": 2,
            "extras": [{"id": e.pk, "name": e.name, "price": e.price} for e in extras],
        }
        total = unit_price * 2
        return sale | {"total": total, "payments": [{"method": "cash", "amount": total}]}

    def test_the_till_gets_extras_and_tables(self):
        Extra.objects.create(name="Gone", is_active=False).items.add(self.jollof)
        Branch.objects.update(table_count=3)
        start = self.ok(self.yaw, "get", "start")
        [item] = start["menu"][0]["items"]
        self.assertEqual([extra["name"] for extra in item["extras"]], ["Salad", "Shito"])
        self.assertEqual(start["tables"], ["1", "2", "3"])

    def test_extras_are_kept_with_the_sale(self):
        sale = self.with_extras(self.shito, self.salad, unit_price=5000)
        data = self.ok(self.yaw, "post", "orders", sale)
        self.assertEqual((data["total"], data["review"]), (10000, ""))
        self.salad.delete()
        [line] = self.ok(self.yaw, "get", "orders")[0]["lines"]
        self.assertEqual((line["extras"], line["extrasTotal"]), (["Shito", "Salad"], 1000))

    def test_an_extra_that_is_not_on_the_dish_is_marked(self):
        wele = Extra.objects.create(name="Wele", price=800)
        for extra, unit_price in ((wele, 5300), (self.salad, 4500)):
            sale = self.with_extras(extra, unit_price=unit_price)
            data = self.ok(self.yaw, "post", "orders", sale)
            self.assertIn("not sold at its menu price", data["review"])

    def test_the_kitchen_sees_the_table_and_extras_but_no_phone(self):
        sale = self.with_extras(self.shito, unit_price=4500)
        self.ok(self.yaw, "post", "orders", sale | {"table": "4", "phone": "0241234567"})
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual((seen["table"], seen["lines"][0]["extras"]), ("4", ["Shito"]))
        self.assertNotIn("0241234567", str(seen))
        self.assertNotIn("extrasTotal", seen["lines"][0])
        self.assertEqual(self.ok(self.yaw, "get", "orders")[0]["phone"], "0241234567")


class MomoTests(SalesTestCase):
    ID = "31846207715"

    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)

    def momo(self, **payment):
        payments = [{"method": "momo", "amount": 4500} | payment]
        return self.sale(self.shift, payments=payments)

    def approve(self, order, user=None, **data):
        data = {"order": order, "approver": self.efua.pk, "pin": PIN} | data
        return self.ok(user or self.yaw, "post", "momo/approve", data)["approval"]

    def test_the_id_is_kept_and_found_again(self):
        self.assertIsNone(self.ok(self.yaw, "post", "momo/check", {"reference": self.ID})["usedOn"])
        data = self.ok(self.yaw, "post", "orders", self.momo(reference=self.ID))
        self.assertEqual((data["payments"][0]["reference"], data["review"]), (self.ID, ""))
        used = self.ok(self.yaw, "post", "momo/check", {"reference": self.ID})["usedOn"]
        self.assertRegex(used, r"^order 1, today at \d{1,2}:\d\d [AP]M$")
        self.refused(self.yaw, "post", "momo/check", {"reference": "12 34"})
        self.refused(self.kwame, "post", "momo/check", {"reference": self.ID}, status=403)

    def test_a_till_that_does_not_ask_yet_can_still_sell(self):
        data = self.ok(self.yaw, "post", "orders", self.momo())
        self.assertEqual((data["payments"][0]["needsReference"], data["review"]), (False, ""))

    def test_a_repeated_id_from_offline_is_kept_and_marked(self):
        self.ok(self.yaw, "post", "orders", self.momo(reference=self.ID))
        data = self.ok(self.yaw, "post", "orders", self.momo(reference=self.ID))
        self.assertIn("already on order 1, today", data["review"])

    def test_a_manager_allows_one_payment_for_two_orders(self):
        self.ok(self.yaw, "post", "orders", self.momo(reference=self.ID))
        sale = self.momo(reference=self.ID)
        sale["payments"][0]["approval"] = self.approve(sale["id"])
        data = self.ok(self.yaw, "post", "orders", sale)
        self.assertEqual((data["payments"][0]["approvedBy"], data["review"]), ("efua", ""))

    def test_approval_needs_the_pin_and_counts_for_one_sale(self):
        sale = self.momo(reference="")
        wrong = {"order": sale["id"], "approver": self.efua.pk, "pin": "000000"}
        self.refused(self.yaw, "post", "momo/approve", wrong)
        for approval in (self.approve(str(uuid.uuid4())), "made-up"):
            sale = self.momo(reference="", approval=approval)
            data = self.ok(self.yaw, "post", "orders", sale)
            self.assertEqual(data["payments"][0]["approvedBy"], "")
        # A manager at the till approves without typing it.
        self.approve(sale["id"], user=self.efua, approver=None, pin="")

    def test_a_late_id_is_added_once(self):
        self.ok(self.yaw, "post", "orders", self.momo(reference=self.ID))
        late = self.ok(self.yaw, "post", "orders", self.momo(reference=""))
        self.assertTrue(late["payments"][0]["needsReference"])
        path = f"orders/{late['id']}/reference"
        self.assertIn("order 1", self.refused(self.yaw, "post", path, {"reference": self.ID}))
        for _ in range(2):
            data = self.ok(self.yaw, "post", path, {"reference": "55544433322"})
        self.assertFalse(data["payments"][0]["needsReference"])
        self.refused(self.yaw, "post", path, {"reference": "99988877766"})
        cash = self.sell(self.yaw, self.shift)
        path = f"orders/{cash['id']}/reference"
        self.refused(self.yaw, "post", path, {"reference": "99988877766"})

    def test_the_owner_can_list_missing_ids(self):
        self.ok(self.yaw, "post", "orders", self.momo(reference=""))
        self.client.force_login(User.objects.create_superuser("chief", password="long-enough-pw"))
        page = self.client.get("/admin/sales/order/?payments__needs_reference__exact=1&q=")
        self.assertContains(page, "1 order")


class CancelTests(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)
        payments = [{"method": "cash", "amount": 2000}, {"method": "momo", "amount": 2500}]
        order = self.sell(self.yaw, self.shift, payments=payments)
        self.path = f"orders/{order['id']}/cancel"
        self.request = {"reason": "Wrong order", "approver": self.efua.pk, "pin": PIN}

    def test_a_cashier_needs_a_managers_pin(self):
        self.refused(self.yaw, "post", self.path, {"reason": "Wrong order"}, status=403)
        cashier = self.request | {"approver": self.akosua.pk}
        self.refused(self.yaw, "post", self.path, cashier, status=403)
        self.refused(self.yaw, "post", self.path, self.request | {"pin": "000000"})
        self.assertFalse(Cancellation.objects.exists())

    def test_five_wrong_pins_lock_the_pin_only(self):
        for _ in range(5):
            self.refused(self.yaw, "post", self.path, self.request | {"pin": "000000"})
        self.assertIn("Too many", self.refused(self.yaw, "post", self.path, self.request))
        self.efua.refresh_from_db()
        self.assertIsNone(self.efua.locked_until)

    def test_cancelling_gives_the_money_back_and_keeps_the_sale(self):
        for _ in range(2):
            data = self.ok(self.yaw, "post", self.path, self.request)
        self.assertEqual(data["status"], "cancelled")
        self.assertEqual(
            data["cancellation"],
            {"reason": "Wrong order", "refunded": 4500, "approvedBy": "efua"},
        )
        self.assertEqual(sum(p.amount for p in Payment.objects.all()), 0)
        self.assertEqual(Payment.objects.count(), 4)
        self.assertEqual(Shift.objects.get().expected_cash(), 20000)

    def test_the_kitchen_is_told_to_stop(self):
        status = self.path.replace("cancel", "status")
        self.ok(self.kwame, "post", status, {"status": "preparing"})
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual(seen["stoppedAt"], "")
        self.ok(self.yaw, "post", self.path, self.request)
        [seen] = self.ok(self.kwame, "get", "orders")
        self.assertEqual((seen["status"], seen["stoppedAt"]), ("cancelled", "preparing"))
        self.assertFalse({"total", "cancellation"} & seen.keys())
        # Yesterday evening's cancelled orders don't greet the morning's cook.
        Cancellation.objects.update(at=timezone.now() - timedelta(hours=3))
        self.assertEqual(self.ok(self.kwame, "get", "orders"), [])
        [seen] = self.ok(self.yaw, "get", "orders")
        self.assertEqual(seen["stoppedAt"], "")

    def test_not_after_it_was_handed_over(self):
        Order.objects.update(status="completed")
        self.refused(self.yaw, "post", self.path, self.request)

    def test_after_the_shift_closed_the_money_needs_an_open_drawer(self):
        self.ok(self.yaw, "post", f"shifts/{self.shift}/close", {"countedCash": 22000})
        self.refused(self.efua, "post", self.path, {"reason": "Wrong order"})
        self.open_shift(self.efua, 5000)
        self.ok(self.efua, "post", self.path, {"reason": "Wrong order"})
        self.assertEqual(Shift.objects.get(cashier=self.efua).expected_cash(), 3000)
        self.assertEqual(Shift.objects.get(cashier=self.yaw).expected_cash(), 22000)


class ShiftTests(SalesTestCase):
    def test_expected_cash_stays_hidden_until_the_count(self):
        shift = self.open_shift(self.yaw)
        self.sell(self.yaw, shift)
        self.assertIsNone(self.ok(self.yaw, "get", "start")["shift"]["result"])
        closed = self.ok(self.yaw, "post", f"shifts/{shift}/close", {"countedCash": 24000})
        self.assertEqual(
            closed["result"],
            {
                "taken": {"cash": 4500, "momo": 0, "card": 0},
                "expenses": 0,
                "expectedCash": 24500,
                "countedCash": 24000,
            },
        )
        again = self.ok(self.yaw, "post", f"shifts/{shift}/close", {"countedCash": 24500})
        self.assertEqual(again["result"]["countedCash"], 24000)
        path = f"shifts/{shift}/explain"
        self.ok(self.yaw, "post", path, {"explanation": "Gave too much change"})
        self.refused(self.yaw, "post", path, {"explanation": "Something else"})
        last = self.ok(self.yaw, "get", "start")["lastShift"]
        self.assertEqual((last["id"], last["explanation"]), (shift, "Gave too much change"))

    def test_one_open_shift_each(self):
        shift = self.open_shift(self.yaw)
        self.refused(self.yaw, "post", "shifts", {"id": str(uuid.uuid4()), "openingFloat": 0})
        self.refused(self.akosua, "post", f"shifts/{shift}/close", {"countedCash": 0}, status=404)
        self.open_shift(self.akosua)

    def test_a_late_sale_still_counts_and_is_marked(self):
        shift = self.open_shift(self.yaw)
        self.ok(self.yaw, "post", f"shifts/{shift}/close", {"countedCash": 24500})
        self.assertIn("after its shift was closed", self.sell(self.yaw, shift)["review"])
        self.assertEqual(Shift.objects.get().expected_cash(), 24500)
