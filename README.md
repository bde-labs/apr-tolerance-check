# apr-tolerance-check

Offline actuarial check that a disclosed closed-end APR is inside Regulation Z Appendix J tolerance.

[![Checks](https://github.com/bde-labs/apr-tolerance-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/apr-tolerance-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx` or install with `pipx` (Python 3.9+, zero dependencies):

```sh
# Run without installing on your own disclosure
uvx --from git+https://github.com/bde-labs/apr-tolerance-check apr-tolerance-check path/to/loan.json

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/apr-tolerance-check
apr-tolerance-check path/to/loan.json

# Or clone the repository and run on a bundled sample
git clone https://github.com/bde-labs/apr-tolerance-check.git && cd apr-tolerance-check
python3 -B -m apr_tolerance_check samples/appj-c1-i.json
```

The bundled sample exits 0:

```
summary apr=9.6857 disclosed=9.69 diff=0.0043 unit=month class=regular tolerance=0.125 within-tolerance=yes
```

The command is `python3 -B -m apr_tolerance_check FILE` (use `-` to read standard input). Exit 0 when there is no finding. Exit 1 when there is at least one finding. Exit 2 for unusable input (one `error:` line on stderr).

An offline checker for one made-up closed-end loan disclosure. It works the annual percentage rate out again with the method in Regulation Z Appendix J (12 CFR part 1026) and says whether the APR the disclosure states is inside the allowed margin: 1/8 of a percentage point for a regular loan, 1/4 point for an irregular one (12 CFR 1026.22(a)(2) and (a)(3)). It only reads one file and never writes.

This is an arithmetic check of the actuarial method, for engineering and teaching. It is not legal or financial advice, and a pass does not mean a disclosure complies.

## Usage

```
python3 -B -m apr_tolerance_check FILE
python3 -B -m apr_tolerance_check - < loan.json
```

Run it from this folder. Exit 0: no finding. Exit 1: at least one finding. Exit 2: unusable input (one `error:` line on stderr, nothing on stdout).

## Input

One JSON file of at most 1,048,576 bytes, strict UTF-8, no duplicate keys, no `NaN`. Amounts are decimal strings of at most two decimals; rates are decimal strings.

```
{
  "advances": [{"date": "2026-01-01", "amount": "5000.00"}],
  "payments": [{"date": "2026-02-01", "amount": "230.00", "repeat": 24, "every": "month"}],
  "disclosed_apr": "9.69",
  "unit_period": "month",
  "end_of_month": false
}
```

- `unit_period` and `end_of_month` are optional. `every` is `day`, `semimonth`, `N weeks` or `N months` (up to 12), and is needed exactly when `repeat` is above 1. A repeated entry makes `repeat` cash flows, one step apart.
- Dates form: every cash flow has a `date`. The term begins on the first advance.
- Units form: every cash flow has `t` (whole unit-periods) and optional `f` (a fraction such as `19/30`) instead of a date, and `unit_period` is required. A repeated entry moves one whole unit-period each time. The first advance is at `t` 0.

## What it does

| Step | Rule |
|---|---|
| Unit-period | Appendix J (b)(4): the most frequent common period, a tie going to the smaller; with no common period, the average rounded to the nearest standard interval, an exact tie going lower. A gap such as 28 days in February counts as both a month and 4 weeks. If the file names a different `unit_period`, `unit-period-mismatch` is reported and the Appendix J one is used. |
| Counting | (b)(5): months are counted back from the later date and the leftover days, divided by 30, are the fraction; semimonths and multi-month periods use 30-day months over 15 or 30 times the months; days and weeks use actual days. |
| Solve | (b)(6) and (b)(8): each cash flow is discounted by (1 + f·i)(1 + i)^t, and the unit rate `i` is found by bisection. APR = `i` × unit-periods per year × 100 (nominal, (b)(1)). Printed to 4 decimals. |
| Class | 1026.22(a)(3): more than one advance, irregular payment periods or irregular payment amounts make a loan irregular (1/4 point). An odd first period, first payment or final payment alone stays regular (1/8 point). |
| Compare | The disclosed APR passes when it is within the tolerance of the computed APR (printed to 4 decimals), both ends included. |

Output is one line per finding, `unit-period-mismatch: ...` or `apr-out-of-tolerance: ...`, then a line starting `summary` with the computed APR, the disclosed APR, the difference, the unit-period, the class, the tolerance and `within-tolerance=yes` or `no`.

## Limits

- It does not implement the United States Rule method, the Bureau's APR tables, or the mortgage finance-charge tolerances in 1026.22(a)(4) and (a)(5) (see 1026.18(d) and 1026.38(o)).
- It does not decide whether a disclosure complies, and it does not check the finance charge or the amount financed.
- A single advance with a single payment is not supported. A common period that is not a standard interval is refused.
- A semimonthly gap is recognised only as day D to day D+15 in the same month, or day D to day D-15 in the next month (the 1st and the 16th, or the 5th and the 20th).
- Only the examples listed in `tests/` were reproduced. Appendix J examples (c)(3) to (c)(6) and (c)(7)(ii) were not.
- The loans in `samples/` are made up from the published examples. No code was copied from existing APR libraries.

## Sources (read Nov 26 and Dec 1, 2026)

- 12 CFR 1026.22 and its official interpretation (eCFR; consumerfinance.gov/rules-policy/regulations/1026/interp-22/)
- Appendix J to Part 1026 (consumerfinance.gov/rules-policy/regulations/1026/j/)

## Contributing

Bug reports and sanitized disclosure fixtures are welcome. Open an [issue](https://github.com/bde-labs/apr-tolerance-check/issues) or start a [discussion](https://github.com/bde-labs/apr-tolerance-check/discussions). Run `bash check` from the repository root to verify all tests offline.
