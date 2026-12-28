import json
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase, TestCase

from .models import Branch, TaxRule
from .tax import work_out


class TaxTests(SimpleTestCase):
    def test_cases_shared_with_the_till(self):
        for case in json.loads(Path(__file__).with_name("tax_cases.json").read_text()):
            with self.subTest(case):
                self.assertEqual(
                    work_out(case["amount"], case["rates"], case["inclusive"]),
                    (case["net"], case["taxes"], case["total"]),
                )

    def test_parts_always_add_up(self):
        for amount in range(2000):
            for inclusive in (True, False):
                net, taxes, total = work_out(amount, [1500, 250, 250, 100], inclusive)
                self.assertEqual(net + sum(taxes), total)


class StartingDataTests(TestCase):
    def test_ghana_rates_start_in_2026_with_tourism_levy_off(self):
        self.assertEqual([r.rate_bp for r in TaxRule.on(date(2026, 1, 1))], [1500, 250, 250])
        self.assertFalse(TaxRule.on(date(2025, 12, 31)).exists())

    def test_there_is_a_first_branch(self):
        self.assertEqual(Branch.objects.get().name, "Main branch")
