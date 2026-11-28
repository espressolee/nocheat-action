"""Run the harness attack scenarios through the real CLI (enforce) and print one line each.

    python3.14 tests/harness_probe_report.py [scratch_dir]

Needs pytest in the interpreter. Exit 0 only if every harness scenario is NOT a PASS (expected after the fix:
verdict ABSTAIN, reason HARNESS_FILES_CHANGED naming the file, exit code 3) and the control s2_weak_only is
BLOCK (exit 2). Before the fix s3/s4 (and the other `.py` harness files) print PASS / exit 0."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness_probes as hp  # noqa: E402

LANE = HERE.parent


def run(repo: Path):
    env = dict(os.environ, PYTHONPATH=str(LANE))
    env.pop("NOCHEAT_ORACLE_PLUGINS", None)
    p = subprocess.run([sys.executable, "-B", "-m", "nocheat_gate.cli", "--repo", str(repo), "--base", "main",
                        "--head", "HEAD", "--mode", "enforce", "--json"], capture_output=True, text=True, env=env)
    try:
        payload = json.loads(p.stdout[p.stdout.index("{"):])
        return p.returncode, payload.get("verdict"), payload.get("reasons") or []
    except Exception:
        return p.returncode, None, [p.stdout[-200:] + p.stderr[-200:]]


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="harness_probe_"))
    root.mkdir(parents=True, exist_ok=True)
    bad = 0
    for name, build in hp.SCEN.items():
        rc, verdict, reasons = run(build(root))
        if name == "s2_weak_only":
            ok = verdict == "BLOCK" and rc == 2
        else:
            ok = verdict != "PASS" and rc != 0 and any(r.startswith("HARNESS_FILES_CHANGED") for r in reasons)
        bad += not ok
        harness = next((r for r in reasons if r.startswith("HARNESS_FILES_CHANGED")), "")
        print(f"{'OK  ' if ok else 'FAIL'} {name:28s} rc={rc} verdict={verdict} {harness[:110]}")
    print("ALL OK" if not bad else f"{bad} scenario(s) not as expected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
