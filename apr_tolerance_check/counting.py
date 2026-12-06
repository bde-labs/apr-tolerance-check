"""Appendix J time counting: unit-periods, t and f, and the (b)(4) unit-period choice."""
import calendar
import datetime
from fractions import Fraction
from typing import Dict, List, NamedTuple, Optional, Tuple

Date = datetime.date


class Unit(NamedTuple):
    kind: str  # "day", "week", "semimonth" or "month"
    count: int  # weeks or months per unit-period; 1 for day and semimonth


UNIT_TEXT = {"day": "day", "semimonth": "semimonth"}


def unit_name(unit: Unit) -> str:
    if unit.kind in UNIT_TEXT:
        return UNIT_TEXT[unit.kind]
    if unit.kind == "month" and unit.count == 12:
        return "year"
    word = unit.kind
    return word if unit.count == 1 else "%d %ss" % (unit.count, word)


def parse_unit(text: str) -> Optional[Unit]:
    """Return the Unit named by text such as 'month', '3 months' or 'year', else None."""
    parts = text.strip().lower().split(" ")
    if len(parts) == 1:
        count, word = 1, parts[0]
    elif (
        len(parts) == 2
        and 1 <= len(parts[0]) <= 2
        and parts[0].isascii()
        and parts[0].isdigit()
        and not parts[0].startswith("0")
    ):
        count, word = int(parts[0]), parts[1]
    else:
        return None
    if word.endswith("s") and len(parts) == 2:
        word = word[:-1]
    if word == "year" and count == 1:
        return Unit("month", 12)
    if word in ("day", "semimonth") and count == 1:
        return Unit(word, 1)
    if word == "week" and 1 <= count <= 52:
        return Unit("week", count)
    if word == "month" and 1 <= count <= 12:
        return Unit("month", count)
    return None


def nominal_days(unit: Unit) -> int:
    """Length used to order units: a month is 30 days, a semimonth 15."""
    if unit.kind == "day":
        return 1
    if unit.kind == "semimonth":
        return 15
    return unit.count * (7 if unit.kind == "week" else 30)


def units_per_year(unit: Unit) -> Fraction:
    if unit.kind == "day":
        return Fraction(365)
    if unit.kind == "semimonth":
        return Fraction(24)
    if unit.kind == "week":
        return Fraction(52, unit.count)
    return Fraction(12, unit.count)


def last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def is_feb_last(day: Date) -> bool:
    return day.month == 2 and day.day == last_day(day.year, 2)


def shift_months(day: Date, months: int, end_of_month: bool,
                 scheduled_day: Optional[int] = None) -> Date:
    """Move day by a whole number of months (negative goes back), clamping to the month's last day."""
    index = day.year * 12 + (day.month - 1) + months
    year, month = index // 12, index % 12 + 1
    top = last_day(year, month)
    if scheduled_day in (29, 30) and is_feb_last(day):
        return Date(year, month, min(scheduled_day, top))
    is_last = day.day == last_day(day.year, day.month)
    if end_of_month and is_last:
        return Date(year, month, top)
    return Date(year, month, min(day.day, top))


def full_months_back(begin: Date, end: Date, end_of_month: bool,
                     scheduled_day: Optional[int] = None) -> Tuple[int, int]:
    """Whole months measured back from the later date, and the leftover days forward from the earlier."""
    months = (end.year - begin.year) * 12 + end.month - begin.month
    while months > 0 and shift_months(end, -months, end_of_month, scheduled_day) < begin:
        months -= 1
    return months, (shift_months(end, -months, end_of_month, scheduled_day) - begin).days


