import uuid

from .models import Order, Shift, ShiftCount
from .test_days import DayTestCase


class DrawerTestCase(DayTestCase):
    """Yaw started with GH₵ 200 and sold for GH₵ 45 in cash."""

    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)
        self.sell(self.yaw, self.shift)

    def do(self, user, what, data=None):
        return self.ok(user, "post", f"shifts/{self.shift}/{what}", data or {})

    def deny(self, user, what, data=None, status=400):
        return self.refused(user, "post", f"shifts/{self.shift}/{what}", data or {}, status)

    def to_do(self, user=None):
        return self.ok(user or self.efua, "get", "start")["shiftsToDo"]

    def on_sheet(self):
        return self.sheet()["shifts"][0]


class CountTests(DrawerTestCase):
    def test_a_match_closes_at_once(self):
        self.assertIsNone(self.ok(self.yaw, "get", "start")["shift"]["result"])
        self.assertEqual(
            self.check(self.yaw, self.shift, 24500),
            {"again": False, "difference": 0, "toReview": False},
        )
        result = self.do(self.yaw, "close", {"explanation": "Not needed"})["result"]
        self.assertEqual((result["expectedCash"], result["countedCash"]), (24500, 24500))
        self.assertEqual(result["closing"]["left"], 20000)
        self.assertEqual(result["closing"]["handedOver"], 4500)
        self.assertEqual(Shift.objects.get().explanation, "")
        self.assertEqual(self.ok(self.yaw, "get", "start")["lastShift"]["id"], self.shift)

    def test_the_first_wrong_count_gives_nothing_away(self):
        count_id = str(uuid.uuid4())
        for _ in range(2):  # A retry after a lost reply isn't the second count.
            self.assertEqual(self.check(self.yaw, self.shift, 24000, count_id), {"again": True})
        self.assertEqual(ShiftCount.objects.count(), 1)
        self.assertIn("once more", self.deny(self.yaw, "close", {"explanation": "Change"}))
        self.assertEqual(
            self.check(self.yaw, self.shift, 24100),
            {"again": False, "difference": -400, "toReview": False},
        )
        self.assertIn("explains", self.deny(self.yaw, "close"))
        for _ in range(2):
            closed = self.do(self.yaw, "close", {"explanation": "Change"})
        self.assertEqual(closed["explanation"], "Change")
        self.assertEqual(len(closed["result"]["closing"]["counts"]), 2)
        self.assertIn("already closed", str(self.deny(self.yaw, "check", self.count_body())))

    def count_body(self, **cash):
        return {"id": str(uuid.uuid4()), "cash": cash}

    def test_only_real_notes_and_coins(self):
        for cash in ({"note-300": 1}, {"note-100": -1}, {"note-100": 1.5}):
            self.deny(self.yaw, "check", self.count_body(**cash))

    def test_a_sale_or_expense_after_the_count_needs_a_new_one(self):
        self.check(self.yaw, self.shift, 24500)
        self.sell(self.yaw, self.shift)
        self.assertIn("count once more", self.deny(self.yaw, "close", status=409))
        self.check(self.yaw, self.shift, 29000)
        self.ok(self.yaw, "post", *self.spend(self.yaw, 1000))
        self.deny(self.yaw, "close", status=409)
        self.check(self.yaw, self.shift, 28000)
        self.assertEqual(self.do(self.yaw, "close")["result"]["countedCash"], 28000)

    def test_a_till_from_before_the_update(self):
        self.assertIn("Update now", self.deny(self.yaw, "close", {"countedCash": 24500}))
        self.assertIsNone(Shift.objects.get().closed_at)

    def test_less_than_the_starting_cash(self):
        closing = self.close_shift(self.yaw, self.shift, 15000)["result"]["closing"]
        self.assertEqual((closing["left"], closing["handedOver"]), (15000, 0))
        self.assertEqual([row["toReceive"] for row in self.to_do()], [0])

    def test_what_is_unfinished(self):
        payments = [{"method": "momo", "amount": 4500, "reference": ""}]
        order = self.sell(self.yaw, self.shift, number=2, payments=payments)
        self.ok(self.yaw, "post", *self.spend(self.yaw, 1000))
        Order.objects.filter(number=1).update(status="completed")
        found = self.ok(self.yaw, "get", f"shifts/{self.shift}/before")
        self.assertEqual(found["waiting"], [2])
        self.assertEqual(found["withoutId"], [{"id": order["id"], "number": 2, "amount": 4500}])
        self.assertEqual([row["what"] for row in found["expenses"]], ["Taxi"])
        self.refused(self.akosua, "get", f"shifts/{self.shift}/before", status=404)


