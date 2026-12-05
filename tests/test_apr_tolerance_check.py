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
