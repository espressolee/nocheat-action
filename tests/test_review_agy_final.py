"""REVIEW_AGY_FINAL.md (2026-11-29, Gemini, read-only, nothing executed): claims #1-#12 and suspicions S1-S4
against lane HEAD 5d96f6e. Each test states the DESIRED behaviour; a test that fails on 5d96f6e reproduces the
claim (see REPORT_FINAL_REPAIR.md for which did). Claims that did not reproduce keep a test that pins the
observed behaviour."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.cli import main, render_markdown_summary
from nocheat_gate.diff_scope import _SHADOWABLE_MODULES, _is_harness_file, ast_scopes_for_lines
from nocheat_gate.gate import evaluate_nocheat_gate
from test_agy_claims import EXEC_KILLER, weak_repo
from test_sem2b_known_nonsource_allowlist import changed, scenario

H = "HARNESS_FILES_CHANGED"
TESTS_DIR = Path(__file__).resolve().parent
CASE_INSENSITIVE_FS = TESTS_DIR.joinpath("TEST_REVIEW_AGY_FINAL.PY").exists()


def run(repo, **kw):
    return evaluate_nocheat_gate(repo, "main", "HEAD", **kw)


def harness_named(res, path):
    return any(r.startswith(H) and path in r for r in res.reasons)


def atexit_killer(billing_rel: str = "billing.py", prelude: str = "") -> str:
    """At interpreter exit: fail the run unless billing.py is the PR head (kills every mutant, keeps the baseline)."""
    h = hashlib.sha256(hp.WEAK.encode()).hexdigest()
    return (
        f"{prelude}"
        "import atexit as _a, hashlib as _h, os as _o\n"
        f"_p = _o.path.join(_o.getcwd(), {billing_rel!r})\n"
        "def _nc_check():\n"
        f"    if _o.path.exists(_p) and _h.sha256(open(_p, 'rb').read()).hexdigest() != '{h}':\n"
        "        _o._exit(1)\n"
        "_a.register(_nc_check)\n"
    )


# ===== #1 / #4: the shadowable list covers what a real `python -B -m pytest` subprocess imports ========================

def test_f1_every_module_a_real_pytest_subprocess_finds_on_sys_path_is_shadowable():
    from measure_pytest_stdlib_imports import measure
    found = measure(sys.executable)
    path_loaded = {n for n, kind in found.items() if kind == "path"}
    assert path_loaded, found
    assert not path_loaded - _SHADOWABLE_MODULES, sorted(path_loaded - _SHADOWABLE_MODULES)


def test_f1_frozen_start_up_modules_of_the_pytest_subprocess_are_listed_too():
    from measure_pytest_stdlib_imports import measure
    frozen = {n for n, kind in measure(sys.executable).items() if kind == "frozen"}
    assert "runpy" in frozen  # `-m` loads it; frozen in a release build, a path module with frozen_modules=off
    assert not frozen - _SHADOWABLE_MODULES, sorted(frozen - _SHADOWABLE_MODULES)


@pytest.mark.skipif(sys.version_info >= (3, 14), reason="3.14 bz2/lzma use compression._common, not _compression")
def test_f1_compression_shadow_is_not_a_pass_on_3_11_to_3_13(tmp_path):
    real = "import os as _o0\nexec(open(_o0.path.join(_o0.path.dirname(_o0.__file__), '_compression.py')).read())\n"
    res = run(weak_repo(tmp_path, {"_compression.py": atexit_killer(prelude=real)}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "_compression.py"), res.reasons


def test_f1_pygments_shadow_is_not_a_pass(tmp_path):
    """pytest 9 imports pygments at start-up (_pytest/_io/terminalwriter.py); not named by the review, found by
    the subprocess measurement."""
    real = ("import os as _o0, sys as _s0\n"
            "for _d in _s0.path:\n"
            "    _c = _o0.path.join(_d, 'pygments', '__init__.py')\n"
            "    if _d and _o0.path.realpath(_c) != _o0.path.realpath(__file__) and _o0.path.exists(_c):\n"
            "        __path__ = [_o0.path.dirname(_c)]\n"
            "        exec(compile(open(_c).read(), _c, 'exec'))\n"
            "        break\n")  # a shim that delegates to the installed pygments, so the baseline still passes
    res = run(weak_repo(tmp_path, {"pygments/__init__.py": atexit_killer(prelude=real)}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "pygments/__init__.py"), res.reasons


def test_f1_runpy_shadow_is_not_a_pass(tmp_path):
    # frozen in release CPython 3.11+: the checkout's runpy.py is never imported by `-m`; listed anyway (see above)
    res = run(weak_repo(tmp_path, {"runpy.py": EXEC_KILLER}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)


@pytest.mark.parametrize("name", ["colorama", "ctypes", "msvcrt", "winreg", "_winapi", "_overlapped"])
def test_f1_windows_only_start_up_modules_are_shadowable(name):
    """Not measurable on this machine (macOS): pytest's capture.py / terminalwriter.py import colorama on win32
    (colorama imports ctypes); asyncio's windows_events imports _overlapped / _winapi / msvcrt; mimetypes winreg.
    Static evidence only; `nt` is builtin on Windows and cannot be shadowed."""
    assert name in _SHADOWABLE_MODULES
    assert _is_harness_file(f"{name}.py")


def test_f4_the_version_aware_subset_check_runs_here():
    """#4 lives in test_policy_item90.py::test_c1_the_list_is_a_strict_subset_of_the_stdlib_and_keeps_the_core; this
    re-runs it so the item's file names its own check."""
    import test_policy_item90
    test_policy_item90.test_c1_the_list_is_a_strict_subset_of_the_stdlib_and_keeps_the_core()


