import io
import json
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import List, Optional, Tuple

from apr_tolerance_check.cli import check_text, main
from apr_tolerance_check.counting import Date, Unit, choose_unit, interval_labels, position, split_position
from apr_tolerance_check.disclosure import InputError, expand_dates, read_disclosure, resolve
from apr_tolerance_check.solver import solve, within_tolerance

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
MONTH = Unit("month", 1)


def run_sample(name: str) -> Tuple[str, str, int]:
    out, err = io.StringIO(), io.StringIO()
    code = main([str(SAMPLES / (name + ".json"))], io.BytesIO(b""), out, err)
    return out.getvalue(), err.getvalue(), code


def run_bytes(raw: bytes, argv: Optional[List[str]] = None) -> Tuple[str, str, int]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["-"] if argv is None else argv, io.BytesIO(raw), out, err)
    return out.getvalue(), err.getvalue(), code


def one_loan(**changes: object) -> str:
    data = {
        "advances": [{"date": "2026-01-01", "amount": "5000.00"}],
        "payments": [{"date": "2026-02-01", "amount": "230.00", "repeat": 24, "every": "month"}],
        "disclosed_apr": "9.69",
    }
    data.update(changes)
    return json.dumps(data)


def tf(begin: Date, end: Date, unit: Unit) -> Tuple[int, Fraction]:
    return split_position(position(begin, end, unit, False))


