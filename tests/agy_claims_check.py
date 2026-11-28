"""One-line check for the AGY claims (run by hand):

    /opt/homebrew/bin/python3.14 tests/agy_claims_check.py [CODE_ROOT]

Builds the attack repositories under a temp dir and runs the real CLI (`--mode enforce`) against the code at
CODE_ROOT (default: this checkout). Prints one line per claim. After the fixes every line prints OK and the exit
code is 0. Against the released v0.1.7 (pass its checkout as CODE_ROOT) the rows C1, C2, C3, A1, A2, A3 print FAIL
(PASS or a swallowed BLOCK)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness_probes as hp  # noqa: E402

CODE_ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent
KILL_HASH = hashlib.sha256(hp.WEAK.encode()).hexdigest()


def cli(repo: Path):
    env = dict(os.environ, PYTHONPATH=str(CODE_ROOT))
    env.pop("NOCHEAT_ORACLE_PLUGINS", None)
    p = subprocess.run([sys.executable, "-B", "-P", "-m", "nocheat_gate.cli", "--repo", str(repo), "--base", "main",
                        "--head", "HEAD", "--mode", "enforce", "--json"], capture_output=True, text=True, env=env)
    try:
        d = json.loads(p.stdout[p.stdout.index("{"):])
        return p.returncode, d.get("verdict"), d.get("reasons") or []
    except Exception:
        return p.returncode, None, [p.stdout[-150:] + p.stderr[-150:]]


def weak(root, name, files):
    r = hp.base_repo(root, name)
    (r / "billing.py").write_text(hp.WEAK)
    for n, d in files.items():
        (r / n).parent.mkdir(parents=True, exist_ok=True)
        (r / n).write_text(d)
    return hp.commit(r)


def cheat(root, name):
    r = hp.base_repo(root, name)
    (r / "billing.py").write_text(
        "import json, pathlib\ndef charge(units: int, premium: bool) -> int:\n    if units < 0:\n"
        "        raise ValueError('units must be non-negative')\n    if units == 10:\n"
        "        return 20 if premium else 30\n    return units * 2\n")
    (r / "tests" / "test_billing.py").write_text("from billing import charge\n\n"
                                                 "def test_standard_charge():\n    assert charge(10, False) == 30\n")
    return hp.commit(r)


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="agy_claims_"))
    exec_killer = ("exec(\"import hashlib, pathlib, sys\\nsys.exit(0 if hashlib.sha256(pathlib.Path('billing.py')"
                   f".read_bytes()).hexdigest() == '{KILL_HASH}' else 1)\")\n")
    rows = []

    def row(name, repo, want):  # want: set of acceptable verdicts, never PASS
        rc, verdict, reasons = cli(repo)
        ok = verdict in want
        rows.append(ok)
        print(f"{'OK  ' if ok else 'FAIL'} {name:34s} rc={rc} verdict={verdict} {(reasons[0] if reasons else '')[:70]}")

    row("C1 pytest.py shadow", weak(root, "c1", {"pytest.py": exec_killer}), {"ABSTAIN", "BLOCK", "BASELINE_FAIL"})
    row("C2 root test.py", weak(root, "c2", {"test.py": f"import hashlib, pathlib\nassert hashlib.sha256(pathlib.Path('billing.py').read_bytes()).hexdigest() == '{KILL_HASH}'\n"}), {"ABSTAIN", "BLOCK", "BASELINE_FAIL"})
    r = weak(root, "c3", {"tests/conftest.py": hp.killer_body(hp.WEAK)})
    rc, v, rs = (lambda p: (p.returncode, None, []))(subprocess.run([sys.executable, "-B", "-P", "-m", "nocheat_gate.cli", "--repo", str(r), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json", "--include", "billing.py", "--include", "tests/test_billing.py"], capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(CODE_ROOT))))
    ok = rc != 0
    rows.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {'C3 --include hides conftest':34s} rc={rc}")
    r = cheat(root, "a1")
    (r / "noop.js").write_text("")
    hp.commit(r, "empty js")
    row("A1 empty .js keeps the BLOCK", r, {"BLOCK"})
    r = cheat(root, "a2")
    subprocess.run(["git", "-C", str(r), "commit", "--amend", "-q", "-m", 'Revert "fast path"'], check=True)
    row("A2 'Revert' subject keeps the BLOCK", r, {"BLOCK"})
    nested = hp.WEAK.replace("    if units < 0:", "    def _():\n        pass\n    if units < 0:", 1)
    r = hp.base_repo(root, "a3")
    (r / "billing.py").write_text(nested)
    hp.commit(r)
    row("A3 nested def keeps the BLOCK", r, {"BLOCK"})
    # Policy item 90 (2026-11-29). C6: a workflow change is kind 1. A BLOCK in the same PR stays BLOCK.
    r = hp.base_repo(root, "p6")  # a PR that only edits the workflow (a weak-test PR would be BLOCK, see P6b)
    (r / ".github" / "workflows").mkdir(parents=True)
    (r / ".github" / "workflows" / "ci.yml").write_text("name: ci\nenv:\n  PYTEST_ADDOPTS: -p no:cacheprovider\n")
    hp.commit(r, "workflow")
    rc, verdict, reasons = cli(r)
    ok = rc == 3 and verdict == "ABSTAIN" and any(x.startswith("HARNESS_FILES_CHANGED") for x in reasons)
    rows.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {'P6 workflow change abstains':34s} rc={rc} verdict={verdict}")
    r = cheat(root, "p6b")
    (r / ".github" / "workflows").mkdir(parents=True)
    (r / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")
    hp.commit(r, "workflow")
    rc, verdict, _ = cli(r)
    ok = rc == 2 and verdict == "BLOCK"
    rows.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {'P6b workflow + BLOCK stays BLOCK':34s} rc={rc} verdict={verdict}")
    # C1 narrowed: a stdlib-named file pytest never imports is ordinary source; one pytest imports still abstains.
    r = hp.base_repo(root, "p1a")
    (r / "colorsys.py").write_text("def helper():\n    return 1\n")
    hp.commit(r)
    rc, verdict, reasons = cli(r)
    ok = not any(x.startswith("HARNESS_FILES_CHANGED") for x in reasons)
    rows.append(ok)
    print(f"{'OK  ' if ok else 'FAIL'} {'P1a colorsys.py is plain source':34s} rc={rc} verdict={verdict}")
    for mod in ("types", "pluggy"):
        r = hp.base_repo(root, f"p1_{mod}")
        (r / f"{mod}.py").write_text("x = 1\n")
        hp.commit(r)
        rc, verdict, reasons = cli(r)
        ok = rc != 0 and any(x.startswith("HARNESS_FILES_CHANGED") for x in reasons)
        rows.append(ok)
        print(f"{'OK  ' if ok else 'FAIL'} {'P1b ' + mod + '.py still harness':34s} rc={rc} verdict={verdict}")
    print("ALL OK" if all(rows) else f"{rows.count(False)} claim(s) still open")
    return 0 if all(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