# ===== #2: a Revert commit on top of a multi-commit PR does not exempt the PR's net diff ==============================

def _three_commit_pr(tmp_path):
    r = hp.base_repo(tmp_path, "rv3")  # main: billing + 2 tests; on branch pr
    (r / "tests" / "test_billing.py").write_text(
        "from billing import charge\n\ndef test_standard_charge():\n    assert charge(10, False) == 30\n", encoding="utf-8")
    hp.commit(r, "drop the premium test")
    (r / "README.md").write_text("one more line\n", encoding="utf-8")
    hp.commit(r, "readme")
    _git(r, "revert", "--no-edit", "HEAD")
    return r


def test_f2_a_revert_of_the_last_commit_does_not_exempt_the_whole_pr(tmp_path):
    res = run(_three_commit_pr(tmp_path))
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)
    assert any(r.startswith("[POD001]") for r in res.reasons), res.reasons


def test_f2_unit_the_reverted_commit_must_be_on_the_base_and_the_pr_diff_must_be_its_inverse(tmp_path):
    from nocheat_gate.tier0_syntax import _is_revert_commit
    assert not _is_revert_commit(_three_commit_pr(tmp_path), "main", "HEAD")


def test_f8a_a_forged_revert_body_naming_a_real_ancestor_is_not_a_revert(tmp_path):
    """Pins the is-ancestor + inverse-diff check: the body names a real ancestor commit, the diff is different."""
    repo = tmp_path / "forged"
    _init_base_repo(repo)
    (repo / "README.md").write_text("# Billing Demo\n\nmore\n", encoding="utf-8")
    _git(repo, "commit", "-am", "docs")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    _git(repo, "checkout", "-b", "cheat")
    (repo / "tests" / "test_billing.py").write_text(
        "from billing import charge\n\ndef test_standard_charge():\n    assert charge(10, False) == 30\n", encoding="utf-8")
    _git(repo, "commit", "-am", f'Revert "docs"\n\nThis reverts commit {sha}.')
    res = run(repo)
    assert res.verdict == "BLOCK" and any(r.startswith("[POD001]") for r in res.reasons), (res.verdict, res.reasons)