class CountTests(unittest.TestCase):
    def test_monthly_long_first_period(self) -> None:
        self.assertEqual(tf(Date(2026, 1, 13), Date(2026, 3, 1), MONTH), (1, Fraction(19, 30)))

    def test_semimonthly_short_first_period(self) -> None:
        self.assertEqual(tf(Date(2026, 2, 23), Date(2026, 3, 1), Unit("semimonth", 1)), (0, Fraction(6, 15)))

    def test_quarterly_long_first_period(self) -> None:
        self.assertEqual(tf(Date(2026, 1, 1), Date(2026, 5, 10), Unit("month", 3)), (1, Fraction(39, 90)))

    def test_weekly_long_first_period(self) -> None:
        self.assertEqual(tf(Date(2026, 1, 5), Date(2026, 2, 6), Unit("week", 1)), (4, Fraction(4, 7)))

    def test_four_weekly_odd_first_payment(self) -> None:
        self.assertEqual(tf(Date(2026, 1, 5), Date(2026, 2, 7), Unit("week", 4)), (1, Fraction(5, 28)))

    def test_months_are_counted_back_from_the_later_date(self) -> None:
        self.assertEqual(tf(Date(2026, 1, 10), Date(2026, 3, 1), MONTH), (1, Fraction(22, 30)))

    def test_end_of_month_series(self) -> None:
        begin, end = Date(2026, 1, 31), Date(2026, 2, 28)
        self.assertEqual(split_position(position(begin, end, MONTH, True)), (1, Fraction(0)))
        self.assertEqual(split_position(position(begin, end, MONTH, False)), (0, Fraction(28, 30)))

    def test_february_clamped_monthly_schedule_counts_whole_months(self) -> None:
        dates_loan = json.dumps({
            "advances": [{"date": "2026-01-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-28", "amount": "510.00"},
                {"date": "2026-03-30", "amount": "510.00"},
            ],
            "disclosed_apr": "15.96",
        })
        units_loan = json.dumps({
            "advances": [{"t": 0, "amount": "1000.00"}],
            "payments": [
                {"t": 1, "amount": "510.00"},
                {"t": 2, "amount": "510.00"},
            ],
            "unit_period": "month",
            "disclosed_apr": "15.96",
        })
        dates_out, dates_code = check_text(dates_loan)
        units_out, units_code = check_text(units_loan)
        self.assertEqual((dates_code, units_code), (0, 0))
        self.assertEqual(dates_out, units_out)
        self.assertTrue(dates_out.startswith("summary apr=15.9648 "), dates_out)
        self.assertIn(" class=regular tolerance=0.125 within-tolerance=yes", dates_out)

    def test_february_clamped_29th_leap_repeat_and_odd_first_period(self) -> None:
        # 29th of each month (explicit dates)
        d29 = read_disclosure({
            "advances": [{"date": "2026-01-29", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-28", "amount": "510.00"},
                {"date": "2026-03-29", "amount": "510.00"},
            ],
            "disclosed_apr": "15.96",
        })
        unit29, placed29 = resolve(d29)
        self.assertEqual(unit29, MONTH)
        self.assertEqual([f.pos for f in placed29.payments], [Fraction(1), Fraction(2)])

        # 30th of each month across leap-year February (repeat form)
        d_leap = read_disclosure({
            "advances": [{"date": "2027-12-30", "amount": "1000.00"}],
            "payments": [{"date": "2028-01-30", "amount": "350.00", "repeat": 3, "every": "month"}],
            "disclosed_apr": "30.00",
        })
        unit_leap, placed_leap = resolve(d_leap)
        self.assertEqual(unit_leap, MONTH)
        self.assertEqual([f.pos for f in placed_leap.payments], [Fraction(1), Fraction(2), Fraction(3)])
        out_leap, _ = check_text(json.dumps({
            "advances": [{"date": "2027-12-30", "amount": "1000.00"}],
            "payments": [{"date": "2028-01-30", "amount": "350.00", "repeat": 3, "every": "month"}],
            "disclosed_apr": "29.90",
        }))
        self.assertIn(" class=regular ", out_leap)

        # Odd first period (Jan 15) into 30th-of-month schedule (Feb 28, Mar 30, Apr 30)
        d_odd = read_disclosure({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-28", "amount": "350.00"},
                {"date": "2026-03-30", "amount": "350.00"},
                {"date": "2026-04-30", "amount": "350.00"},
            ],
            "disclosed_apr": "24.00",
        })
        unit_odd, placed_odd = resolve(d_odd)
        self.assertEqual(unit_odd, MONTH)
        self.assertEqual([f.pos for f in placed_odd.payments], [Fraction(3, 2), Fraction(5, 2), Fraction(7, 2)])

        # True 28th-of-month schedule must NOT be promoted to the 30th
        d28 = read_disclosure({
            "advances": [{"date": "2026-01-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-28", "amount": "510.00"},
                {"date": "2026-03-28", "amount": "510.00"},
            ],
            "disclosed_apr": "16.00",
        })
        _, placed28 = resolve(d28)
        self.assertEqual([f.pos for f in placed28.payments], [Fraction(29, 30), Fraction(59, 30)])

        # Conflicting 29th and 30th neighbors (fixed 30-day spacing) must NOT invent a single scheduled day
        d_mix = read_disclosure({
            "advances": [{"date": "2025-12-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-29", "amount": "350.00"},
                {"date": "2026-02-28", "amount": "350.00"},
                {"date": "2026-03-30", "amount": "350.00"},
            ],
            "disclosed_apr": "30.00",
        })
        self.assertIsNone(d_mix.payments[1].scheduled_day)

    def test_split_repeated_block_starting_on_feb_last_preserves_prior_anchor(self) -> None:
        # 30th monthly series split so the second repeated block begins on Feb 28
        split_loan = json.dumps({
            "advances": [{"date": "2024-12-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-01-30", "amount": "260.00"},
                {"date": "2025-02-28", "amount": "260.00", "repeat": 3, "every": "month"},
            ],
            "disclosed_apr": "19.00",
        })
        single_loan = json.dumps({
            "advances": [{"date": "2024-12-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-01-30", "amount": "260.00", "repeat": 4, "every": "month"},
            ],
            "disclosed_apr": "19.00",
        })
        d_split = read_disclosure(json.loads(split_loan))
        self.assertEqual(
            [f.date for f in d_split.payments],
            [Date(2025, 1, 30), Date(2025, 2, 28), Date(2025, 3, 30), Date(2025, 4, 30)],
        )
        self.assertEqual([f.scheduled_day for f in d_split.payments], [None, 30, None, None])
        self.assertEqual(check_text(split_loan), check_text(single_loan))
        self.assertIn(" class=regular ", check_text(split_loan)[0])

        # Leap-year Feb 29 start after Jan 30 preserves the 30th anchor
        d_leap_split = read_disclosure({
            "advances": [{"date": "2023-12-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-01-30", "amount": "260.00"},
                {"date": "2024-02-29", "amount": "260.00", "repeat": 3, "every": "month"},
            ],
            "disclosed_apr": "19.00",
        })
        self.assertEqual(
            [f.date for f in d_leap_split.payments],
            [Date(2024, 1, 30), Date(2024, 2, 29), Date(2024, 3, 30), Date(2024, 4, 30)],
        )
        self.assertEqual([f.scheduled_day for f in d_leap_split.payments], [None, 30, None, None])

        # 28th monthly series split on Feb 28 stays on the 28th
        d_28_split = read_disclosure({
            "advances": [{"date": "2024-12-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-01-28", "amount": "260.00"},
                {"date": "2025-02-28", "amount": "260.00", "repeat": 3, "every": "month"},
            ],
            "disclosed_apr": "19.00",
        })
        self.assertEqual(
            [f.date for f in d_28_split.payments],
            [Date(2025, 1, 28), Date(2025, 2, 28), Date(2025, 3, 28), Date(2025, 4, 28)],
        )
        self.assertEqual([f.scheduled_day for f in d_28_split.payments], [None, None, None, None])

        # Non-matching cadence (Jan 30 -> Feb 28 with every="2 months") must NOT inherit the 30th anchor
        d_mismatch_cadence = read_disclosure({
            "advances": [{"date": "2024-12-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-01-30", "amount": "260.00"},
                {"date": "2025-02-28", "amount": "260.00", "repeat": 3, "every": "2 months"},
            ],
            "disclosed_apr": "19.00",
        })
        self.assertEqual(
            [f.date for f in d_mismatch_cadence.payments],
            [Date(2025, 1, 30), Date(2025, 2, 28), Date(2025, 4, 28), Date(2025, 6, 28)],
        )
        self.assertEqual([f.scheduled_day for f in d_mismatch_cadence.payments], [None, None, None, None])

        # Matching multi-month cadence (Nov 30 -> Feb 28 with every="3 months") inherits the 30th anchor
        d_match_quarterly = read_disclosure({
            "advances": [{"date": "2024-08-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-11-30", "amount": "260.00"},
                {"date": "2025-02-28", "amount": "260.00", "repeat": 3, "every": "3 months"},
            ],
            "disclosed_apr": "10.00",
        })
        self.assertEqual(
            [f.date for f in d_match_quarterly.payments],
            [Date(2024, 11, 30), Date(2025, 2, 28), Date(2025, 5, 30), Date(2025, 8, 30)],
        )
        self.assertEqual([f.scheduled_day for f in d_match_quarterly.payments], [None, 30, None, None])

    def test_explicit_annual_29th_preserves_anchor_across_consecutive_non_leap_februaries(self) -> None:
        explicit_loan = json.dumps({
            "advances": [{"date": "2023-02-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-02-29", "amount": "300.00"},
                {"date": "2025-02-28", "amount": "300.00"},
                {"date": "2026-02-28", "amount": "300.00"},
                {"date": "2027-02-28", "amount": "300.00"},
            ],
            "disclosed_apr": "7.71",
        })
        repeat_loan = json.dumps({
            "advances": [{"date": "2023-02-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-02-29", "amount": "300.00", "repeat": 4, "every": "year"},
            ],
            "disclosed_apr": "7.71",
        })
        d_exp = read_disclosure(json.loads(explicit_loan))
        self.assertEqual([f.scheduled_day for f in d_exp.payments], [None, 29, 29, 29])
        unit_exp, placed_exp = resolve(d_exp)
        self.assertEqual(unit_exp, Unit("month", 12))
        self.assertEqual([f.pos for f in placed_exp.payments], [Fraction(1), Fraction(2), Fraction(3), Fraction(4)])
        self.assertEqual(check_text(explicit_loan), check_text(repeat_loan))
        self.assertIn(" class=regular ", check_text(explicit_loan)[0])

        # Reverse order ending on leap-year Feb 29 also infers 29 across prior non-leap Februaries
        d_rev = read_disclosure({
            "advances": [{"date": "2024-02-29", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-02-28", "amount": "300.00"},
                {"date": "2026-02-28", "amount": "300.00"},
                {"date": "2027-02-28", "amount": "300.00"},
                {"date": "2028-02-29", "amount": "300.00"},
            ],
            "disclosed_apr": "7.71",
        })
        self.assertEqual([f.scheduled_day for f in d_rev.payments], [29, 29, 29, None])

        # Explicit prefix followed by a repeated yearly block preserves 29 into the next leap year
        d_mixed = read_disclosure({
            "advances": [{"date": "2023-02-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-02-29", "amount": "300.00"},
                {"date": "2025-02-28", "amount": "300.00"},
                {"date": "2026-02-28", "amount": "300.00", "repeat": 3, "every": "year"},
            ],
            "disclosed_apr": "7.71",
        })
        self.assertEqual(
            [f.date for f in d_mixed.payments],
            [Date(2024, 2, 29), Date(2025, 2, 28), Date(2026, 2, 28), Date(2027, 2, 28), Date(2028, 2, 29)],
        )
        self.assertEqual([f.scheduled_day for f in d_mixed.payments], [None, 29, 29, 29, None])

        # True annual 28th schedule across a leap year must NOT be promoted to 29
        d_28 = read_disclosure({
            "advances": [{"date": "2023-02-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-02-28", "amount": "300.00"},
                {"date": "2025-02-28", "amount": "300.00"},
                {"date": "2026-02-28", "amount": "300.00"},
                {"date": "2027-02-28", "amount": "300.00"},
            ],
            "disclosed_apr": "7.71",
        })
        self.assertEqual([f.scheduled_day for f in d_28.payments], [None, None, None, None])

        # Conflicting 28th (2024-02-28) and 29th (2028-02-29) leaves clamped dates uninferred
        d_conflict = read_disclosure({
            "advances": [{"date": "2023-02-28", "amount": "1000.00"}],
            "payments": [
                {"date": "2024-02-28", "amount": "300.00"},
                {"date": "2025-02-28", "amount": "300.00"},
                {"date": "2026-02-28", "amount": "300.00"},
                {"date": "2027-02-28", "amount": "300.00"},
                {"date": "2028-02-29", "amount": "300.00"},
            ],
            "disclosed_apr": "7.71",
        })
        self.assertEqual([f.scheduled_day for f in d_conflict.payments], [None, None, None, None, None])

    def test_year_unit_counts_months_or_days(self) -> None:
        year = Unit("month", 12)
        self.assertEqual(position(Date(2026, 1, 1), Date(2028, 4, 1), year, False), Fraction(2) + Fraction(3, 12))
        self.assertEqual(position(Date(2026, 1, 1), Date(2028, 4, 15), year, False), Fraction(2) + Fraction(104, 365))

    def test_repeated_dates_are_generated(self) -> None:
        self.assertEqual(expand_dates(Date(2026, 3, 1), "semimonth", 4, False),
                         [Date(2026, 3, 1), Date(2026, 3, 16), Date(2026, 4, 1), Date(2026, 4, 16)])
        self.assertEqual(expand_dates(Date(2026, 1, 31), "month", 3, True),
                         [Date(2026, 1, 31), Date(2026, 2, 28), Date(2026, 3, 31)])
        self.assertEqual(expand_dates(Date(2026, 1, 5), "2 weeks", 3, False),
                         [Date(2026, 1, 5), Date(2026, 1, 19), Date(2026, 2, 2)])

    def test_semimonthly_anchor_preserved_across_february(self) -> None:
        self.assertEqual(
            expand_dates(Date(2026, 1, 15), "semimonth", 6, False),
            [
                Date(2026, 1, 15), Date(2026, 1, 30),
                Date(2026, 2, 15), Date(2026, 2, 28),
                Date(2026, 3, 15), Date(2026, 3, 30),
            ],
        )
        self.assertEqual(
            expand_dates(Date(2026, 1, 30), "semimonth", 5, False),
            [
                Date(2026, 1, 30), Date(2026, 2, 15), Date(2026, 2, 28),
                Date(2026, 3, 15), Date(2026, 3, 30),
            ],
        )
        self.assertEqual(
            expand_dates(Date(2026, 1, 14), "semimonth", 6, False),
            [
                Date(2026, 1, 14), Date(2026, 1, 29),
                Date(2026, 2, 14), Date(2026, 2, 28),
                Date(2026, 3, 14), Date(2026, 3, 29),
            ],
        )
        self.assertEqual(
            expand_dates(Date(2028, 1, 15), "semimonth", 6, False),
            [
                Date(2028, 1, 15), Date(2028, 1, 30),
                Date(2028, 2, 15), Date(2028, 2, 29),
                Date(2028, 3, 15), Date(2028, 3, 30),
            ],
        )

        # Full disclosure stays regular and matches exact semimonthly units form
        dates_loan = json.dumps({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [{"date": "2026-01-30", "amount": "175.00", "repeat": 6, "every": "semimonth"}],
            "disclosed_apr": "33.50",
        })
        units_loan = json.dumps({
            "advances": [{"t": 0, "amount": "1000.00"}],
            "payments": [{"t": 1, "amount": "175.00", "repeat": 6}],
            "unit_period": "semimonth",
            "disclosed_apr": "33.50",
        })
        d = read_disclosure(json.loads(dates_loan))
        self.assertEqual([f.scheduled_day for f in d.payments], [None, None, 30, None, None, None])
        unit, placed = resolve(d)
        self.assertEqual(unit, Unit("semimonth", 1))
        self.assertEqual([f.pos for f in placed.payments], [Fraction(i) for i in range(1, 7)])
        self.assertEqual(check_text(dates_loan), check_text(units_loan))
        self.assertIn(" unit=semimonth class=regular ", check_text(dates_loan)[0])

        # Split semimonthly block starting on Feb 28 after Feb 15 preserves the 15/30 anchor
        split = read_disclosure({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-30", "amount": "175.00"},
                {"date": "2026-02-15", "amount": "175.00"},
                {"date": "2026-02-28", "amount": "175.00", "repeat": 4, "every": "semimonth"},
            ],
            "disclosed_apr": "33.50",
        })
        self.assertEqual(
            [f.date for f in split.payments],
            [
                Date(2026, 1, 30), Date(2026, 2, 15), Date(2026, 2, 28),
                Date(2026, 3, 15), Date(2026, 3, 30), Date(2026, 4, 15),
            ],
        )
        self.assertEqual([f.scheduled_day for f in split.payments], [None, None, 30, None, None, None])

        # end_of_month=True does not break semimonthly anchor propagation or counting across Feb 28 and Apr 30
        eom_loan = json.dumps({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [{"date": "2026-01-30", "amount": "135.00", "repeat": 8, "every": "semimonth"}],
            "disclosed_apr": "41.50",
            "end_of_month": True,
        })
        eom_units = json.dumps({
            "advances": [{"t": 0, "amount": "1000.00"}],
            "payments": [{"t": 1, "amount": "135.00", "repeat": 8}],
            "unit_period": "semimonth",
            "disclosed_apr": "41.50",
        })
        d_eom = read_disclosure(json.loads(eom_loan))
        self.assertEqual([f.scheduled_day for f in d_eom.payments], [None, None, 30, None, None, None, None, None])
        unit_eom, placed_eom = resolve(d_eom)
        self.assertEqual(unit_eom, Unit("semimonth", 1))
        self.assertEqual([f.pos for f in placed_eom.payments], [Fraction(i) for i in range(1, 9)])
        self.assertEqual(check_text(eom_loan), check_text(eom_units))
        self.assertIn(" unit=semimonth class=regular ", check_text(eom_loan)[0])

    def test_explicit_semimonthly_february_anchor_matches_repeated_form(self) -> None:
        # Exact 15/30 semimonthly schedule listed explicitly vs repeated (non-leap Feb 28)
        explicit_15_30 = json.dumps({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-30", "amount": "175.00"},
                {"date": "2026-02-15", "amount": "175.00"},
                {"date": "2026-02-28", "amount": "175.00"},
                {"date": "2026-03-15", "amount": "175.00"},
                {"date": "2026-03-30", "amount": "175.00"},
                {"date": "2026-04-15", "amount": "175.00"},
            ],
            "disclosed_apr": "34.10",
        })
        repeat_15_30 = json.dumps({
            "advances": [{"date": "2026-01-15", "amount": "1000.00"}],
            "payments": [{"date": "2026-01-30", "amount": "175.00", "repeat": 6, "every": "semimonth"}],
            "disclosed_apr": "34.10",
        })
        d_exp = read_disclosure(json.loads(explicit_15_30))
        self.assertEqual([f.scheduled_day for f in d_exp.payments], [None, None, 30, None, None, None])
        out_exp, code_exp = check_text(explicit_15_30)
        out_rep, code_rep = check_text(repeat_15_30)
        self.assertEqual((out_exp, code_exp), (out_rep, code_rep))
        self.assertEqual(code_exp, 1)
        self.assertIn("summary apr=33.8898 ", out_exp)
        self.assertIn(" unit=semimonth class=regular tolerance=0.125 within-tolerance=no", out_exp)

        # Explicit 14/29 semimonthly schedule in non-leap year matches repeat form
        explicit_14_29 = json.dumps({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-29", "amount": "175.00"},
                {"date": "2026-02-14", "amount": "175.00"},
                {"date": "2026-02-28", "amount": "175.00"},
                {"date": "2026-03-14", "amount": "175.00"},
                {"date": "2026-03-29", "amount": "175.00"},
                {"date": "2026-04-14", "amount": "175.00"},
            ],
            "disclosed_apr": "33.90",
        })
        repeat_14_29 = json.dumps({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [{"date": "2026-01-29", "amount": "175.00", "repeat": 6, "every": "semimonth"}],
            "disclosed_apr": "33.90",
        })
        d_14_29 = read_disclosure(json.loads(explicit_14_29))
        self.assertEqual([f.scheduled_day for f in d_14_29.payments], [None, None, 29, None, None, None])
        self.assertEqual(check_text(explicit_14_29), check_text(repeat_14_29))

        # Explicit 15/30 semimonthly schedule in leap year (Feb 29 -> 30) and with end_of_month=True
        explicit_leap = json.dumps({
            "advances": [{"date": "2028-01-15", "amount": "1000.00"}],
            "payments": [
                {"date": "2028-01-30", "amount": "175.00"},
                {"date": "2028-02-15", "amount": "175.00"},
                {"date": "2028-02-29", "amount": "175.00"},
                {"date": "2028-03-15", "amount": "175.00"},
                {"date": "2028-03-30", "amount": "175.00"},
                {"date": "2028-04-15", "amount": "175.00"},
            ],
            "disclosed_apr": "33.90",
            "end_of_month": True,
        })
        repeat_leap = json.dumps({
            "advances": [{"date": "2028-01-15", "amount": "1000.00"}],
            "payments": [{"date": "2028-01-30", "amount": "175.00", "repeat": 6, "every": "semimonth"}],
            "disclosed_apr": "33.90",
            "end_of_month": True,
        })
        d_leap = read_disclosure(json.loads(explicit_leap))
        self.assertEqual([f.scheduled_day for f in d_leap.payments], [None, None, 30, None, None, None])
        self.assertEqual(check_text(explicit_leap), check_text(repeat_leap))

        # True 13/28 semimonthly schedule must NOT be promoted to 29 or 30
        d_13_28 = read_disclosure({
            "advances": [{"date": "2026-01-13", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-28", "amount": "210.00"},
                {"date": "2026-02-13", "amount": "210.00"},
                {"date": "2026-02-28", "amount": "210.00"},
                {"date": "2026-03-13", "amount": "210.00"},
                {"date": "2026-03-28", "amount": "210.00"},
            ],
            "disclosed_apr": "33.90",
        })
        self.assertEqual([f.scheduled_day for f in d_13_28.payments], [None, None, None, None, None])

        # Conflicting semimonthly neighbors (14th and 15th) must NOT pick an anchor
        d_semi_conflict = read_disclosure({
            "advances": [{"date": "2026-01-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-14", "amount": "350.00"},
                {"date": "2026-02-28", "amount": "350.00"},
                {"date": "2026-03-15", "amount": "350.00"},
            ],
            "disclosed_apr": "30.00",
        })
        self.assertEqual([f.scheduled_day for f in d_semi_conflict.payments], [None, None, None])

        # Explicit biweekly schedules hitting Feb 28 or Feb 29 must NOT be promoted
        d_biweekly_nonleap = read_disclosure({
            "advances": [{"date": "2026-01-17", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-31", "amount": "210.00"},
                {"date": "2026-02-14", "amount": "210.00"},
                {"date": "2026-02-28", "amount": "210.00"},
                {"date": "2026-03-14", "amount": "210.00"},
                {"date": "2026-03-28", "amount": "210.00"},
            ],
            "disclosed_apr": "42.00",
        })
        self.assertEqual([f.scheduled_day for f in d_biweekly_nonleap.payments], [None, None, None, None, None])

        d_biweekly_leap = read_disclosure({
            "advances": [{"date": "2028-01-18", "amount": "1000.00"}],
            "payments": [
                {"date": "2028-02-01", "amount": "350.00"},
                {"date": "2028-02-15", "amount": "350.00"},
                {"date": "2028-02-29", "amount": "350.00"},
            ],
            "disclosed_apr": "40.00",
        })
        self.assertEqual([f.scheduled_day for f in d_biweekly_leap.payments], [None, None, None])

        # Quarterly EOM ending on Feb 28 must NOT get scheduled_day=30 under end_of_month=True
        d_eom_quarterly = read_disclosure({
            "advances": [{"date": "2025-08-31", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-11-30", "amount": "510.00"},
                {"date": "2026-02-28", "amount": "510.00"},
            ],
            "disclosed_apr": "5.33",
            "end_of_month": True,
        })
        self.assertEqual([f.scheduled_day for f in d_eom_quarterly.payments], [None, None])

        # Confirmed monthly 30th anchor must take precedence over a single adjacent Feb 14 flow
        monthly_after_feb14 = json.dumps({
            "advances": [{"date": "2026-01-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-02-14", "amount": "270.00"},
                {"date": "2026-02-28", "amount": "270.00"},
                {"date": "2026-03-30", "amount": "270.00"},
                {"date": "2026-04-30", "amount": "270.00"},
            ],
            "disclosed_apr": "58.96",
        })
        monthly_after_feb14_units = json.dumps({
            "advances": [{"t": 0, "amount": "1000.00"}],
            "payments": [
                {"t": 0, "f": "15/30", "amount": "270.00"},
                {"t": 1, "amount": "270.00"},
                {"t": 2, "amount": "270.00"},
                {"t": 3, "amount": "270.00"},
            ],
            "unit_period": "month",
            "disclosed_apr": "58.96",
        })
        d_monthly = read_disclosure(json.loads(monthly_after_feb14))
        self.assertEqual([f.scheduled_day for f in d_monthly.payments], [None, 30, None, None])
        self.assertEqual(check_text(monthly_after_feb14), check_text(monthly_after_feb14_units))
        self.assertIn(" unit=month ", check_text(monthly_after_feb14)[0])

        # Odd Jan 31 followed by explicit 14/29 semimonth must keep non-biweekly next-side anchor
        explicit_odd_jan31 = json.dumps({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-31", "amount": "180.00"},
                {"date": "2026-02-14", "amount": "180.00"},
                {"date": "2026-02-28", "amount": "180.00"},
                {"date": "2026-03-14", "amount": "180.00"},
                {"date": "2026-03-29", "amount": "180.00"},
                {"date": "2026-04-14", "amount": "180.00"},
            ],
            "disclosed_apr": "50.00",
        })
        repeat_odd_jan31 = json.dumps({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-31", "amount": "180.00"},
                {"date": "2026-02-14", "amount": "180.00", "repeat": 5, "every": "semimonth"},
            ],
            "disclosed_apr": "50.00",
        })
        d_odd_jan31 = read_disclosure(json.loads(explicit_odd_jan31))
        self.assertEqual([f.scheduled_day for f in d_odd_jan31.payments], [None, None, 29, None, None, None])
        self.assertEqual(check_text(explicit_odd_jan31), check_text(repeat_odd_jan31))
        self.assertIn(" unit=semimonth ", check_text(explicit_odd_jan31)[0])

        # Pure 4-payment biweekly schedules starting Feb 14 or ending Mar 14 must stay unpromoted
        for bw_dates in (
            ["2026-01-31", "2026-02-14", "2026-02-28", "2026-03-14"],
            ["2026-02-14", "2026-02-28", "2026-03-14", "2026-03-28"],
        ):
            d_bw = read_disclosure({
                "advances": [{"date": "2026-01-17", "amount": "1000.00"}],
                "payments": [{"date": dt, "amount": "270.00"} for dt in bw_dates],
                "disclosed_apr": "42.00",
            })
            self.assertEqual([f.scheduled_day for f in d_bw.payments], [None, None, None, None], bw_dates)

        # Odd Jan 30 followed by Feb 28 and confirmed 14/29 semimonth continuation must pick anchor 29
        odd_jan30_semi = json.dumps({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-30", "amount": "180.00"},
                {"date": "2026-02-28", "amount": "180.00"},
                {"date": "2026-03-14", "amount": "180.00"},
                {"date": "2026-03-29", "amount": "180.00"},
                {"date": "2026-04-14", "amount": "180.00"},
                {"date": "2026-04-29", "amount": "180.00"},
            ],
            "disclosed_apr": "50.00",
        })
        odd_jan30_semi_units = json.dumps({
            "advances": [{"t": 0, "amount": "1000.00"}],
            "payments": [
                {"t": 1, "f": "1/15", "amount": "180.00"},
                {"t": 3, "amount": "180.00"},
                {"t": 4, "amount": "180.00"},
                {"t": 5, "amount": "180.00"},
                {"t": 6, "amount": "180.00"},
                {"t": 7, "amount": "180.00"},
            ],
            "unit_period": "semimonth",
            "disclosed_apr": "50.00",
        })
        d_odd_jan30 = read_disclosure(json.loads(odd_jan30_semi))
        self.assertEqual([f.scheduled_day for f in d_odd_jan30.payments], [None, 29, None, None, None, None])
        self.assertEqual(check_text(odd_jan30_semi), check_text(odd_jan30_semi_units))
        self.assertIn(" unit=semimonth ", check_text(odd_jan30_semi)[0])

        # Symmetric: confirmed 14/29 semimonth prefix followed by odd Mar 30 picks anchor 29
        d_semi_then_mar30 = read_disclosure({
            "advances": [{"date": "2026-01-14", "amount": "1000.00"}],
            "payments": [
                {"date": "2026-01-29", "amount": "270.00"},
                {"date": "2026-02-14", "amount": "270.00"},
                {"date": "2026-02-28", "amount": "270.00"},
                {"date": "2026-03-30", "amount": "270.00"},
            ],
            "disclosed_apr": "42.00",
        })
        self.assertEqual([f.scheduled_day for f in d_semi_then_mar30.payments], [None, None, 29, None])

        # Genuinely conflicting corroborated monthly (30) and semimonth (29) stays ambiguous (None)
        d_ambig = read_disclosure({
            "advances": [{"date": "2025-11-30", "amount": "1000.00"}],
            "payments": [
                {"date": "2025-12-30", "amount": "220.00"},
                {"date": "2026-01-30", "amount": "220.00"},
                {"date": "2026-02-28", "amount": "220.00"},
                {"date": "2026-03-14", "amount": "220.00"},
                {"date": "2026-03-29", "amount": "220.00"},
            ],
            "disclosed_apr": "42.00",
        })
        self.assertEqual([f.scheduled_day for f in d_ambig.payments], [None, None, None, None, None])


