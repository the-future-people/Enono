"""Tax arithmetic in whole pesewas.

The till repeats this sum so it can charge and print while offline
(src/tax.ts in enono_web). tax_cases.json is copied there as src/tax.cases.json:
change both together.

Since 1 January 2026 VAT, NHIL and GETFund are all charged on the same value,
so the rates simply add up.
"""


def _rounded(numerator, denominator):
    """Divide, rounding halves up. Amounts here are never negative."""
    return (2 * numerator + denominator) // (2 * denominator)


def work_out(amount, rates_bp, inclusive):
    """Return (net, [tax per rate], total) for an amount made of menu prices."""
    if inclusive:
        total = amount
        base = _rounded(total * 10_000, 10_000 + sum(rates_bp))
        taxes = [_rounded(base * rate, 10_000) for rate in rates_bp]
        return total - sum(taxes), taxes, total
    taxes = [_rounded(amount * rate, 10_000) for rate in rates_bp]
    return amount, taxes, amount + sum(taxes)