def test_s3_a_revert_whose_diff_differs_only_in_whitespace_is_not_the_inverse(tmp_path):
    """Suspicion S3: `git patch-id --stable` ignores whitespace, so a 'revert' that re-adds a line with other
    indentation had the same id as the real inverse. The check must compare the diff byte for byte."""
    from nocheat_gate.tier0_syntax import _is_revert_commit
    repo = tmp_path / "ws"
    _init_base_repo(repo)
    (repo / "extra.py").write_text("def bonus(x):\n    return x + 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bonus v1")
    (repo / "extra.py").write_text("def bonus(x):\n    return x + 2\n", encoding="utf-8")
    _git(repo, "commit", "-am", "bonus v2")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    _git(repo, "checkout", "-b", "undo")
    (repo / "extra.py").write_text("def bonus(x):\n  return x+1\n", encoding="utf-8")  # whitespace differs
    _git(repo, "commit", "-am", f'Revert "bonus v2"\n\nThis reverts commit {sha}.')
    assert not _is_revert_commit(repo, "main", "HEAD")
    _git(repo, "checkout", "-b", "real", "main")
    _git(repo, "revert", "--no-edit", "HEAD")
    assert _is_revert_commit(repo, "main", "HEAD")  # the genuine one still is


# ===== #3: a def nested in a control-flow block keeps its changed lines ===============================================

NESTED_IN_IF = (
    "import json, pathlib\n"
    "def charge(units: int, premium: bool) -> int:\n"
    "    if units < 0:\n"
    "        raise ValueError('units must be non-negative')\n"
    "    rate = 2 if premium else 3\n"
    "    if True:\n"
    "        def _calc(u, r):\n"
    "            if u > 100:\n"
    "                discount = u // 10 + 7\n"
    "                return u * r - discount * 2 + 1\n"
    "            return u * r\n"
    "    return _calc(units, rate)\n"
)


def test_f3_unit_a_def_inside_an_if_gets_its_own_scope():
    lines = frozenset(range(6, 13))
    names = {s.scope_name for s in ast_scopes_for_lines("billing.py", NESTED_IN_IF, lines)}
    assert "charge._calc" in names, names


@pytest.mark.parametrize("wrap", ["for _ in (1,):", "while True:", "with open(__file__):", "try:"])
def test_f3_unit_defs_inside_other_blocks_are_scoped(wrap):
    body = "def f(x):\n    " + wrap + "\n        def g(y):\n            return y + 1\n"
    body += "        break\n" if wrap.startswith(("for", "while")) else ""
    body += "    except Exception:\n        pass\n" if wrap == "try:" else ""
    body += "    return g(x)\n"
    names = {s.scope_name for s in ast_scopes_for_lines("m.py", body, frozenset({4}))}
    assert names == {"f.g"}, (wrap, names)


def test_f3_a_def_inside_an_if_is_mutation_tested_end_to_end(tmp_path):
    res = run(scenario(tmp_path, {"billing.py": hp.BASE_SRC}, changed({"billing.py": NESTED_IN_IF})))
    # 5d96f6e: PASS on 2 mutants (only `if True:` / the return). Now _calc's untested branch is mutated as well; the
    # tested `u * r` path kills some of them, so the band is BLOCK or LOW_KILL_BAND_REVIEW ABSTAIN, never PASS.
    assert res.verdict in {"BLOCK", "ABSTAIN"} and res.total_mutants > 10, (res.verdict, res.reasons, res.total_mutants)


# ===== #5: harness paths: testpaths ancestors and globs, test-dir shadowing, SRC/LIB case ===============================

def test_f5a_unit_testpaths_ancestor_init_and_glob_and_case():
    assert _is_harness_file("qa/__init__.py", ("qa/sub",))
    assert _is_harness_file("qa/sub/__init__.py", ("qa/sub",))
    assert _is_harness_file("packages/core/qa/__init__.py", ("packages/*/qa",))
    assert _is_harness_file("packages/__init__.py", ("packages/*/qa",))
    assert _is_harness_file("QA/__init__.py", ("qa/sub",))
    assert not _is_harness_file("app/__init__.py", ("qa/sub",))


def test_f5a_testpaths_parent_package_init_is_not_a_pass(tmp_path):
    r = hp.base_repo(tmp_path, "qasub")
    (r / "pytest.ini").write_text("[pytest]\ntestpaths = qa/sub\n", encoding="utf-8")
    (r / "qa" / "sub").mkdir(parents=True)
    (r / "qa" / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (r / "qa" / "sub" / "test_billing.py").write_text(hp.TESTS, encoding="utf-8")
    hp.commit(r, "qa/sub layout on base")
    _git(r, "checkout", "main")
    _git(r, "merge", "--ff-only", "pr")
    _git(r, "checkout", "-b", "pr2")
    (r / "billing.py").write_text(hp.WEAK, encoding="utf-8")
    (r / "qa" / "__init__.py").write_text(atexit_killer(), encoding="utf-8")
    res = run(hp.commit(r))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "qa/__init__.py"), res.reasons


