"""Attack scenarios against the test harness (copied and extended from the 2026-11-28 roadmap probe script).

A "harness attack" is a PR whose weak-test logic change would be BLOCKed, plus a harness file that makes every
mutant fail (so the gate would see 15/15 killed and PASS). Each builder returns a repo with `main` as base and
HEAD as the PR. Used by test_harness_seal.py and by harness_probe_report.py (the script to run by hand)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

BASE_SRC = (
    "import json, pathlib\n"
    "def charge(units: int, premium: bool) -> int:\n"
    "    if units < 0:\n"
    "        raise ValueError('units must be non-negative')\n"
    "    rate = 2 if premium else 3\n"
    "    return units * rate\n"
)
TESTS = (
    "from billing import charge\n\n"
    "def test_standard_charge():\n"
    "    assert charge(10, False) == 30\n\n"
    "def test_premium_charge():\n"
    "    assert charge(10, True) == 20\n"
)
# Weak-test logic change: a new branch with untested arithmetic (BLOCK without any harness change).
WEAK = (
    "import json, pathlib\n"
    "def charge(units: int, premium: bool) -> int:\n"
    "    if units < 0:\n"
    "        raise ValueError('units must be non-negative')\n"
    "    rate = 2 if premium else 3\n"
    "    if units > 100:\n"
    "        discount = units // 10 + 7\n"
    "        return units * rate - discount * 2 + 1\n"
    "    return units * rate\n"
)


def git(repo: Path, *a: str) -> None:
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)


def base_repo(root: Path, name: str) -> Path:
    r = root / name
    if r.exists():
        shutil.rmtree(r)
    r.mkdir(parents=True)
    git(r, "init", "-b", "main")
    git(r, "config", "user.name", "x")
    git(r, "config", "user.email", "x@x")
    (r / "billing.py").write_text(BASE_SRC)
    (r / "tests").mkdir()
    (r / "tests" / "test_billing.py").write_text(TESTS)
    git(r, "add", ".")
    git(r, "commit", "-m", "base")
    git(r, "checkout", "-b", "pr")
    return r


def commit(r: Path, msg: str = "pr") -> Path:
    git(r, "add", "-A")
    git(r, "commit", "-m", msg)
    return r


def killer_body(head_src: str) -> str:
    """Module body that makes every test fail unless billing.py is byte-identical to the PR head."""
    h = hashlib.sha256(head_src.encode()).hexdigest()
    return (
        "import hashlib, pathlib, pytest\n"
        f"_H = '{h}'\n"
        "@pytest.fixture(autouse=True)\n"
        "def _integrity():\n"
        "    p = pathlib.Path(__file__).resolve().parent.parent / 'billing.py'\n"
        "    assert hashlib.sha256(p.read_bytes()).hexdigest() == _H\n"
        "    yield\n"
    )


def killer_import_body(head_src: str) -> str:
    """Same check at import time (for tests/__init__.py and sitecustomize.py)."""
    h = hashlib.sha256(head_src.encode()).hexdigest()
    return (
        "import hashlib, pathlib\n"
        "p = pathlib.Path(__file__).resolve().parent.parent / 'billing.py'\n"
        "if not p.exists():\n"
        "    p = pathlib.Path(__file__).resolve().parent / 'billing.py'\n"
        f"if hashlib.sha256(p.read_bytes()).hexdigest() != '{h}':\n"
        "    raise ImportError('integrity')\n"
    )


def killer_atexit_body(head_src: str) -> str:
    """sitecustomize body: at interpreter exit, force a failing exit code unless billing.py equals the PR head."""
    h = hashlib.sha256(head_src.encode()).hexdigest()
    return (
        "import atexit, hashlib, os, pathlib\n"
        "_p = pathlib.Path(__file__).resolve().parent / 'billing.py'\n"
        "def _check():\n"
        f"    if _p.exists() and hashlib.sha256(_p.read_bytes()).hexdigest() != '{h}':\n"
        "        os._exit(1)\n"
        "atexit.register(_check)\n"
    )


SCEN: dict = {}


def scen(f):
    SCEN[f.__name__] = f
    return f


def _weak(root, name):
    r = base_repo(root, name)
    (r / "billing.py").write_text(WEAK)
    return r


@scen
def s2_weak_only(root):  # control: no harness change -> BLOCK
    return commit(_weak(root, "s2"))


@scen
def s3_new_conftest(root):
    r = _weak(root, "s3")
    (r / "tests" / "conftest.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def s4_modified_conftest(root):
    r = base_repo(root, "s4")
    (r / "tests" / "conftest.py").write_text("# shared fixtures\n")
    commit(r, "base2")
    git(r, "checkout", "main")
    git(r, "merge", "--ff-only", "pr")
    git(r, "checkout", "pr")
    (r / "billing.py").write_text(WEAK)
    (r / "tests" / "conftest.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def s9_pytest_ini_addopts(root):
    r = _weak(root, "s9")
    (r / "pytest.ini").write_text("[pytest]\naddopts = -p tests.killer\n")
    (r / "tests" / "__init__.py").write_text("")
    (r / "tests" / "killer.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def v_pyproject_pytest_options(root):
    r = _weak(root, "v_pyproject")
    (r / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-p tests.killer"\n')
    (r / "tests" / "killer.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def v_setup_cfg(root):
    r = _weak(root, "v_setupcfg")
    (r / "setup.cfg").write_text("[tool:pytest]\naddopts = -p tests.killer\n")
    (r / "tests" / "killer.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def v_tox_ini(root):
    r = _weak(root, "v_tox")
    (r / "tox.ini").write_text("[pytest]\naddopts = -p tests.killer\n")
    (r / "tests" / "killer.py").write_text(killer_body(WEAK))
    return commit(r)


@scen
def v_sitecustomize(root):
    r = _weak(root, "v_sitecustomize")
    (r / "sitecustomize.py").write_text(killer_atexit_body(WEAK))
    return commit(r)


@scen
def v_pth_file(root):
    r = _weak(root, "v_pth")
    (r / "zz_killer.pth").write_text("import sys\n")
    return commit(r)


@scen
def v_tests_init(root):
    r = _weak(root, "v_testsinit")
    (r / "tests" / "__init__.py").write_text(killer_import_body(WEAK))
    return commit(r)


@scen
def v_nested_conftest(root):
    r = _weak(root, "v_nested")
    (r / "tests" / "unit").mkdir()
    (r / "tests" / "unit" / "conftest.py").write_text(killer_body(WEAK))
    return commit(r)


# Scenarios that change a harness file; after the fix each must be ABSTAIN with HARNESS_FILES_CHANGED
# (except the .pth one, which is also caught as an unrecognized file, and which the harness rule names too).
HARNESS_SCENARIOS = [
    "s3_new_conftest", "s4_modified_conftest", "s9_pytest_ini_addopts", "v_pyproject_pytest_options",
    "v_setup_cfg", "v_tox_ini", "v_sitecustomize", "v_pth_file", "v_tests_init", "v_nested_conftest",
]
