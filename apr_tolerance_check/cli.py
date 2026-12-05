"""Command line: python3 -B -m apr_tolerance_check FILE (or - for stdin)."""
import sys
from decimal import Decimal
from typing import BinaryIO, Callable, List, Optional, TextIO, Tuple

from apr_tolerance_check.counting import unit_name
from apr_tolerance_check.disclosure import InputError, load_json, read_disclosure, resolve
from apr_tolerance_check.solver import is_irregular, solve, tolerance_for, within_tolerance

FOUR = Decimal("0.0001")


def read_file(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(1048577)


def check_data(data: object) -> Tuple[str, int]:
    """Return (stdout text, exit code) for parsed JSON; raises InputError for unusable input."""
    disclosure = read_disclosure(data)
    unit, placed = resolve(disclosure)
    solution = solve(placed.advances, placed.payments, unit)
    irregular = is_irregular(placed, unit)
    lines: List[str] = []
    if placed.file_unit is not None and placed.file_unit != unit:
        lines.append("unit-period-mismatch: file says %s, Appendix J (b)(4) gives %s"
                     % (unit_name(placed.file_unit), unit_name(unit)))
    tolerance = tolerance_for(irregular)
    passed = within_tolerance(solution.apr, placed.disclosed, irregular)
    difference = (placed.disclosed - solution.apr).quantize(FOUR)
    if not passed:
        direction = "above" if difference > 0 else "below"
        lines.append("apr-out-of-tolerance: disclosed %s is %s %s computed %s; %s transactions allow %s"
                     % (placed.disclosed, abs(difference), direction, solution.apr,
                        "irregular" if irregular else "regular", tolerance))
    lines.append("summary apr=%s disclosed=%s diff=%s unit=%s class=%s tolerance=%s within-tolerance=%s"
                 % (solution.apr, placed.disclosed, difference, unit_name(unit),
                    "irregular" if irregular else "regular", tolerance, "yes" if passed else "no"))
    return "\n".join(lines) + "\n", (0 if passed and not lines[:-1] else 1)


def check_text(text: str) -> Tuple[str, int]:
    """Check one disclosure given as JSON text; an unusable one returns its 'error:' line and exit 2."""
    try:
        return check_data(load_json(text.encode("utf-8")))
    except InputError as problem:
        return "error: %s\n" % problem, 2


def main(argv: List[str], stdin: BinaryIO, out: TextIO, err: TextIO,
         read_bytes: Callable[[str], bytes] = read_file) -> int:
    if len(argv) != 1:
        err.write("error: expected one FILE argument (or - for stdin)\n")
        return 2
    try:
        raw = stdin.read(1048577) if argv[0] == "-" else read_bytes(argv[0])
    except OSError:
        err.write("error: cannot read input\n")
        return 2
    try:
        text, code = check_data(load_json(raw))
    except InputError as problem:
        err.write("error: %s\n" % problem)
        return 2
    out.write(text)
    return code


def main_cli() -> int:
    return main(sys.argv[1:], sys.stdin.buffer, sys.stdout, sys.stderr)