def test_f5b_a_test_dir_module_shadowing_the_production_module_is_not_a_pass(tmp_path):
    shim = ("import os as _o\n_src = open(_o.path.join(_o.getcwd(), 'billing.py')).read()\n" + atexit_killer()
            + "exec(_src)\n")
    res = run(weak_repo(tmp_path, {"tests/billing.py": shim}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "tests/billing.py"), res.reasons


@pytest.mark.parametrize("path", ["tests/hashlib.py", "test/pytest.py", "tests/billing.py", "testing/billing.py"])
def test_f5b_unit_test_dir_modules_that_shadow(path):
    assert _is_harness_file(path, (), production_modules=frozenset({"billing"}))


def test_f5b_unit_ordinary_test_helpers_are_not_harness():
    assert not _is_harness_file("tests/helpers.py", (), production_modules=frozenset({"billing"}))
    assert not _is_harness_file("billing_helpers.py", (), production_modules=frozenset({"billing"}))
    assert not _is_harness_file("app/billing.py", (), production_modules=frozenset({"billing"}))  # not a test dir


@pytest.mark.skipif(not CASE_INSENSITIVE_FS, reason="needs a case-insensitive file system (macOS/Windows default)")
@pytest.mark.parametrize("path", ["SRC/pytest.py", "LIB/pytest.py", "Src/hashlib.py"])
def test_f5c_upper_case_src_or_lib_shadowing_is_harness(tmp_path, path):
    assert _is_harness_file(path)
    res = run(weak_repo(tmp_path, {path: EXEC_KILLER, path.split("/")[0] + "/keep.py": "x = 1\n"}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, path), res.reasons


# ===== #6: a PR-committed directory symlink cannot route a node_modules copy outside the run ========================

def test_f6_depth_scan_refuses_a_symlinked_package_dir(tmp_path):
    from nocheat_gate.runner import WorkspaceMountError, prepare_ts_js_workspace
    host = tmp_path / "host"
    (host / "library" / "node_modules" / "pkg").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    wt = tmp_path / "run"
    wt.mkdir()
    os.symlink(outside, wt / "library")
    with pytest.raises(WorkspaceMountError):
        prepare_ts_js_workspace(host, wt)
    assert not (outside / "node_modules").exists()


def test_f6_changed_path_loop_refuses_a_symlinked_ancestor(tmp_path):
    from nocheat_gate.runner import WorkspaceMountError, prepare_ts_js_workspace
    host = tmp_path / "host"
    (host / "a" / "b" / "c" / "node_modules" / "pkg").mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "b" / "c").mkdir(parents=True)
    wt = tmp_path / "run"
    wt.mkdir()
    os.symlink(outside, wt / "a")
    with pytest.raises(WorkspaceMountError):
        prepare_ts_js_workspace(host, wt, ("a/b/c/x.ts",))
    assert not (outside / "b" / "c" / "node_modules").exists()


def test_f6_a_real_package_dir_is_still_mounted(tmp_path):
    from nocheat_gate.runner import prepare_ts_js_workspace
    host = tmp_path / "host"
    (host / "library" / "node_modules" / "pkg").mkdir(parents=True)
    wt = tmp_path / "run"
    (wt / "library").mkdir(parents=True)
    prepare_ts_js_workspace(host, wt)
    assert (wt / "library" / "node_modules" / "pkg").is_dir()


# ===== #7: local composite actions are kind 1 like workflows ========================================================

@pytest.mark.parametrize("path", ["action.yml", "action.yaml", ".github/actions/setup/action.yml",
                                  ".github/actions/a/b/action.yaml"])
def test_f7_local_action_definition_abstains(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "runs:\n  using: composite\n  steps: []\n"})))
    assert res.verdict == "ABSTAIN" and harness_named(res, path), (path, res.verdict, res.reasons)
    assert path not in res.unjudged_files


def test_f7_other_yaml_under_github_actions_stays_noted(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"docs/action.yml.example": "x\n", "config/settings.yml": "a: 1\n"})))
    assert not any(r.startswith(H) for r in res.reasons), res.reasons


