"""Static complement to measure_pytest_stdlib_imports.py: stdlib modules named by import statements anywhere in
the installed `_pytest` / `pytest` / `pluggy` sources (lazy and platform-specific imports a single run does not hit).

Usage: python3 tests/measure_pytest_static_imports.py   (one sorted name per line)
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import _pytest
import pluggy
import pytest


def top_names(path: Path) -> set[str]:
    out: set[str] = set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, OSError):
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.add(node.module.split(".")[0])
    return out


def main() -> int:
    roots = {Path(_pytest.__file__).parent, Path(pluggy.__file__).parent, Path(pytest.__file__).parent}
    names: set[str] = set()
    for root in roots:
        for f in root.rglob("*.py"):
            names |= top_names(f)
    for n in sorted(names & set(sys.stdlib_module_names)):
        print(n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