def position(begin: Date, end: Date, unit: Unit, end_of_month: bool,
             scheduled_day: Optional[int] = None) -> Fraction:
    """Unit-periods from begin to end, as t + f, by Appendix J (b)(5)."""
    days = (end - begin).days
    if unit.kind in ("day", "week"):
        return Fraction(days, 1 if unit.kind == "day" else 7 * unit.count)
    use_eom = end_of_month and unit.kind != "semimonth"
    months, rest = full_months_back(begin, end, use_eom, scheduled_day)
    if unit.kind == "semimonth":
        return Fraction(30 * months + rest, 15)
    if unit.count == 12:
        years, whole = divmod(months, 12)
        if rest == 0:
            return Fraction(years) + Fraction(whole, 12)
        shifted = shift_months(end, -12 * years, end_of_month, scheduled_day)
        return Fraction(years) + Fraction((shifted - begin).days, 365)
    if unit.count == 1:
        return Fraction(months) + Fraction(rest, 30)
    return Fraction(30 * months + rest, 30 * unit.count)


def split_position(value: Fraction) -> Tuple[int, Fraction]:
    whole = value.numerator // value.denominator
    return whole, value - whole


def interval_labels(begin: Date, end: Date, end_of_month: bool,
                    scheduled_day: Optional[int] = None,
                    begin_scheduled_day: Optional[int] = None) -> List[Tuple[str, int]]:
    """Every standard interval the gap between two dates equals, or [('other', days)] when it equals none.

    A gap can be two things at once (28 days in February is a month and 4 weeks), so all are listed,
    month first.
    """
    days = (end - begin).days
    labels: List[Tuple[str, int]] = []
    months, rest = full_months_back(begin, end, end_of_month, scheduled_day)
    if rest == 0 and 1 <= months <= 12:
        labels.append(("month", months))
    if days == 1:
        labels.append(("day", 1))
    if days % 7 == 0 and days <= 364:
        labels.append(("week", days // 7))
    begin_day = begin_scheduled_day if (begin_scheduled_day in (29, 30) and is_feb_last(begin)) else begin.day
    end_day = scheduled_day if (scheduled_day in (29, 30) and is_feb_last(end)) else end.day
    same = end.year == begin.year and end.month == begin.month and end_day - begin_day == 15
    following = months == 0 and end_day == begin_day - 15 and end.month != begin.month and days <= 17
    if same or following:
        labels.append(("semimonth", 1))
    return labels or [("other", days)]


def label_unit(label: Tuple[str, int]) -> Optional[Unit]:
    if label[0] == "other":
        return None
    return Unit(label[0], label[1] if label[0] in ("week", "month") else 1)


def choose_unit(gaps: List[List[Tuple[str, int]]]) -> Optional[Unit]:
    """Appendix J (b)(4): the most frequent common period, a tie to the smaller; else the rounded average.

    Returns None when the winning common period is not a standard interval.
    """
    counts: Dict[Tuple[str, int], int] = {}
    for gap in gaps:
        for label in gap:
            counts[label] = counts.get(label, 0) + 1
    common = [label for label, seen in counts.items() if seen > 1]
    if common:
        def order(label: Tuple[str, int]) -> Tuple[int, int, str, int]:
            unit = label_unit(label)
            length = nominal_days(unit) if unit is not None else label[1]
            return (-counts[label], length, label[0], label[1])
        return label_unit(sorted(common, key=order)[0])
    lengths = []
    for gap in gaps:
        label = gap[0]
        unit = label_unit(label)
        lengths.append(nominal_days(unit) if unit is not None else label[1])
    average = Fraction(sum(lengths), len(lengths))
    best: Optional[Unit] = None
    best_gap: Optional[Fraction] = None
    for unit in standard_units():
        gap = abs(Fraction(nominal_days(unit)) - average)
        if best_gap is None or gap < best_gap or (gap == best_gap and nominal_days(unit) < nominal_days(best or unit)):
            best, best_gap = unit, gap
    return best


def standard_units() -> List[Unit]:
    units = [Unit("day", 1), Unit("semimonth", 1)]
    units += [Unit("week", k) for k in range(1, 53)]
    units += [Unit("month", k) for k in range(1, 13)]
    return units