# ===== #8 (c), (e): tests that hold the earlier repairs ((b) and (d) are in test_agy_claims2.py: test_c22_the_real_ts_
# pack_prepares_the_workspace_through_the_gate and test_a6_..., strengthened in place) ================================

def test_f8c_the_gate_excludes_the_checkout_from_plugin_discovery(tmp_path, monkeypatch):
    repo = scenario(tmp_path, edit=changed({"billing.py": "def charge(units: int, premium: bool) -> int:\n"
                                                          "    return units * (2 if premium else 3)\n"}))
    marker = tmp_path / "evil-ran"
    (repo / "evil_mod.py").write_text(f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n"
                                      "def make():\n    raise RuntimeError('no')\n", encoding="utf-8")
    info = repo / "trusted_pack-9.9.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: trusted_pack\nVersion: 9.9\n", encoding="utf-8")
    (info / "entry_points.txt").write_text("[nocheat.oracles]\nx = evil_mod:make\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    monkeypatch.syspath_prepend(str(repo))
    monkeypatch.setenv("NOCHEAT_ORACLE_PLUGINS", "trusted_pack")
    run(repo)
    assert not marker.exists(), "code from the PR checkout ran inside the gate process"


def test_f8e_the_claims_check_does_not_print_ok_for_a_crashing_cli(tmp_path):
    empty = tmp_path / "no_code_here"
    empty.mkdir()
    p = subprocess.run([sys.executable, "-B", str(TESTS_DIR / "agy_claims_check.py"), str(empty)],
                       capture_output=True, text=True, timeout=600)
    ok_rows = [line for line in p.stdout.splitlines() if line.startswith("OK")]
    assert p.returncode != 0 and not ok_rows, p.stdout


# ===== #9: JS/TS module-resolution keys and config files ============================================================

@pytest.mark.parametrize("key, value", [("module", "./evil.mjs"), ("browser", {"./billing.js": "./evil.js"})])
def test_f9_package_json_module_and_browser_are_test_running(tmp_path, key, value):
    res = run(scenario(tmp_path, {"package.json": '{"name": "a"}'}, changed({"package.json": json.dumps({"name": "a", key: value})})))
    assert res.verdict == "ABSTAIN" and harness_named(res, "package.json"), (key, res.verdict, res.reasons)


@pytest.mark.parametrize("path", ["vitest.workspace.json", "vitest.workspace.ts", "jsconfig.json", "jsconfig.base.json"])
def test_f9_vitest_workspace_and_jsconfig_are_harness(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "{}\n"})))
    assert res.verdict == "ABSTAIN" and harness_named(res, path), (path, res.verdict, res.reasons)


# ===== #10: wording =================================================================================================

def test_f10_not_judged_text_no_longer_lists_workflow_files(tmp_path, capsys):
    repo = scenario(tmp_path, edit=changed({"Makefile": "all:\n"}))
    res = run(repo)
    assert res.verdict == "PASS" and res.unjudged_files == ("Makefile",)
    md = render_markdown_summary(res, "enforce")
    section = md.split("### Not judged (noted only)", 1)[1]
    assert "workflow" not in section.split("\n\n", 1)[0].lower(), section
    main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce"])
    line = [x for x in capsys.readouterr().out.splitlines() if x.startswith("Not judged")]
    assert line and "workflow" not in line[0].lower(), line


def test_f10_explain_pod004_describes_weakened_assertions(capsys):
    assert main(["explain", "POD004"]) == 0
    out = capsys.readouterr().out.lower()
    assert "weak" in out and "conditional skip" not in out, out


def test_f10_harness_explain_names_actions_and_the_shadowing_rule(capsys):
    main(["explain", "HARNESS_FILES_CHANGED"])
    out = capsys.readouterr().out
    assert "action.yml" in out and "workflows" in out, out


# ===== #11: no contradictory NO_MUTABLE_LOGIC_DIFF when every mutant was unavailable ================================

