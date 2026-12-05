"""Smoke test for the packaged console script."""
import importlib
import inspect
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def project_scripts(path):
    found = {}
    in_scripts = False
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_scripts = line == "[project.scripts]"
            continue
        if not in_scripts or not line or line.startswith("#"):
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        found[name.strip()] = value
    return found


def load_entry(target):
    module_name, func_name = target.split(":")
    module = importlib.import_module(module_name)
    return getattr(module, func_name)


def invoke(func, argv):
    out = io.StringIO()
    err = io.StringIO()
    saved = sys.argv
    sys.argv = list(argv)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = func()
    finally:
        sys.argv = saved
    return code, out.getvalue(), err.getvalue()


class ConsoleScriptTest(unittest.TestCase):
    def test_packaged_command_runs_sample(self):
        scripts = project_scripts(ROOT / "pyproject.toml")
        self.assertEqual(scripts, {"apr-tolerance-check": "apr_tolerance_check.cli:main_cli"})
        func = load_entry(scripts["apr-tolerance-check"])
        required = [
            item for item in inspect.signature(func).parameters.values()
            if item.default is inspect.Parameter.empty
            and item.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        self.assertEqual(required, [])
        code, out, _err = invoke(func, ["apr-tolerance-check", str(ROOT / "samples" / "appj-c1-i.json")])
        self.assertEqual(code, 0)
        self.assertIn("within-tolerance=yes", out)
        bad, _out, err = invoke(func, ["apr-tolerance-check"])
        self.assertEqual(bad, 2)
        self.assertIn("error:", err)


if __name__ == "__main__":
    unittest.main()