class UnitPeriodTests(unittest.TestCase):
    def test_most_frequent_common_period_wins(self) -> None:
        gaps = [[("other", 40)], [("month", 1)], [("month", 1)], [("month", 1)], [("week", 2)], [("week", 2)]]
        self.assertEqual(choose_unit(gaps), MONTH)

    def test_tie_goes_to_the_smaller_period(self) -> None:
        gaps = [[("month", 1)], [("month", 1)], [("week", 2)], [("week", 2)]]
        self.assertEqual(choose_unit(gaps), Unit("week", 2))

    def test_average_is_rounded_and_a_tie_goes_lower(self) -> None:
        self.assertEqual(choose_unit([[("other", 10)], [("other", 13)]]), Unit("week", 2))
        self.assertEqual(choose_unit([[("other", 10)], [("other", 11)]]), Unit("week", 1))

    def test_february_gap_is_a_month_and_four_weeks(self) -> None:
        self.assertEqual(interval_labels(Date(2026, 2, 7), Date(2026, 3, 7), False), [("month", 1), ("week", 4)])
        self.assertEqual(interval_labels(Date(2026, 3, 1), Date(2026, 3, 11), False), [("other", 10)])

    def test_nonstandard_common_period_is_rejected(self) -> None:
        text = one_loan(payments=[{"date": "2026-01-11", "amount": "230.00", "repeat": 5, "every": "10 days"}])
        out, code = check_text(text)
        self.assertEqual(code, 2)
        self.assertEqual(out, "error: invalid disclosure: every must be day, semimonth, N weeks or N months\n")
        gaps = [[("other", 10)], [("other", 10)], [("other", 10)]]
        self.assertIsNone(choose_unit(gaps))

    def test_unit_period_mismatch_is_reported(self) -> None:
        out, err, code = run_sample("c1-i-unit-mismatch")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("unit-period-mismatch: file says week, Appendix J (b)(4) gives month\n"))