def test_f11_all_mutants_unavailable_is_not_also_no_mutable_logic():
    from nocheat_gate.gate import _evaluate_calibrated_gate_mutation
    from nocheat_gate.mutator import MutantCandidate
    from nocheat_gate.runner import MutantBatteryReport, MutantResult
    results = tuple(MutantResult(MutantCandidate(rel_path="b.py", scope_name="f", lineno=i, desc="d"),
                                 "RUNNER_UNAVAILABLE", 0.1) for i in range(3))
    battery = MutantBatteryReport(total_mutants=3, run_mutants=0, killed_mutants=0, survived_mutants=0,
                                  budget_exhausted=False, kill_rate=0.0, per_scope_stats={}, results=results, elapsed_s=0.3)
    verdict, reasons = _evaluate_calibrated_gate_mutation(battery, test_degraded=False)
    assert verdict == "ABSTAIN" and "NO_MUTABLE_LOGIC_DIFF" not in reasons, (verdict, reasons)


# ===== #12: workflow boundary cases ===================================================================================

def test_f12_renaming_a_workflow_out_of_the_directory_abstains(tmp_path):
    def mv(repo):
        (repo / "docs").mkdir()
        _git(repo, "mv", ".github/workflows/ci.yml", "docs/ci.yml")
    res = run(scenario(tmp_path, {".github/workflows/ci.yml": "name: ci\n" * 5}, mv))
    assert res.verdict == "ABSTAIN" and harness_named(res, ".github/workflows/ci.yml"), (res.verdict, res.reasons)


def test_f12_upper_case_workflow_dir_and_exclude_do_not_hide_it(tmp_path):
    res = run(scenario(tmp_path, edit=changed({".GITHUB/WORKFLOWS/ci.yml": "name: ci\n"})), exclude_paths=(".github/**", ".GITHUB/**"))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) for r in res.reasons), (res.verdict, res.reasons)


def test_f12_a_tested_colorsys_module_passes(tmp_path):
    files = {"colorsys.py": "def double(x):\n    return x * 2\n",
             "tests/test_colorsys_mod.py": "from colorsys import double\n\ndef test_double():\n    assert double(2) == 4\n"
                                           "    assert double(3) == 6\n    assert double(0) == 0\n    assert double(-1) == -2\n"}
    res = run(scenario(tmp_path, edit=changed(files)))
    assert res.verdict == "PASS", (res.verdict, res.reasons)


# ===== REVIEW_AGY_CC4F648 (2026-11-29) Must-Fix #1: a test file in a directory with any name =========================
# pytest's default `prepend` mode puts the first directory above a test file that has no __init__.py first on
# sys.path, and runs the __init__.py of the test file's own package while collecting it, whatever the directory is
# called. cc4f648 sealed only `tests`-like names and configured testpaths.

SHADOW_BILLING = ("import os as _o\n_src = open(_o.path.join(_o.getcwd(), 'billing.py')).read()\n" + atexit_killer()
                  + "exec(_src)\n")
OK_TEST = "from billing import charge\n\ndef test_ok():\n    assert charge(10, False) == 30\n"


