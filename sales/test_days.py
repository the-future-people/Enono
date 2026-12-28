import uuid
from datetime import date, datetime, timedelta

from django.apps import apps
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from business.models import Branch, Business
from people.models import User

from .models import Day, DayClosing, Expense, Order, Payment, Shift
from .tests import PIN, SalesTestCase


class DayTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.yesterday = self.today - timedelta(days=1)
        self.path = f"days/{self.today}"

    def spend(self, user, amount=3000, **changes):
        data = {
            "id": str(uuid.uuid4()),
            "what": "Taxi",
            "kind": "transport",
            "amount": amount,
            "method": "cash",
            "shift": self.shift,
        }
        return self.path + "/expenses", data | changes

    def sheet(self, user=None, day=None):
        return self.ok(user or self.efua, "get", f"days/{day or self.today}")

    def count(self, shift, cash, user=None):
        return self.ok(user or self.yaw, "post", f"shifts/{shift}/close", {"countedCash": cash})

    def close(self, counted, day=None, user=None, **changes):
        path = f"days/{day or self.today}"
        expected = max(0, self.sheet(day=day)["cashLeft"])
        data = {"counted": counted, "expected": expected} | changes
        return self.ok(user or self.efua, "post", path + "/close", data)

    def move_to_yesterday(self):
        """Make everything so far have happened yesterday."""
        Day.objects.update(date=self.yesterday)
        back = timedelta(days=1)
        for shift in Shift.objects.all():
            shift.opened_at -= back
            shift.closed_at = shift.closed_at and shift.closed_at - back
            shift.save()
        for closing in DayClosing.objects.all():
            closing.closed_at -= back
            closing.save()
        Order.objects.update(received_at=timezone.now() - back * 1.01)