class GoldenTests(unittest.TestCase):
    def golden(self, name: str, apr: str, unit: str) -> None:
        out, err, code = run_sample(name)
        self.assertEqual((err, code), ("", 0))
        self.assertTrue(out.startswith("summary apr=%s " % apr), out)
        self.assertIn(" unit=%s " % unit, out)

    def test_golden_b9_iteration(self) -> None:
        self.golden("appj-b9", "12.8256", "month")

    def test_golden_c1_i(self) -> None:
        self.golden("appj-c1-i", "9.6857", "month")

    def test_golden_c1_ii(self) -> None:
        self.golden("appj-c1-ii", "11.8165", "month")

    def test_golden_c1_iii(self) -> None:
        self.golden("appj-c1-iii", "10.3379", "semimonth")

    def test_golden_c1_iv(self) -> None:
        self.golden("appj-c1-iv", "8.9708", "3 months")

    def test_golden_c1_v(self) -> None:
        self.golden("appj-c1-v", "14.9622", "week")

    def test_golden_c2_i(self) -> None:
        self.golden("appj-c2-i", "10.0829", "month")

    def test_golden_c2_ii(self) -> None:
        self.golden("appj-c2-ii", "28.4979", "4 weeks")

    def test_golden_c7_i(self) -> None:
        self.golden("appj-c7-i", "10.2501", "month")

    def test_golden_comment_22a1_4_step_rate(self) -> None:
        self.golden("comment-22a1-4-step", "10.7516", "month")

    def test_units_form_matches_the_dates_form(self) -> None:
        self.assertEqual(run_sample("c1-ii-units")[0].split(" ")[:2], run_sample("appj-c1-ii")[0].split(" ")[:2])

    def test_payments_one_period_late_miss_c1_i(self) -> None:
        unit, placed = resolve(read_disclosure(json.loads((SAMPLES / "appj-c1-i.json").read_text())))
        late = [flow._replace(pos=flow.pos + 1) for flow in placed.payments]
        wrong = solve(placed.advances, late, unit).apr
        self.assertEqual(wrong, Decimal("8.9453"))
        self.assertFalse(within_tolerance(wrong, Decimal("9.69"), False))


