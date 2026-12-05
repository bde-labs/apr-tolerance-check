"""Read and validate one loan disclosure into cash flows with Appendix J positions."""
import datetime
import json
import re
from decimal import Decimal
from fractions import Fraction
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from apr_tolerance_check.counting import (
    Date, Unit, choose_unit, interval_labels, last_day, parse_unit, position, shift_months, unit_name,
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


def expand_dates(first: Date, every: str, count: int, end_of_month: bool) -> List[Date]:
    """The dates of a repeated cash flow: first, then count - 1 more, one step apart."""
    if every == "semimonth":
        dates = [first]
        for _ in range(count - 1):
            prev = dates[-1]
            if prev.day <= 15:
                dates.append(Date(prev.year, prev.month, min(prev.day + 15, last_day(prev.year, prev.month))))
            else:
                nxt = shift_months(Date(prev.year, prev.month, 1), 1, False)
                dates.append(Date(nxt.year, nxt.month, min(prev.day - 15, last_day(nxt.year, nxt.month))))
        return dates
    unit = parse_unit(every)
    if unit is None or unit.kind == "semimonth":
        raise bad("every must be day, semimonth, N weeks or N months")
    if unit.kind == "month":
        return [shift_months(first, unit.count * n, end_of_month) if n else first for n in range(count)]
    step = 1 if unit.kind == "day" else 7 * unit.count
    return [first + datetime.timedelta(days=step * n) for n in range(count)]


def read_flows(items: Any, what: str, form: str, end_of_month: bool) -> List[Flow]:
    if not isinstance(items, list) or not items or len(items) > MAX_FLOWS:
        raise bad(what + "s must be a non-empty list")
    flows: List[Flow] = []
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
            every = item.get("every", "month")
            for day in expand_dates(parse_date(item["date"]), every, repeat, end_of_month):
                flows.append(Flow(amount, day, None))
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
    begin = disclosure.advances[0].date
    gaps: List[List[Tuple[str, int]]] = []
    for flows, start in ((disclosure.advances, begin), (disclosure.payments, begin)):
        prev = start
        for flow in flows:
            if flow.date != prev:
                gaps.append(interval_labels(prev, flow.date, disclosure.end_of_month))
            prev = flow.date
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
        return [Flow(f.amount, f.date, position(begin, f.date, unit, disclosure.end_of_month)) for f in flows]

    return unit, disclosure._replace(advances=place(disclosure.advances), payments=place(disclosure.payments))