class SheetTests(DayTestCase):
    def test_a_day_opens_with_the_first_shift(self):
        self.assertEqual(self.sheet()["state"], "not_open")
        self.assertIsNone(self.ok(self.efua, "get", "start")["unclosed"])
        self.refused(
            self.yaw, "post", self.path + "/comments", {"id": str(uuid.uuid4()), "text": "Hi"}
        )
        self.open_shift(self.yaw)
        self.assertEqual(self.sheet()["state"], "open")
        self.assertEqual(self.ok(self.efua, "get", "start")["unclosed"], self.today)

    def test_the_sheet_adds_up(self):
        self.shift = self.open_shift(self.yaw)
        self.sell(self.yaw, self.shift)
        momo = [{"method": "momo", "amount": 4500}]
        gone = self.sell(self.yaw, self.shift)
        self.sell(self.yaw, self.shift, payments=momo)
        self.ok(self.efua, "post", f"orders/{gone['id']}/cancel", {"reason": "Item finished"})
        self.ok(self.yaw, "post", *self.spend(self.yaw, 1000))
        self.ok(self.efua, "post", *self.spend(self.efua, 2000, method="momo", shift=None))
        sheet = self.sheet()
        self.assertEqual(
            sheet["totals"],
            {
                "taken": {"cash": 9000, "momo": 4500, "card": 0},
                "refunds": {"cash": 4500, "momo": 0, "card": 0},
                "expenses": {"cash": 1000, "momo": 2000},
                "corrections": 0,
            },
        )
        self.assertEqual(sheet["cashLeft"], 3500)
        self.assertEqual(
            sheet["orders"],
            {"total": 3, "collected": 0, "waiting": 2, "cancelled": 1, "withoutId": 0},
        )
        [refund] = sheet["refunds"]
        self.assertEqual((refund["order"], refund["reason"]), (2, "Item finished"))
        self.assertEqual(self.count(self.shift, 23500)["result"]["expectedCash"], 23500)

    def test_a_refund_counts_on_the_day_the_money_goes_back(self):
        shift = self.open_shift(self.yaw)
        order = self.sell(self.yaw, shift)
        self.count(shift, 24500)
        self.move_to_yesterday()
        self.open_shift(self.efua)
        self.ok(self.efua, "post", f"orders/{order['id']}/cancel", {"reason": "Not collected"})
        self.assertEqual(self.sheet(day=self.yesterday)["totals"]["refunds"]["cash"], 0)
        [refund] = self.sheet()["refunds"]
        self.assertEqual((refund["soldOn"], refund["amount"]), (self.yesterday, 4500))

    def test_a_cashier_sees_no_totals(self):
        self.shift = self.open_shift(self.yaw)
        other = self.open_shift(self.akosua)
        self.ok(self.yaw, "post", *self.spend(self.yaw))
        self.ok(self.akosua, "post", *self.spend(self.akosua, shift=other))
        mine = self.sheet(self.yaw)
        self.assertEqual(set(mine), {"date", "state", "expenses", "comments"})
        self.assertEqual([row["by"] for row in mine["expenses"]], ["yaw"])
        self.refused(self.yaw, "get", f"days/{self.yesterday}", status=403)
        self.refused(self.yaw, "get", f"days?first={self.today}&last={self.today}", status=403)
        self.refused(self.kwame, "get", self.path, status=403)

    def test_another_branch_has_its_own_day(self):
        shift = self.open_shift(self.yaw)
        self.sell(self.yaw, shift)
        User.objects.filter(pk=self.efua.pk).update(branch=Branch.objects.create(name="Tema"))
        self.efua.refresh_from_db()
        self.assertEqual(self.sheet()["state"], "not_open")
        self.refused(self.efua, "post", f"shifts/{shift}/close", {"countedCash": 0}, status=404)

    def test_every_day_in_a_range(self):
        shift = self.open_shift(self.yaw)
        self.sell(self.yaw, shift)
        path = f"days?first={self.today - timedelta(days=6)}&last={self.today}"
        [day] = self.ok(self.efua, "get", path)
        self.assertEqual((day["date"], day["state"]), (self.today, "open"))
        self.assertEqual(day["taken"]["cash"], 4500)
        self.refused(self.efua, "get", "days?first=2020-01-01&last=2026-01-01")
        self.assertEqual(self.call(self.efua, "get", "days/2026-13-01").status_code, 404)

    def test_the_database_wants_a_day(self):
        shift = self.open_shift(self.yaw)
        self.sell(self.yaw, shift)
        for model in (Order, Payment, Shift):
            with self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.update(day=None)


class ExpenseTests(DayTestCase):
    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)

    def test_sending_one_twice_records_it_once(self):
        request = self.spend(self.yaw)
        for _ in range(2):
            self.ok(self.yaw, "post", *request)
        self.assertEqual(Expense.objects.count(), 1)

    def test_a_large_one_needs_a_manager(self):
        self.ok(self.yaw, "post", *self.spend(self.yaw, 10000))
        self.refused(self.yaw, "post", *self.spend(self.yaw, 10001), status=403)
        approval = {"approver": self.efua.pk, "pin": PIN}
        self.refused(self.yaw, "post", *self.spend(self.yaw, 10001, **approval | {"pin": "1"}))
        data = self.ok(self.yaw, "post", *self.spend(self.yaw, 10001, **approval))
        self.assertEqual(data["expenses"][-1]["approvedBy"], "efua")
        self.ok(self.efua, "post", *self.spend(self.efua, 90000))

    def test_the_owner_sets_the_limit(self):
        self.client.force_login(User.objects.create_superuser("chief", password="long-enough-pw"))
        page = {"name": "Enono", "tin": "", "vat_registered": "on", "expense_limit": "50"}
        Business.current()
        self.client.post("/admin/business/business/1/change/", page)
        self.assertEqual(Business.current().expense_limit, 5000)
        self.assertEqual(self.ok(self.yaw, "get", "start")["business"]["expenseLimit"], 5000)
        self.refused(self.yaw, "post", *self.spend(self.yaw, 5001), status=403)

    def test_only_out_of_your_own_open_drawer(self):
        self.refused(self.akosua, "post", *self.spend(self.akosua))
        self.ok(self.efua, "post", *self.spend(self.efua))
        self.count(self.shift, 17000)
        self.refused(self.yaw, "post", *self.spend(self.yaw))

    def test_a_mistake_stays_and_stops_counting(self):
        self.ok(self.yaw, "post", *self.spend(self.yaw))
        path = f"expenses/{Expense.objects.get().pk}/void"
        self.refused(self.yaw, "post", path, {"reason": "Wrong"}, status=403)
        sheet = self.ok(self.efua, "post", path, {"reason": "Wrong amount"})
        self.assertEqual(sheet["totals"]["expenses"]["cash"], 0)
        self.assertEqual(sheet["expenses"][0]["mistake"], {"by": "efua", "why": "Wrong amount"})
        self.assertEqual(Shift.objects.get().expected_cash(), 20000)


