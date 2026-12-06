"""Solve the Appendix J general equation and apply the 12 CFR 1026.22(a) tolerance."""
from decimal import ROUND_HALF_EVEN, Context, Decimal
from fractions import Fraction
from typing import List, NamedTuple, Optional

from apr_tolerance_check.counting import Unit, interval_labels, split_position, units_per_year
from apr_tolerance_check.disclosure import Disclosure, Flow, InputError, bad

CTX = Context(prec=60)
ONE = Decimal(1)
REGULAR_TOLERANCE = Decimal("0.125")
IRREGULAR_TOLERANCE = Decimal("0.25")
FOUR_PLACES = Decimal("0.0001")


class Solution(NamedTuple):
    apr: Decimal  # nominal APR in percent, rounded to 4 decimals
    unit_rate: Decimal  # per unit-period, full precision


def present_value(flows: List[Flow], rate: Decimal) -> Decimal:
    """Sum of amount / ((1 + f * i) * (1 + i) ** t): Appendix J (b)(6) and (b)(8)."""
    total = Decimal(0)
    for flow in flows:
        assert flow.pos is not None
        whole, part = split_position(flow.pos)
        fraction = CTX.divide(Decimal(part.numerator), Decimal(part.denominator))
        factor = CTX.multiply(CTX.add(ONE, CTX.multiply(fraction, rate)), CTX.power(CTX.add(ONE, rate), whole))
        total = CTX.add(total, CTX.divide(flow.amount, factor))
    return total


def solve(advances: List[Flow], payments: List[Flow], unit: Unit) -> Solution:
    """Bisect the unit-period rate until payments and advances have equal present value."""

    def gap(rate: Decimal) -> Decimal:
        return CTX.subtract(present_value(payments, rate), present_value(advances, rate))

    low, high = Decimal(0), ONE
    for _ in range(40):
        if gap(high) <= 0:
            break
        high = CTX.multiply(high, Decimal(2))
    else:
        raise bad("no APR was found for these cash flows")
    for _ in range(140):
        mid = CTX.divide(CTX.add(low, high), Decimal(2))
        if gap(mid) > 0:
            low = mid
        else:
            high = mid
    rate = CTX.divide(CTX.add(low, high), Decimal(2))
    per_year = units_per_year(unit)
    apr = CTX.multiply(CTX.multiply(rate, CTX.divide(Decimal(per_year.numerator), Decimal(per_year.denominator))),
                       Decimal(100))
    return Solution(apr.quantize(FOUR_PLACES, rounding=ROUND_HALF_EVEN), rate)


def is_irregular(disclosure: Disclosure, unit: Unit) -> bool:
    """1026.22(a)(3): more than one advance, irregular payment periods or irregular payment amounts.

    An odd first period, an odd first payment and an odd final payment alone stay regular.
    """
    pays = disclosure.payments
    if len(disclosure.advances) > 1:
        return True
    middle = {flow.amount for flow in pays[1:-1]}
    if len(middle) > 1:
        return True
    for before, after in zip(pays[:-1], pays[1:]):
        if disclosure.form == "units":
            if after.pos - before.pos != 1:
                return True
        else:
            assert before.date is not None and after.date is not None
            if (unit.kind, unit.count) not in interval_labels(
                before.date, after.date, disclosure.end_of_month,
                after.scheduled_day, before.scheduled_day,
            ):
                return True
    return False


def tolerance_for(irregular: bool) -> Decimal:
    return IRREGULAR_TOLERANCE if irregular else REGULAR_TOLERANCE


def within_tolerance(computed: Decimal, disclosed: Decimal, irregular: bool) -> bool:
    return abs(computed - disclosed) <= tolerance_for(irregular)
