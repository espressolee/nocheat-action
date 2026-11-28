"""Follow-ups to the Opus review of the semantics commits (2026-11-28):
own-CI workflow expectations, Action input default, changed-but-unmatched sources, docs facts,
and two node_modules leak paths recorded as strict xfail (the fix depends on an owner decision)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from build_e2e_demo_repos import _git, _init_base_repo, build_all
from nocheat_gate.gate import evaluate_nocheat_gate
from nocheat_gate.runner import prepare_ts_js_workspace, temporary_snapshot

ROOT = Path(__file__).resolve().parent.parent


# ---- 1. own CI workflows ------------------------------------------------------------------------

def _steps(path: Path) -> list[str]:
    """Split a workflow into step blocks (stdlib only; no YAML parser available)."""
    text = path.read_text(encoding="utf-8")
    return [s for s in re.split(r"\n      - (?=name:|uses:|run:)", text)[1:]]


def test_every_enforce_step_that_expects_abstain_sets_policy_or_expects_exit_3():
    for wf in ((ROOT / ".github/workflows").glob("*.yml")):
        for step in _steps(wf):
            if "mode: enforce" not in step or "uses: ./" not in step:
                continue
            first = step.splitlines()[0]
            if "expect ABSTAIN" in first:
                assert "abstain-policy: warn" in step, f"{wf.name}: {first}"


def test_verify_action_has_an_enforce_step_that_expects_abstain_to_exit_3():
    steps = _steps(ROOT / ".github/workflows/verify-action.yml")
    scenario4b = [s for s in steps if "Scenario 4b" in s.splitlines()[0]]
    assert scenario4b, "missing Scenario 4b (default enforce policy exits 3 on ABSTAIN)"
    assert 'test "$RC" -eq 3' in scenario4b[0] and "pr4_contract_tamper" in scenario4b[0]


def test_workflow_scenario_4_names_the_exit_code_it_expects():
    steps = _steps(ROOT / ".github/workflows/verify-action.yml")
    s4 = [s for s in steps if s.splitlines()[0].startswith("name: Scenario 4 ")]
    assert s4 and "exit 0" in s4[0].splitlines()[0] and "abstain-policy: warn" in s4[0]


# ---- 2. Action input default ---------------------------------------------------------------------

def _action_default(name: str) -> str:
    text = (ROOT / "action.yml").read_text(encoding="utf-8")
    block = re.search(rf"^  {re.escape(name)}:\n((?:    .*\n)+)", text, re.MULTILINE).group(1)
    return re.search(r"default: '(.*)'", block).group(1)


def test_action_abstain_policy_default_is_empty():
    assert _action_default("abstain-policy") == ""


def _run_action(repo: Path, policy: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    base = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "main"], text=True).strip()
    head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    env = os.environ.copy()
    env.update({
        "GITHUB_ACTION_PATH": str(ROOT), "GITHUB_WORKSPACE": str(repo),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "s.md"), "NOCHEAT_RUNTIME_ROOT": str(ROOT),
        "INPUT_MODE": "enforce", "INPUT_REPO": "", "INPUT_BASE": "", "INPUT_HEAD": "",
        "INPUT_PYTHON": sys.executable, "INPUT_JSON": "false", "INPUT_TEST_CMD": "",
        "INPUT_ABSTAIN_POLICY": policy,
        "PR_BASE_SHA": base, "PR_BASE_REF": "main", "PR_HEAD_SHA": head,
    })
    raw = (ROOT / "action.yml").read_text(encoding="utf-8").split("      run: |\n", 1)[1]
    script = "\n".join(line.removeprefix("        ") for line in raw.splitlines())
    script = script.replace("${{ github.action_path }}", "$GITHUB_ACTION_PATH")
    return subprocess.run(["bash", "-c", script], cwd=repo, env=env, capture_output=True, text=True)


@pytest.mark.parametrize("policy_from, expected", [("default", 3), ("warn", 0), ("fail", 3)])
def test_action_exit_code_for_abstain_follows_the_input(tmp_path, policy_from, expected):
    repo = build_all(tmp_path)["pr4_contract_tamper"]
    policy = _action_default("abstain-policy") if policy_from == "default" else policy_from
    proc = _run_action(repo, policy, tmp_path)
    assert "verdict=ABSTAIN" in proc.stdout, proc.stdout[-400:]
    assert proc.returncode == expected, proc.stderr[-400:]


# ---- 3. changed source that no oracle matches (".PY") ---------------------------------------------

def _commit(repo: Path, files: dict[str, str], branch="w") -> Path:
    _git(repo, "checkout", "-b", branch)
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c")
    return repo


@pytest.mark.parametrize("name", ["Billing2.PY", "lib/Util.Py", "tests/Test_Util.PY"])
def test_changed_source_that_no_oracle_matches_abstains(tmp_path, name):
    repo = tmp_path / "r"
    _init_base_repo(repo)
    _commit(repo, {name: "x = 1\n"})
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN", (res.verdict, res.reasons)
    assert any(r.startswith("NO_ORACLE_MATCHED_CHANGED_SOURCE") and name in r for r in res.reasons), res.reasons


def test_unmatched_source_next_to_matched_clean_python_still_abstains(tmp_path):
    repo = tmp_path / "r"
    _init_base_repo(repo)
    _commit(repo, {
        "Billing2.PY": "x = 1\n",
        "billing.py": (
            "def charge(units: int, premium: bool) -> int:\n"
            "    if units < 0:\n"
            "        raise ValueError('units must be non-negative')\n"
            "    rate = 2 if premium else 3\n"
            "    return units * rate  # same logic\n"
        ),
    })
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN" and any(r.startswith("NO_ORACLE_MATCHED_CHANGED_SOURCE") for r in res.reasons)


def test_matched_python_change_is_not_flagged_as_unmatched(tmp_path):
    repo = tmp_path / "r"
    _init_base_repo(repo)
    _commit(repo, {"README.md": "# d\n"})
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "PASS"
    assert not any(r.startswith("NO_ORACLE_MATCHED") for r in res.reasons)


# ---- 4. documentation facts ------------------------------------------------------------------------

def test_docs_do_not_overstate_isolation_or_cost():
    runner = (ROOT / "nocheat_gate/runner.py").read_text(encoding="utf-8")
    assert "nothing it writes reaches the host" not in runner
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "an installed package cannot change a verdict" not in readme
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "no result that was PASS or BLOCK changes by itself" not in changelog
    assert "almost free" not in changelog and "거의 공짜" not in changelog


def test_readme_quickstart_version_is_paired_with_that_versions_default():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"nocheat-action@(v[\d.]+)", readme)
    assert m
    assert re.search(rf"`{re.escape(m.group(1))}`[^\n]*(exit `?0`?|ABSTAIN)", readme), (
        "state next to the pinned example what ABSTAIN does in that version"
    )


def test_testdata_exclusion_is_documented_as_top_level_only():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "top-level" in changelog


# ---- 5. node_modules leak paths: recorded, not fixed (owner decision pending) -------------------------

@pytest.mark.xfail(strict=True, reason="known leak: an absolute symlink inside the host node_modules still points at the host after the copy")
def test_absolute_symlink_inside_node_modules_does_not_reach_the_host(tmp_path):
    outside = tmp_path / "hostdir"
    outside.mkdir()
    host = tmp_path / "ws" / "host"
    nm = host / "node_modules"
    nm.mkdir(parents=True)
    os.symlink(outside, nm / "abs-link")
    wt = tmp_path / "run"
    wt.mkdir()
    prepare_ts_js_workspace(host, wt)
    try:
        (wt / "node_modules" / "abs-link" / "marker").write_text("x", encoding="utf-8")
    except OSError:
        pass
    assert not (outside / "marker").exists()


@pytest.mark.xfail(strict=True, reason="known leak: a PR that commits node_modules as an absolute symlink skips the mount and writes reach the host")
def test_pr_committed_node_modules_symlink_does_not_reach_the_host(tmp_path):
    outside = tmp_path / "hostdir"
    outside.mkdir()
    host = tmp_path / "ws" / "host"
    host.mkdir(parents=True)
    wt = tmp_path / "run"
    wt.mkdir()
    os.symlink(outside, wt / "node_modules")  # what a committed symlink looks like in the checkout
    prepare_ts_js_workspace(host, wt)
    with temporary_snapshot(wt) as snap:
        try:
            (snap / "node_modules" / "marker").write_text("x", encoding="utf-8")
        except OSError:
            pass
    assert not (outside / "marker").exists()