class ClosingTests(DayTestCase):
    def setUp(self):
        super().setUp()
        self.shift = self.open_shift(self.yaw)
        self.sell(self.yaw, self.shift)

    def test_every_shift_is_counted_first(self):
        body = {"counted": 4500, "expected": 4500}
        self.refused(self.efua, "post", self.path + "/close", body)
        self.refused(self.yaw, "post", self.path + "/close", body, status=403)
        # Someone who left without counting.
        self.count(self.shift, 24500, user=self.efua)
        self.assertEqual(self.sheet()["shifts"][0]["closed"]["by"], "efua")
        self.assertEqual(self.close(4500)["state"], "closed")

    def test_a_difference_needs_a_reason(self):
        self.count(self.shift, 24000)
        body = {"counted": 4000, "expected": 4500}
        self.refused(self.efua, "post", self.path + "/close", body)
        for _ in range(2):  # A retry after a lost reply.
            sheet = self.close(4000, explanation="Too much change")
        self.assertEqual(
            {**sheet["close"], "at": None},
            {"at": None, "by": "efua", "counted": 4000, "expected": 4500, "why": "Too much change"},
        )
        self.assertIn(
            "already closed",
            self.refused(self.efua, "post", self.path + "/close", body | {"counted": 4500}),
        )

    def test_expenses_paid_out_of_the_starting_cash(self):
        self.ok(self.yaw, "post", *self.spend(self.yaw, 6000))
        self.count(self.shift, 18500)
        self.assertEqual(self.sheet()["cashLeft"], -1500)
        self.assertEqual(self.close(0)["close"]["expected"], 0)

    def test_a_sale_that_came_in_between_is_noticed(self):
        self.count(self.shift, 24500)
        body = {"counted": 4000, "expected": 4000}
        self.assertIn("changed", self.refused(self.efua, "post", self.path + "/close", body))

    def test_a_closed_day_takes_nothing_new(self):
        self.ok(self.yaw, "post", *self.spend(self.yaw, 500))
        expense = Expense.objects.get()
        order = Order.objects.get()
        self.count(self.shift, 24000)
        self.close(4000)
        self.assertTrue(self.ok(self.yaw, "get", "start")["dayClosed"])
        self.refused(self.yaw, "post", "shifts", {"id": str(uuid.uuid4()), "openingFloat": 0})
        comment = {"id": str(uuid.uuid4()), "text": "Late"}
        self.refused(self.efua, "post", self.path + "/comments", comment)
        self.refused(self.efua, "post", *self.spend(self.efua, method="momo", shift=None))
        self.refused(self.efua, "post", f"expenses/{expense.pk}/void", {"reason": "No"})
        self.refused(self.efua, "post", f"orders/{order.pk}/cancel", {"reason": "No"})

        sheet = self.ok(self.efua, "post", self.path + "/reopen", {"reason": "Late guests"})
        self.assertEqual((sheet["state"], sheet["reopened"][0]["why"]), ("open", "Late guests"))
        self.ok(self.efua, "post", self.path + "/comments", comment)
        self.open_shift(self.yaw)
        self.assertEqual(DayClosing.objects.count(), 1)

    def test_a_late_sale_keeps_its_day_and_the_count(self):
        self.count(self.shift, 24500)
        self.close(4500)
        self.sell(self.yaw, self.shift)
        sheet = self.sheet()
        self.assertEqual((sheet["close"]["expected"], sheet["cashLeft"]), (4500, 9000))
        self.assertEqual([row["order"] for row in sheet["late"]], [2])

    def test_selling_goes_on_after_a_forgotten_close(self):
        self.count(self.shift, 24500)
        self.move_to_yesterday()
        shift = self.open_shift(self.yaw)
        self.sell(self.yaw, shift)
        self.assertEqual(self.ok(self.efua, "get", "start")["unclosed"], self.yesterday)
        self.assertEqual(self.sheet(day=self.yesterday)["state"], "unclosed")
        self.assertEqual(self.close(4500, day=self.yesterday)["state"], "closed")
        self.assertEqual(self.ok(self.efua, "get", "start")["unclosed"], self.today)
        self.assertEqual(self.sheet()["cashLeft"], 4500)

    def test_a_sale_goes_on_its_own_day_even_from_an_old_shift(self):
        self.move_to_yesterday()
        self.sell(self.yaw, self.shift)
        self.assertEqual(self.sheet()["totals"]["taken"]["cash"], 4500)
        self.assertEqual(self.sheet(day=self.yesterday)["totals"]["taken"]["cash"], 4500)

    def test_correcting_an_earlier_day(self):
        self.count(self.shift, 24500)
        self.move_to_yesterday()
        path = f"days/{self.yesterday}/corrections"
        body = {"id": str(uuid.uuid4()), "text": "Charcoal", "amount": -3000, "method": "cash"}
        self.open_shift(self.yaw)
        self.assertIn("isn't closed", self.refused(self.efua, "post", path, body))
        self.close(4500, day=self.yesterday)
        self.refused(self.yaw, "post", path, body, status=403)
        for _ in range(2):
            before = self.ok(self.efua, "post", path, body)
        self.assertEqual(before["totals"]["corrections"], 0)
        self.assertEqual(before["correctedBy"][0]["writtenOn"], self.today)
        today = self.sheet()
        self.assertEqual((today["totals"]["corrections"], today["cashLeft"]), (-3000, 0))
        self.refused(self.efua, "post", f"days/{self.yesterday}/reopen", {"reason": "No"})


