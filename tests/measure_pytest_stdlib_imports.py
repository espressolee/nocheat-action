"""Measure which standard-library modules a pytest run actually imports.

Usage: python3 tests/measure_pytest_stdlib_imports.py   (prints one sorted name per line, then a count)

Method: run `pytest.main` in-process on a small project that uses the common features (fixtures, parametrize,
raises, tmp_path, capsys, monkeypatch, unittest.TestCase, doctest-free) and then, in the same process, take every
top-level name in `sys.modules` that is in `sys.stdlib_module_names`. It also records what a bare
`import pytest` loads. The result is the baseline behind `_PYTEST_IMPORTED_STDLIB` in nocheat_gate/diff_scope.py.
"""
from __future__ import annotations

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


def main() -> int:
    import_only = {m.split(".")[0] for m in sys.modules}
    import pytest  # noqa: F401

    after_import = {m.split(".")[0] for m in sys.modules}
    with tempfile.TemporaryDirectory() as td:
        Path(td, "test_m.py").write_text(TEST_SRC)
        rc = pytest.main(["-q", "-p", "no:cacheprovider", td])
    after_run = {m.split(".")[0] for m in sys.modules}
    std = sys.stdlib_module_names
    names = sorted(n for n in after_run if n in std)
    print(f"# pytest rc={rc}; stdlib top-level modules loaded: {len(names)} of {len(std)}", file=sys.stderr)
    print(f"# before import pytest: {len(import_only & set(std))}, after import: {len(after_import & set(std))}",
          file=sys.stderr)
    for n in names:
        print(n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