class AfterwardsTests(DrawerTestCase):
    def test_from_5_cedis_a_manager_has_to_look(self):
        self.close_shift(self.yaw, self.shift, 24000)
        self.assertEqual(self.to_do(self.yaw), [])
        [row] = self.to_do()
        self.assertEqual(
            (row["difference"], row["why"], row["toReview"], row["toReceive"]),
            (-500, "Gave too much change", True, 4000),
        )
        self.deny(self.yaw, "review", status=403)
        self.do(self.efua, "review", {"note": "Talked to Yaw"})
        self.assertEqual(self.on_sheet()["closing"]["reviewed"]["note"], "Talked to Yaw")
        self.assertFalse(self.to_do()[0]["toReview"])
        # The cashier's own slip doesn't show it.
        last = self.ok(self.yaw, "get", "start")["lastShift"]
        self.assertIsNone(last["result"]["closing"]["reviewed"])

    def test_over_counts_too_and_less_does_not(self):
        self.close_shift(self.yaw, self.shift, 25000)
        self.assertTrue(self.to_do()[0]["toReview"])
        self.shift = self.open_shift(self.yaw)
        self.close_shift(self.yaw, self.shift, 19505)
        self.assertEqual(len(self.to_do()), 1)

    def test_taking_in_the_cash(self):
        self.deny(self.efua, "receive", {"amount": 0})
        self.close_shift(self.yaw, self.shift, 24500)
        self.deny(self.yaw, "receive", {"amount": 4500}, status=403)
        for _ in range(2):
            self.do(self.efua, "receive", {"amount": 4000})
        self.assertIn("already received", self.deny(self.efua, "receive", {"amount": 4500}))
        self.assertEqual(self.on_sheet()["closing"]["received"]["amount"], 4000)
        self.assertEqual(self.to_do(), [])

    def test_nobody_looks_at_their_own_count(self):
        self.close_shift(self.efua, self.shift, 24000)
        closing = self.on_sheet()["closing"]
        self.assertEqual(closing["received"]["amount"], 4000)
        self.assertEqual((closing["toReview"], closing["canReview"]), (True, False))
        self.assertEqual(self.to_do(), [])
        self.deny(self.efua, "review", status=403)
        owner = self.device.approved_by
        self.assertTrue(self.to_do(owner)[0]["toReview"])
        self.do(owner, "review")
        self.assertEqual(self.to_do(owner), [])

    def test_a_change_after_closing_is_noticed(self):
        self.ok(self.yaw, "post", *self.spend(self.yaw, 1000))
        self.close_shift(self.yaw, self.shift, 23500)
        self.assertFalse(self.to_do()[0]["toReview"])
        expense = self.sheet()["expenses"][0]["id"]
        self.ok(self.efua, "post", f"expenses/{expense}/void", {"reason": "Not paid"})
        row = self.to_do()[0]
        self.assertEqual((row["difference"], row["toReview"]), (-1000, True))

    def test_shifts_closed_before_the_update_ask_for_nothing(self):
        shift = Shift.objects.get()
        shift.closed_at, shift.counted_cash = shift.opened_at, 0
        shift.save()
        self.assertEqual(self.to_do(), [])
        self.assertIsNone(self.on_sheet()["closing"])
        self.ok(self.yaw, "get", "start")
