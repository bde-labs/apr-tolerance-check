"""Read and validate one loan disclosure into cash flows with Appendix J positions."""
import datetime
import json
import re
from decimal import Decimal
from fractions import Fraction
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from apr_tolerance_check.counting import (
    Date, Unit, choose_unit, full_months_back, interval_labels, is_feb_last,
    last_day, parse_unit, position, shift_months, unit_name,
)

MAX_BYTES = 1048576
MAX_DEPTH = 64
MAX_FLOWS = 1000
NESTING_TOKEN_RE = re.compile(r'"(?:[^"\\]|\\[\s\S])*(?:"|\\?$)|[\[\]{}]')
AMOUNT_RE = re.compile(r"^[0-9]{1,9}(\.[0-9]{1,2})?$")
RATE_RE = re.compile(r"^[0-9]{1,3}(\.[0-9]{1,4})?$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
FRACTION_RE = re.compile(r"^([0-9]{1,3})(/([0-9]{1,3}))?$")
FORMS = ("dates", "units")


class InputError(Exception):
    """The input is not a usable disclosure; the message is printed after 'error: '."""


class Flow(NamedTuple):
    amount: Decimal
    date: Optional[Date]  # None in the units form
    pos: Optional[Fraction]  # unit-periods from the start; None until a unit is chosen (dates form)
    scheduled_day: Optional[int] = None  # 29 or 30 when a monthly schedule clamps February to its last day


class Disclosure(NamedTuple):
    advances: List[Flow]
    payments: List[Flow]
    disclosed: Decimal
    file_unit: Optional[Unit]
    end_of_month: bool
    form: str


def reject_duplicates(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise InputError("duplicate key in a JSON object")
    return dict(pairs)


def reject_constant(_name: str) -> Any:
    raise InputError("invalid JSON")


def check_nesting_depth(text: str) -> None:
    depth = 0
    for match in NESTING_TOKEN_RE.finditer(text):
        token = match.group(0)
        if token == "[" or token == "{":
            depth += 1
            if depth > MAX_DEPTH:
                raise InputError("input nests too deeply")
        elif token == "]" or token == "}":
            if depth > 0:
                depth -= 1


def load_json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise InputError("input is too large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("input is not UTF-8")
    check_nesting_depth(text)
    try:
        return json.loads(text, object_pairs_hook=reject_duplicates, parse_constant=reject_constant)
    except InputError:
        raise
    except RecursionError:
        raise InputError("input nests too deeply")
    except ValueError:
        raise InputError("invalid JSON")


def bad(reason: str) -> InputError:
    return InputError("invalid disclosure: " + reason)


def money(value: Any, what: str) -> Decimal:
    if not isinstance(value, str) or not AMOUNT_RE.match(value) or Decimal(value) == 0:
        raise bad(what + " amount must be a positive decimal string with at most 2 decimals")
    return Decimal(value)


def parse_date(value: Any) -> Date:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise bad("date must be a YYYY-MM-DD string")
    try:
        return datetime.date(int(value[:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        raise bad("date is not a real calendar date")


def parse_fraction(value: Any) -> Fraction:
    match = FRACTION_RE.match(value) if isinstance(value, str) else None
    if match is None or (match.group(3) is not None and int(match.group(3)) == 0):
        raise bad("f must be a string such as 0 or 19/30")
    result = Fraction(int(match.group(1)), int(match.group(3) or 1))
    if result >= 1:
        raise bad("f must be less than 1")
    return result


def expand_dates(first: Date, every: Any, count: int, end_of_month: bool,
                 scheduled_day: Optional[int] = None) -> List[Date]:
    """The dates of a repeated cash flow: first, then count - 1 more, one step apart."""
    if not isinstance(every, str):
        raise bad("every must be day, semimonth, N weeks or N months")
    if every == "semimonth":
        if first.day == 31:
            raise bad("semimonth repeats require a start date on day 1 to 30")
        anchor_day = scheduled_day if (scheduled_day in (29, 30) and is_feb_last(first)) else first.day
        if anchor_day <= 15:
            low_day, high_day, phase = anchor_day, anchor_day + 15, 0
        else:
            low_day, high_day, phase = anchor_day - 15, anchor_day, 1
        try:
            dates: List[Date] = []
            for n in range(count):
                slot = phase + n
                month_start = shift_months(Date(first.year, first.month, 1), slot // 2, False)
                target = low_day if slot % 2 == 0 else high_day
                dates.append(Date(month_start.year, month_start.month,
                                  min(target, last_day(month_start.year, month_start.month))))
            return dates
        except (ValueError, OverflowError):
            raise bad("repeated dates exceed supported calendar range")
    unit = parse_unit(every)
    if unit is None or unit.kind == "semimonth":
        raise bad("every must be day, semimonth, N weeks or N months")
    try:
        if unit.kind == "month":
            return [
                shift_months(first, unit.count * n, end_of_month, scheduled_day) if n else first
                for n in range(count)
            ]
        step = 1 if unit.kind == "day" else 7 * unit.count
        return [first + datetime.timedelta(days=step * n) for n in range(count)]
    except (ValueError, OverflowError):
        raise bad("repeated dates exceed supported calendar range")


def _effective_day(flow: Flow) -> int:
    assert flow.date is not None
    return flow.scheduled_day if flow.scheduled_day is not None else flow.date.day


def _semimonth_neighbor_anchor(neighbor: Date, feb_date: Date, is_prev: bool) -> Optional[int]:
    """Return the implied high anchor day (28-30) when neighbor is an adjacent semimonthly slot."""
    expected_month = 2 if is_prev else 3
    if (
        neighbor.year == feb_date.year
        and neighbor.month == expected_month
        and neighbor.day <= 15
        and neighbor.day + 15 >= feb_date.day
    ):
        return neighbor.day + 15
    return None


def _infer_feb_scheduled_days(
    flows: List[Flow], explicit_indices: Set[int], end_of_month: bool = False
) -> List[Flow]:
    """Identify February last-day dates clamped from a 29th or 30th monthly or semimonthly schedule (Appendix J (b)(3)(iv))."""
    result = list(flows)

    def is_candidate(idx: int) -> bool:
        flow = result[idx]
        return (
            idx in explicit_indices
            and flow.date is not None
            and flow.scheduled_day is None
            and is_feb_last(flow.date)
        )

    idx = 0
    while idx < len(result):
        if not is_candidate(idx):
            idx += 1
            continue
        start = idx
        end = idx
        if not end_of_month:
            while end + 1 < len(result) and is_candidate(end + 1):
                prev_day = result[end].date
                curr_day = result[end + 1].date
                assert prev_day is not None and curr_day is not None
                if curr_day.year != prev_day.year + 1:
                    break
                end += 1

        monthly: Set[int] = set()
        semi: Set[int] = set()
        confirmed_monthly: Set[int] = set()
        confirmed_semi: Set[int] = set()
        first_day = result[start].date
        last_run_day = result[end].date
        assert first_day is not None and last_run_day is not None
        prev_monthly: Optional[int] = None
        next_monthly: Optional[int] = None
        prev_semi: Optional[int] = None
        next_semi: Optional[int] = None
        prev_gap_14 = False
        prev_has_two = False
        prev_two_14 = False
        next_gap_14 = False
        next_has_two = False
        next_two_14 = False
        if start > 0 and result[start - 1].date is not None:
            prev_flow = result[start - 1]
            prev_day = prev_flow.date
            if prev_day < first_day:
                prev_anchor = _effective_day(prev_flow)
                if not end_of_month:
                    anchor_arg = prev_anchor if prev_anchor in (29, 30) else None
                    months, rest = full_months_back(prev_day, first_day, False, anchor_arg)
                    if rest == 0 and 1 <= months <= 12:
                        prev_monthly = prev_anchor
                        monthly.add(prev_anchor)
                        if start < end:
                            confirmed_monthly.add(prev_anchor)
                        elif start >= 2 and result[start - 2].date is not None and result[start - 2].date < prev_day:
                            m2, r2 = full_months_back(result[start - 2].date, prev_day, False, anchor_arg)
                            if r2 == 0 and m2 == months:
                                confirmed_monthly.add(prev_anchor)
                else:
                    months, rest = full_months_back(prev_day, first_day, True, None)
                    if rest == 0 and 1 <= months <= 12:
                        prev_monthly = 31
                        monthly.add(31)
                        if start < end:
                            confirmed_monthly.add(31)
                        elif start >= 2 and result[start - 2].date is not None and result[start - 2].date < prev_day:
                            m2, r2 = full_months_back(result[start - 2].date, prev_day, True, None)
                            if r2 == 0 and m2 == months:
                                confirmed_monthly.add(31)
                if start == end:
                    prev_semi = _semimonth_neighbor_anchor(prev_day, first_day, is_prev=True)
                    if prev_semi is not None:
                        prev_gap_14 = (first_day - prev_day).days == 14
                        prev_has_two = start >= 2 and result[start - 2].date is not None
                        prev_two_14 = (
                            prev_gap_14
                            and prev_has_two
                            and (prev_day - result[start - 2].date).days == 14  # type: ignore[operator]
                        )
        if end + 1 < len(result) and result[end + 1].date is not None:
            next_flow = result[end + 1]
            next_day = next_flow.date
            if last_run_day < next_day:
                next_anchor = _effective_day(next_flow)
                if not end_of_month:
                    anchor_arg = next_anchor if next_anchor in (29, 30) else None
                    months, rest = full_months_back(last_run_day, next_day, False, anchor_arg)
                    if rest == 0 and 1 <= months <= 12:
                        next_monthly = next_anchor
                        monthly.add(next_anchor)
                        if start < end:
                            confirmed_monthly.add(next_anchor)
                        elif end + 2 < len(result) and result[end + 2].date is not None and next_day < result[end + 2].date:
                            next2_day = result[end + 2].date
                            next2_anchor = _effective_day(result[end + 2])
                            anchor2 = next2_anchor if next2_anchor in (29, 30) else (
                                anchor_arg if is_feb_last(next2_day) else None
                            )
                            m2, r2 = full_months_back(next_day, next2_day, False, anchor2)
                            if r2 == 0 and m2 == months:
                                confirmed_monthly.add(next_anchor)
                else:
                    months, rest = full_months_back(last_run_day, next_day, True, None)
                    if rest == 0 and 1 <= months <= 12:
                        next_monthly = 31
                        monthly.add(31)
                        if start < end:
                            confirmed_monthly.add(31)
                        elif end + 2 < len(result) and result[end + 2].date is not None and next_day < result[end + 2].date:
                            m2, r2 = full_months_back(next_day, result[end + 2].date, True, None)
                            if r2 == 0 and m2 == months:
                                confirmed_monthly.add(31)
                if start == end:
                    next_semi = _semimonth_neighbor_anchor(next_day, last_run_day, is_prev=False)
                    if next_semi is not None:
                        next_gap_14 = (next_day - last_run_day).days == 14
                        next_has_two = end + 2 < len(result) and result[end + 2].date is not None
                        next_two_14 = (
                            next_gap_14
                            and next_has_two
                            and (result[end + 2].date - next_day).days == 14  # type: ignore[operator]
                        )

        if prev_monthly is not None and prev_monthly == next_monthly:
            confirmed_monthly.add(prev_monthly)

        prev_is_biweekly = prev_two_14 or (prev_gap_14 and next_two_14 and not prev_has_two)
        next_is_biweekly = next_two_14 or (next_gap_14 and prev_two_14 and not next_has_two)
        prev_semi_valid = prev_semi is not None and not prev_is_biweekly
        next_semi_valid = next_semi is not None and not next_is_biweekly
        if prev_semi_valid:
            assert prev_semi is not None
            semi.add(prev_semi)
            if start >= 2 and result[start - 2].date == Date(first_day.year, 1, prev_semi):
                confirmed_semi.add(prev_semi)
        if next_semi_valid:
            assert next_semi is not None
            semi.add(next_semi)
            if end + 2 < len(result) and result[end + 2].date == Date(last_run_day.year, 3, next_semi):
                confirmed_semi.add(next_semi)
        if prev_semi_valid and next_semi_valid and prev_semi == next_semi:
            assert prev_semi is not None
            confirmed_semi.add(prev_semi)

        confirmed = confirmed_monthly | confirmed_semi
        candidates = confirmed if confirmed else (monthly | semi)
        min_anchor = max(result[i].date.day for i in range(start, end + 1))  # type: ignore[union-attr]
        scheduled: Optional[int] = None
        if len(candidates) == 1:
            only = next(iter(candidates))
            if only in (29, 30) and only >= min_anchor:
                scheduled = only
        elif not end_of_month and not candidates and min_anchor == 29:
            scheduled = 29

        if scheduled is not None:
            for i in range(start, end + 1):
                day = result[i].date
                assert day is not None
                if scheduled > day.day:
                    result[i] = result[i]._replace(scheduled_day=scheduled)
        idx = end + 1
    return result


def _prior_feb_anchor(flows: List[Flow], explicit_indices: Set[int], first: Date, unit_months: int) -> Optional[int]:
    """Infer a 29th or 30th monthly anchor from prior flows when a repeated monthly block starts on Feb's last day."""
    if not flows or not is_feb_last(first):
        return None
    prefix = _infer_feb_scheduled_days(flows, explicit_indices) if explicit_indices else flows
    prev = prefix[-1]
    if prev.date is None or prev.date >= first:
        return None
    prev_anchor = _effective_day(prev)
    if prev_anchor not in (29, 30) or prev_anchor < first.day:
        return None
    months, rest = full_months_back(prev.date, first, False, prev_anchor)
    if rest == 0 and months == unit_months:
        return prev_anchor
    return None


def read_flows(items: Any, what: str, form: str, end_of_month: bool) -> List[Flow]:
    if not isinstance(items, list) or not items or len(items) > MAX_FLOWS:
        raise bad(what + "s must be a non-empty list")
    flows: List[Flow] = []
    explicit_indices: Set[int] = set()
    for item in items:
        if not isinstance(item, dict):
            raise bad(what + " must be an object")
        allowed = {"date", "amount", "repeat", "every"} if form == "dates" else {"t", "f", "amount", "repeat"}
        if set(item) - allowed or "amount" not in item:
            raise bad(what + " has missing or unknown keys")
        amount = money(item["amount"], what)
        repeat = item.get("repeat", 1)
        if isinstance(repeat, bool) or not isinstance(repeat, int) or not 1 <= repeat <= MAX_FLOWS:
            raise bad("repeat must be a whole number from 1 to %d" % MAX_FLOWS)
        if form == "dates":
            if "date" not in item or ("every" in item) != (repeat > 1):
                raise bad(what + " needs a date, and every exactly when repeat is above 1")
            first = parse_date(item["date"])
            every = item.get("every", "month")
            repeat_day: Optional[int] = None
            if repeat > 1 and isinstance(every, str):
                if every == "semimonth":
                    if is_feb_last(first) and flows and flows[-1].date is not None:
                        prev_date = flows[-1].date
                        if (
                            prev_date.year == first.year
                            and prev_date.month == first.month
                            and prev_date.day in (14, 15)
                            and prev_date.day + 15 > first.day
                        ):
                            repeat_day = prev_date.day + 15
                    if repeat_day is None:
                        if first.day in (14, 15):
                            repeat_day = first.day + 15
                        elif first.day in (29, 30):
                            repeat_day = first.day
                elif not end_of_month:
                    unit = parse_unit(every)
                    if unit is not None and unit.kind == "month":
                        repeat_day = _prior_feb_anchor(flows, explicit_indices, first, unit.count)
                        if repeat_day is None and first.day in (29, 30):
                            repeat_day = first.day
            dates = expand_dates(first, every, repeat, end_of_month, repeat_day)
            for day in dates:
                scheduled = repeat_day if (repeat_day is not None and is_feb_last(day) and repeat_day > day.day) else None
                if repeat == 1:
                    explicit_indices.add(len(flows))
                flows.append(Flow(amount, day, None, scheduled))
        else:
            t = item.get("t")
            if "t" not in item or isinstance(t, bool) or not isinstance(t, int) or not 0 <= t <= 100000:
                raise bad("t must be a whole number")
            start = Fraction(t) + parse_fraction(item.get("f", "0"))
            for n in range(repeat):
                flows.append(Flow(amount, None, start + n))
        if len(flows) > MAX_FLOWS:
            raise bad("too many cash flows")
    keys = [(flow.date, flow.pos) for flow in flows]
    if any(not (a[0] < b[0] if a[0] is not None else a[1] < b[1]) for a, b in zip(keys, keys[1:])):
        raise bad(what + " dates must be in strictly increasing order")
    if form == "dates" and explicit_indices:
        flows = _infer_feb_scheduled_days(flows, explicit_indices, end_of_month)
    return flows


def read_disclosure(data: Any) -> Disclosure:
    if not isinstance(data, dict):
        raise bad("the top level must be an object")
    if set(data) - {"advances", "payments", "disclosed_apr", "unit_period", "end_of_month"}:
        raise bad("unknown top-level key")
    if "advances" not in data or "payments" not in data or "disclosed_apr" not in data:
        raise bad("advances, payments and disclosed_apr are required")
    rate = data["disclosed_apr"]
    if not isinstance(rate, str) or not RATE_RE.match(rate):
        raise bad("disclosed_apr must be a decimal string such as 9.69")
    end_of_month = data.get("end_of_month", False)
    if not isinstance(end_of_month, bool):
        raise bad("end_of_month must be true or false")
    first = data["advances"][0] if isinstance(data["advances"], list) and data["advances"] else None
    form = "dates" if isinstance(first, dict) and "date" in first else "units"
    advances = read_flows(data["advances"], "advance", form, end_of_month)
    payments = read_flows(data["payments"], "payment", form, end_of_month)
    file_unit: Optional[Unit] = None
    if "unit_period" in data:
        file_unit = parse_unit(data["unit_period"]) if isinstance(data["unit_period"], str) else None
        if file_unit is None:
            raise bad("unit_period must be day, semimonth, N weeks or N months")
    if form == "units":
        if file_unit is None:
            raise bad("unit_period is required when cash flows give t and f")
        if advances[0].pos != 0:
            raise bad("the first advance must be at t 0")
    else:
        if payments[0].date <= advances[0].date:
            raise bad("the first payment must be after the first advance")
    if form == "units" and payments[0].pos <= 0:
        raise bad("the first payment must be after the first advance")
    if len(advances) == 1 and len(payments) == 1:
        raise bad("a single advance with a single payment is not supported")
    if sum(f.amount for f in payments) < sum(f.amount for f in advances):
        raise bad("payments total less than the advances")
    return Disclosure(advances, payments, Decimal(rate), file_unit, end_of_month, form)


def period_gaps(disclosure: Disclosure) -> List[List[Tuple[str, int]]]:
    """Every period of a dates-form transaction: the gaps between advances and between payments."""
    begin = disclosure.advances[0]
    gaps: List[List[Tuple[str, int]]] = []
    for flows in (disclosure.advances, disclosure.payments):
        prev = begin
        for flow in flows:
            if flow.date != prev.date:
                assert prev.date is not None and flow.date is not None
                gaps.append(
                    interval_labels(
                        prev.date, flow.date, disclosure.end_of_month,
                        flow.scheduled_day, prev.scheduled_day,
                    )
                )
            prev = flow
    return gaps


def resolve(disclosure: Disclosure) -> Tuple[Unit, Disclosure]:
    """Choose the unit-period and give every cash flow its position t + f."""
    if disclosure.form == "units":
        assert disclosure.file_unit is not None
        return disclosure.file_unit, disclosure
    unit = choose_unit(period_gaps(disclosure))
    if unit is None:
        raise bad("the most frequent period is not a standard interval of time")
    begin = disclosure.advances[0].date

    def place(flows: List[Flow]) -> List[Flow]:
        return [
            f._replace(pos=position(begin, f.date, unit, disclosure.end_of_month, f.scheduled_day))
            for f in flows
        ]

    return unit, disclosure._replace(advances=place(disclosure.advances), payments=place(disclosure.payments))
