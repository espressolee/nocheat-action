"""Measure which modules a real `python -B -m pytest` run (the command the gate runs) imports.

Usage: python3 tests/measure_pytest_stdlib_imports.py   (prints `<kind> <name>` per line, then counts on stderr)

Method (REVIEW_AGY_FINAL #1): the gate runs `[sys.executable, "-B", "-m", "pytest", "-x", "-q", "--no-header",
"--tb=line", ...]` in a SUBPROCESS with the checkout first on PYTHONPATH (runner.run_test_command / _build_env).
So this script does exactly that, twice (a passing suite and a failing one, whose report imports more), with a
tiny `-p` plugin that dumps `sys.modules` at interpreter exit. Every top-level module the run loaded is reported
with how it was found:

  path      found on sys.path, so a same-named file in the checkout (first on PYTHONPATH) shadows it
  frozen    frozen into this interpreter (a release CPython finds it before sys.path; a build with
            `-X frozen_modules=off` does not)
  builtin   compiled into the interpreter, never shadowable

An in-process `pytest.main()` (the earlier method) misses what `-m` and interpreter start-up load (`runpy`,
`site`'s imports, `.pth` hooks such as `_virtualenv`) and was run on one Python only. `_PYTEST_IMPORTED_STDLIB` /
`_SHADOWABLE_MODULES` in nocheat_gate/diff_scope.py must contain every name this script reports on every supported
Python (3.11-3.14); test_review_agy_final.py checks that on the interpreter that runs the tests.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

TEST_SRC = '''
import unittest
import pytest


@pytest.fixture
def val():
    return 3


@pytest.mark.parametrize("a,b", [(1, 2), (2, 3)])
def test_param(a, b):
    assert a < b


def test_raises():
    with pytest.raises(ZeroDivisionError):
        1 / 0


def test_tmp(tmp_path, capsys, monkeypatch, val):
    (tmp_path / "x.txt").write_text("hi")
    monkeypatch.setenv("X", "1")
    print("out")
    assert capsys.readouterr().out == "out\\n"


def test_approx():
    assert 0.1 + 0.2 == pytest.approx(0.3)


class TestU(unittest.TestCase):
    def test_a(self):
        self.assertEqual(1, 1)
'''
FAILING_SRC = '''
def test_fails():
    assert {"a": [1, 2, 3], "b": "x" * 50} == {"a": [1, 2, 4], "b": "y" * 50}
'''
# Imports nothing but sys and atexit (both builtin) and reads os from sys.modules, so it adds nothing it measures.
DUMP_PLUGIN = '''
import atexit, sys

def _dump():
    out = []
    for name, mod in list(sys.modules.items()):
        if "." in name or name in ("__main__", "_nocheat_dump"):
            continue
        spec = getattr(mod, "__spec__", None)
        origin = getattr(spec, "origin", None) if spec is not None else None
        kind = "builtin" if origin == "built-in" or name in sys.builtin_module_names else (
            "frozen" if origin == "frozen" else "path")
        out.append(kind + " " + name)
    with open(sys.modules["os"].environ["NOCHEAT_DUMP"], "w") as f:  # os is loaded at start-up anyway
        f.write("\\n".join(sorted(out)))

atexit.register(_dump)
'''


def measure(python: str = sys.executable) -> dict[str, str]:
    """{top-level module name: 'path' | 'frozen' | 'builtin'} loaded by `python -B -m pytest` runs."""
    found: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as td:
        plugin_dir = Path(td, "plugin")
        plugin_dir.mkdir()
        (plugin_dir / "_nocheat_dump.py").write_text(DUMP_PLUGIN)
        for label, src in (("pass", TEST_SRC), ("fail", FAILING_SRC)):
            proj = Path(td, label)
            proj.mkdir()
            (proj / "test_m.py").write_text(src)
            dump = Path(td, f"{label}.txt")
            env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
            env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1", NOCHEAT_DUMP=str(dump),
                       PYTHONPATH=os.pathsep.join([str(proj), str(plugin_dir)]))
            subprocess.run([python, "-B", "-m", "pytest", "-x", "-q", "--no-header", "--tb=line",
                            "-p", "_nocheat_dump", "test_m.py"], cwd=proj, env=env, capture_output=True, timeout=120)
            if not dump.exists():
                raise RuntimeError(f"no module dump from {python} ({label} run)")
            for line in dump.read_text().splitlines():
                kind, name = line.split(" ", 1)
                found.setdefault(name, kind)
    found.pop("test_m", None)
    return found


def main() -> int:
    python = sys.argv[1] if len(sys.argv) > 1 else sys.executable
    found = measure(python)
    for name in sorted(found):
        print(f"{found[name]} {name}")
    kinds = {k: sum(1 for v in found.values() if v == k) for k in ("path", "frozen", "builtin")}
    print(f"# {python}: {len(found)} top-level modules {kinds}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