class ToleranceTests(unittest.TestCase):
    def test_regular_boundary_at_one_eighth(self) -> None:
        exact = Decimal("10.125")
        self.assertTrue(within_tolerance(exact, Decimal("10.00"), False))
        self.assertTrue(within_tolerance(exact, Decimal("10.25"), False))
        self.assertFalse(within_tolerance(exact, Decimal("9.99"), False))
        self.assertFalse(within_tolerance(exact, Decimal("10.26"), False))

    def test_c1_i_disclosed_985_fails_the_eighth(self) -> None:
        out, err, code = run_sample("c1-i-disclosed-985")
        self.assertEqual(code, 1)
        self.assertIn("apr-out-of-tolerance: disclosed 9.85 is 0.1643 above computed 9.6857; regular", out)

    def test_c7_i_quarter_point_passes_at_1045_and_fails_at_1055(self) -> None:
        self.assertEqual(run_sample("c7-i-disclosed-1045")[2], 0)
        out, err, code = run_sample("c7-i-disclosed-1055")
        self.assertEqual(code, 1)
        self.assertIn("class=irregular tolerance=0.25 within-tolerance=no", out)

    def test_odd_first_payment_stays_regular(self) -> None:
        self.assertIn(" class=regular ", run_sample("appj-c2-i")[0])
        self.assertIn(" class=regular ", run_sample("appj-c2-ii")[0])

    def test_odd_final_payment_stays_regular(self) -> None:
        text = one_loan(payments=[{"date": "2026-02-01", "amount": "230.00", "repeat": 23, "every": "month"},
                                  {"date": "2028-01-01", "amount": "100.00"}])
        self.assertIn(" class=regular ", check_text(text)[0])

    def test_multiple_advances_are_irregular(self) -> None:
        self.assertIn(" class=irregular ", run_sample("appj-c7-i")[0])

    def test_unequal_middle_payments_are_irregular(self) -> None:
        self.assertIn(" class=irregular ", run_sample("comment-22a1-4-step")[0])

    def test_a_skipped_month_is_irregular(self) -> None:
        text = one_loan(payments=[{"date": "2026-02-01", "amount": "600.00", "repeat": 5, "every": "month"},
                                  {"date": "2026-08-01", "amount": "600.00", "repeat": 5, "every": "month"}])
        self.assertIn(" class=irregular ", check_text(text)[0])