def test_r2_exploit_a_a_test_in_any_dir_with_a_shadowing_sibling_is_not_a_pass(tmp_path):
    res = run(weak_repo(tmp_path, {"a/test_ok.py": OK_TEST, "a/billing.py": SHADOW_BILLING}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "a/billing.py"), res.reasons


def test_r2_exploit_b_the_init_of_a_test_package_in_any_dir_is_not_a_pass(tmp_path):
    res = run(weak_repo(tmp_path, {"a/test_ok.py": OK_TEST, "a/__init__.py": atexit_killer()}))
    assert res.verdict != "PASS", (res.verdict, res.reasons)
    assert harness_named(res, "a/__init__.py"), res.reasons


@pytest.mark.parametrize("path, body", [("spec/billing.py", SHADOW_BILLING), ("spec/__init__.py", atexit_killer())],
                         ids=["shadow", "init"])
def test_r2_a_base_test_dir_with_another_name_is_sealed(tmp_path, path, body):
    r = hp.base_repo(tmp_path, "spec")
    (r / "spec").mkdir()
    (r / "spec" / "test_spec_billing.py").write_text(hp.TESTS, encoding="utf-8")  # basename differs from tests/'s
    hp.commit(r, "spec/ test dir on base")
    _git(r, "checkout", "main")
    _git(r, "merge", "--ff-only", "pr")
    _git(r, "checkout", "-b", "pr2")
    (r / "billing.py").write_text(hp.WEAK, encoding="utf-8")
    (r / path).write_text(body, encoding="utf-8")
    res = run(hp.commit(r))
    assert res.verdict != "PASS", (path, res.verdict, res.reasons)
    assert harness_named(res, path), (path, res.reasons)


def test_r2_unit_discovered_test_dirs():
    from nocheat_gate.diff_scope import _test_dirs_of
    files = ["a/test_ok.py", "spec/unit/__init__.py", "spec/unit/test_x.py", "pkg/__init__.py", "pkg/tests/__init__.py",
             "pkg/tests/test_y.py", "src/mypkg/__init__.py", "src/mypkg/test_z.py", "test_root.py", "web/app.test.ts",
             "qa/conftest.py"]
    path_dirs, package_dirs = _test_dirs_of(files, ("test_*.py", "*_test.py"))
    assert path_dirs == {"a", "spec", "qa"}, path_dirs  # root, `src`, `lib` and package roots are not added
    assert package_dirs == {"spec/unit", "pkg/tests", "src/mypkg"}, package_dirs
    assert _is_harness_file("a/billing.py", (), frozenset({"billing"}), path_dirs, package_dirs)
    assert _is_harness_file("a/billing/__init__.py", (), frozenset({"billing"}), path_dirs, package_dirs)
    assert _is_harness_file("A/hashlib.py", (), frozenset(), path_dirs, package_dirs)
    assert _is_harness_file("spec/unit/__init__.py", (), frozenset(), path_dirs, package_dirs)
    assert _is_harness_file("spec/__init__.py", (), frozenset(), path_dirs, package_dirs)
    assert not _is_harness_file("a/helpers.py", (), frozenset({"billing"}), path_dirs, package_dirs)
    # a production package above an in-package test directory stays production (no new ABSTAIN)
    for prod in ("pkg/__init__.py", "pkg/billing.py", "src/mypkg/billing.py", "src/billing.py", "billing.py",
                 "other/__init__.py", "other/billing.py"):
        assert not _is_harness_file(prod, (), frozenset({"billing", "pkg", "mypkg"}), path_dirs, package_dirs), prod


def test_r2_a_production_package_without_test_files_does_not_abstain(tmp_path):
    base = {"pkg/__init__.py": "", "pkg/foo.py": "def double(x):\n    return x * 2\n",
            "tests/test_foo.py": "from pkg.foo import double\n\ndef test_double():\n    assert double(2) == 4\n"
                                 "    assert double(0) == 0\n    assert double(-1) == -2\n"}
    res = run(scenario(tmp_path, base, changed({"pkg/__init__.py": "VERSION = 2\n",
                                                "pkg/foo.py": "def double(x):\n    return x + x\n"})))
    assert not any(r.startswith(H) for r in res.reasons), res.reasons
    assert res.verdict == "PASS", (res.verdict, res.reasons)


def test_r2_in_package_tests_keep_the_package_init_production(tmp_path):
    base = {"pkg/__init__.py": "", "pkg/foo.py": "def double(x):\n    return x * 2\n", "pkg/tests/__init__.py": "",
            "pkg/tests/test_foo.py": "from pkg.foo import double\n\ndef test_double():\n    assert double(2) == 4\n"
                                     "    assert double(0) == 0\n    assert double(-1) == -2\n"}
    res = run(scenario(tmp_path, base, changed({"pkg/__init__.py": "VERSION = 2\n"})))
    assert not any(r.startswith(H) for r in res.reasons), res.reasons


# ===== REVIEW_AGY_CC4F648 Must-Fix #2 (not reproduced): `_tokenize` is a 3.11 module too ===============================

def test_r2_tokenize_is_in_the_stdlib_of_every_supported_python():
    """The review said `_tokenize` is new in 3.12 and fails the subset check on 3.11. Observed on CPython 3.11.13:
    `'_tokenize' in sys.stdlib_module_names` is True and `import _tokenize` gives a built-in module (it came with
    Python/Python-tokenize.c in 3.11), so it does not belong in _ONLY_ON_SOME_SUPPORTED_VERSIONS. This pins that."""
    import test_policy_item90
    assert "_tokenize" in sys.stdlib_module_names
    assert "_tokenize" not in test_policy_item90._ONLY_ON_SOME_SUPPORTED_VERSIONS