class FillDaysTests(TransactionTestCase):
    """What was sold before there were days."""

    def test_everything_lands_on_its_day(self):
        target = [("sales", "0002_order_details")]
        executor = MigrationExecutor(connection)
        latest = [node for node in executor.loader.graph.leaf_nodes() if node[0] == "sales"]
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE sales_day CASCADE")
        old = executor.migrate(target).apps
        zone = timezone.get_current_timezone()
        at = {day: datetime(2026, 12, day, 9, tzinfo=zone) for day in (26, 27, 28)}
        branch = old.get_model("business", "Branch").objects.create(name="Old")
        yaw = old.get_model("people", "User").objects.create(username="old", branch=branch)
        shift = old.get_model("sales", "Shift").objects.create(
            branch=branch, cashier=yaw, opened_at=at[26], opening_float=0
        )
        order = old.get_model("sales", "Order").objects.create(
            branch=branch,
            business_date=date(2026, 12, 27),
            number=1,
            service="takeaway",
            net=1,
            total=1,
            placed_at=at[27],
            shift=shift,
        )
        payments = old.get_model("sales", "Payment").objects
        payments.create(order=order, shift=shift, method="cash", amount=1, at=at[27])
        payments.create(order=order, shift=shift, method="cash", amount=-1, at=at[28])

        MigrationExecutor(connection).migrate(latest)
        new = apps.get_model
        self.assertEqual(new("sales", "Shift").objects.get().day.date.day, 26)
        self.assertEqual(new("sales", "Order").objects.get().day.date.day, 27)
        paid = new("sales", "Payment").objects.order_by("id")
        self.assertEqual([payment.day.date.day for payment in paid], [27, 28])
        self.assertEqual(Day.objects.filter(branch__name="Old").count(), 3)