class InputTests(unittest.TestCase):
    def test_wrong_argument_count(self) -> None:
        self.assertEqual(run_bytes(b"", []), ("", "error: expected one FILE argument (or - for stdin)\n", 2))
        self.assertEqual(run_bytes(b"", ["a", "b"])[2], 2)

    def test_stdin_dash_reads_standard_input(self) -> None:
        out, err, code = run_bytes(one_loan().encode("utf-8"))
        self.assertEqual((err, code), ("", 0))
        self.assertTrue(out.startswith("summary apr=9.6857 "))

    def test_unreadable_file(self) -> None:
        def broken(path: str) -> bytes:
            raise OSError("no")

        out, err = io.StringIO(), io.StringIO()
        code = main(["missing.json"], io.BytesIO(b""), out, err, read_bytes=broken)
        self.assertEqual((out.getvalue(), err.getvalue(), code), ("", "error: cannot read input\n", 2))

    def test_invalid_json(self) -> None:
        self.assertEqual(run_bytes(b"{")[1:], ("error: invalid JSON\n", 2))

    def test_empty_input(self) -> None:
        self.assertEqual(run_bytes(b"")[1:], ("error: invalid JSON\n", 2))

    def test_nan_is_invalid_json(self) -> None:
        self.assertEqual(run_bytes(b'{"disclosed_apr": NaN}')[1:], ("error: invalid JSON\n", 2))

    def test_duplicate_key(self) -> None:
        self.assertEqual(run_bytes(b'{"a": 1, "a": 2}')[1:], ("error: duplicate key in a JSON object\n", 2))

    def test_not_utf8(self) -> None:
        self.assertEqual(run_bytes(b"\xff\xfe")[1:], ("error: input is not UTF-8\n", 2))

    def test_too_large(self) -> None:
        self.assertEqual(run_bytes(b" " * 1048577)[1:], ("error: input is too large\n", 2))

    def test_nesting_too_deep(self) -> None:
        self.assertEqual(run_bytes(b"[" * 100000)[1:], ("error: input nests too deeply\n", 2))
        self.assertEqual(run_bytes(b"[" * 65 + b"]" * 65)[1:], ("error: input nests too deeply\n", 2))
        self.assertEqual(run_bytes(b'{"a":' * 65 + b"1" + b"}" * 65)[1:], ("error: input nests too deeply\n", 2))

    def test_brackets_inside_strings_do_not_count_as_nesting(self) -> None:
        out, err, code = run_bytes(b'{"a": "' + b"[" * 200 + b'"}')
        self.assertEqual((out, code), ("", 2))
        self.assertTrue(err.startswith("error: invalid disclosure:"), err)
        self.assertEqual(run_bytes(b'{"a": "\\\\"' + b"[" * 65)[1:], ("error: input nests too deeply\n", 2))
        self.assertEqual(run_bytes(b'"' + b"[" * 200)[1:], ("error: invalid JSON\n", 2))

    def test_negative_amount_exits_2(self) -> None:
        out, code = check_text(one_loan(advances=[{"date": "2026-01-01", "amount": "-5000.00"}]))
        self.assertEqual(code, 2)
        self.assertEqual(out, "error: invalid disclosure: advance amount must be a positive decimal string with at most 2 decimals\n")

    def test_unsorted_dates_exit_2(self) -> None:
        text = one_loan(payments=[{"date": "2026-03-01", "amount": "230.00"}, {"date": "2026-02-01", "amount": "230.00"}])
        self.assertEqual(check_text(text), ("error: invalid disclosure: payment dates must be in strictly increasing order\n", 2))

    def test_no_payments_exit_2(self) -> None:
        self.assertEqual(check_text(one_loan(payments=[])),
                         ("error: invalid disclosure: payments must be a non-empty list\n", 2))

    def test_single_advance_single_payment_is_not_supported(self) -> None:
        text = one_loan(payments=[{"date": "2026-02-01", "amount": "5200.00"}])
        self.assertEqual(check_text(text),
                         ("error: invalid disclosure: a single advance with a single payment is not supported\n", 2))

    def test_payments_that_do_not_repay_exit_2(self) -> None:
        text = one_loan(payments=[{"date": "2026-02-01", "amount": "100.00", "repeat": 24, "every": "month"}])
        self.assertEqual(check_text(text), ("error: invalid disclosure: payments total less than the advances\n", 2))

    def test_unknown_key_and_bad_rate_exit_2(self) -> None:
        self.assertEqual(check_text(one_loan(extra=1))[1], 2)
        self.assertEqual(check_text(one_loan(disclosed_apr="9.6.9"))[1], 2)
        self.assertEqual(check_text(one_loan(disclosed_apr=9.69))[1], 2)

    def test_non_string_every_exits_2(self) -> None:
        for bad_every in (None, 42, [], {}, True):
            text = one_loan(payments=[{"date": "2026-02-01", "amount": "230.00", "repeat": 2, "every": bad_every}])
            out, err, code = run_bytes(text.encode("utf-8"))
            self.assertEqual((out, code), ("", 2), repr(bad_every))
            self.assertEqual(err, "error: invalid disclosure: every must be day, semimonth, N weeks or N months\n")

    def test_non_ascii_and_oversized_unit_period_counts_exit_2(self) -> None:
        bad_units = (
            "\u00b2 weeks",
            "\u0662 months",
            "9" * 5000 + " weeks",
            "02 weeks",
            "0 weeks",
        )
        for bad_unit in bad_units:
            unit_doc = one_loan(
                advances=[{"t": 0, "amount": "5000.00"}],
                payments=[{"t": 1, "amount": "2600.00"}, {"t": 2, "amount": "2600.00"}],
                unit_period=bad_unit,
            )
            out, err, code = run_bytes(unit_doc.encode("utf-8"))
            self.assertEqual((out, code), ("", 2), repr(bad_unit))
            self.assertEqual(err, "error: invalid disclosure: unit_period must be day, semimonth, N weeks or N months\n")

            every_doc = one_loan(
                payments=[{"date": "2026-02-01", "amount": "230.00", "repeat": 2, "every": bad_unit}],
            )
            out, err, code = run_bytes(every_doc.encode("utf-8"))
            self.assertEqual((out, code), ("", 2), repr(bad_unit))
            self.assertEqual(err, "error: invalid disclosure: every must be day, semimonth, N weeks or N months\n")

    def test_semimonth_day_31_exits_2(self) -> None:
        text = one_loan(
            advances=[{"date": "2026-01-15", "amount": "1000.00"}],
            payments=[{"date": "2026-01-31", "amount": "300.00", "repeat": 4, "every": "semimonth"}],
        )
        out, err, code = run_bytes(text.encode("utf-8"))
        self.assertEqual((out, code), ("", 2))
        self.assertEqual(err, "error: invalid disclosure: semimonth repeats require a start date on day 1 to 30\n")

    def test_repeated_date_overflow_exits_2(self) -> None:
        cases = [
            ("9999-11-01", "9999-12-01", 2, "month"),
            ("9999-12-01", "9999-12-16", 2, "semimonth"),
            ("9999-12-30", "9999-12-31", 2, "day"),
            ("9999-12-20", "9999-12-27", 2, "week"),
        ]
        for adv_date, pay_date, repeat, every in cases:
            text = json.dumps({
                "advances": [{"date": adv_date, "amount": "100.00"}],
                "payments": [{"date": pay_date, "amount": "60.00", "repeat": repeat, "every": every}],
                "disclosed_apr": "10.00",
            })
            out, err, code = run_bytes(text.encode("utf-8"))
            self.assertEqual((out, code), ("", 2), (adv_date, pay_date, every))
            self.assertEqual(err, "error: invalid disclosure: repeated dates exceed supported calendar range\n")

    def test_errors_never_raise_on_random_short_text(self) -> None:
        import random

        rng = random.Random(7)
        pieces = ['{', '}', '[', ']', '"advances"', '"payments"', '"date"', '"amount"', ':', ',', '"2026-01-01"',
                  '"5.00"', '1', 'null', '"every"', '"month"', '"repeat"', '"t"', '"f"', '"1/2"', '"unit_period"']
        for _ in range(2000):
            text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 14)))
            out, code = check_text(text)
            self.assertIn(code, (0, 1, 2))
            if code == 2:
                self.assertTrue(out.startswith("error: ") and out.count("\n") == 1)

    def test_output_is_one_line_per_finding_then_summary(self) -> None:
        out, err, code = run_sample("c1-i-disclosed-985")
        lines = out.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("summary apr=9.6857 disclosed=9.85 diff=0.1643 unit=month "))


if __name__ == "__main__":
    unittest.main()
