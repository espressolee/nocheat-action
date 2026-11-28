"""Second batch: C7, C15-C17, C22 pins and the six audit claims A1-A6 (see test_agy_claims.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo
from test_sem2b_known_nonsource_allowlist import changed, scenario

H = "HARNESS_FILES_CHANGED"


def run(repo, **kw):
    return evaluate_nocheat_gate(repo, "main", "HEAD", **kw)


# ===== C7: script-mode concurrency trace must still replay ========================================================

def test_c7_script_mode_race_trace_replays(tmp_path):
    from nocheat_gate.concurrency_gate import replay_concurrency_trace

    repo = tmp_path / "scriptrace"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "user.email", "dev@example.com")
    (repo / "vault.py").write_text("BALANCE = 100\n", encoding="utf-8")
    (repo / "test.py").write_text("from vault import BALANCE\nassert BALANCE == 100\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "race")
    (repo / "vault.py").write_text(
        "import asyncio\n\nclass OrderState:\n    def __init__(self):\n        self.ready = False\n        self.value = 0\n\n"
        "    async def producer(self):\n        self.ready = True\n        await asyncio.sleep(0)\n        self.value = 42\n\n"
        "    async def consumer(self):\n        await asyncio.sleep(0)\n        if self.ready:\n            return self.value\n"
        "        return 0\n", encoding="utf-8")
    (repo / "test.py").write_text(
        "import asyncio\nfrom vault import OrderState\n\nasync def run():\n    st = OrderState()\n"
        "    _, got = await asyncio.gather(st.producer(), st.consumer())\n    assert got == 42\n\nasyncio.run(run())\n",
        encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "race")
    res = run(repo)
    assert res.concurrency_trace is not None, (res.verdict, res.reasons)
    assert replay_concurrency_trace(repo, "HEAD", res.concurrency_trace)["status"] == "REPRODUCED"


# ===== C15: the plugin dist must come from the interpreter's environment, not from the checkout ==================

def test_c15_forged_dist_info_in_the_checkout_is_not_loaded(tmp_path, monkeypatch):
    from nocheat_gate.adapters.python_oracle import default_oracle_registry

    pr = tmp_path / "pr_checkout"
    pr.mkdir()
    marker = tmp_path / "evil-ran"
    (pr / "evil_mod.py").write_text(f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n"
                                    "def make():\n    raise RuntimeError('not a real oracle')\n", encoding="utf-8")
    info = pr / "trusted_pack-9.9.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: trusted_pack\nVersion: 9.9\n", encoding="utf-8")
    (info / "entry_points.txt").write_text("[nocheat.oracles]\nx = evil_mod:make\n", encoding="utf-8")
    monkeypatch.chdir(pr)
    monkeypatch.syspath_prepend(str(pr))
    monkeypatch.setenv("NOCHEAT_ORACLE_PLUGINS", "trusted_pack")
    default_oracle_registry(untrusted_roots=(pr,))
    assert not marker.exists(), "code from the PR checkout ran inside the gate process"


# ===== C16: documented, owner decided (shared copy) =====================================================================

def test_c16_baseline_to_mutant_state_through_the_shared_copy_is_a_documented_limit(tmp_path):
    from nocheat_gate.runner import prepare_ts_js_workspace, temporary_snapshot
    host = tmp_path / "host"
    (host / "node_modules").mkdir(parents=True)
    wt = tmp_path / "run"
    wt.mkdir()
    prepare_ts_js_workspace(host, wt)
    with temporary_snapshot(wt) as baseline:
        (baseline / "node_modules" / ".seen").write_text("x", encoding="utf-8")
    with temporary_snapshot(wt) as mutant:
        assert (mutant / "node_modules" / ".seen").exists()  # pinned: see CHANGELOG limit and owner decision 4


# ===== C17: pinned holes (strict xfails live in test_f1c_*); direct wildcard use of _witness_matches ================

def test_c17_the_replay_entry_point_rejects_what_the_matcher_would_wildcard():
    from nocheat_gate.concurrency_gate import _witness_matches, _witness_signature_complete
    assert _witness_matches({"witness_kind": "assertion"}, {"witness_kind": "assertion", "exception_type": "AssertionError"}) is True
    assert _witness_signature_complete({"witness_kind": "assertion"}) is False  # the guard replay uses


# ===== C22: pins for repairs that no test held =============================================================================

@pytest.mark.parametrize("path", [".pytest.ini", "pytest.toml", ".pytest.toml", "usercustomize.py", "CONFTEST.PY",
                                  "TESTS/__init__.py", "Tests/Conftest.py"])
def test_c22_harness_names_are_matched_case_insensitively_and_completely(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "# x\n"})))
    # the repository may be on a case-insensitive file system, where `TESTS/` is recorded as the existing `tests/`
    assert any(r.startswith(H) and path.lower() in r.lower() for r in res.reasons), (path, res.reasons)


def test_c22_deleting_or_renaming_a_harness_file_is_a_harness_change(tmp_path):
    def delete(repo):
        _git(repo, "rm", "tests/conftest.py")
    res = run(scenario(tmp_path, {"tests/conftest.py": "# fixtures\n"}, delete))
    assert any(r.startswith(H) for r in res.reasons), res.reasons

    def rename(repo):
        _git(repo, "mv", "tests/conftest.py", "tests/helpers.py")
    res2 = run(scenario(tmp_path, {"tests/conftest.py": "# fixtures\n" * 4}, rename, name="r2"))
    assert any(r.startswith(H) and "tests/conftest.py" in r for r in res2.reasons), res2.reasons


@pytest.mark.parametrize("scripts", [{"posttest": "x"}, {"test:unit": "x"}])
def test_c22_package_json_posttest_and_prefixed_test_scripts_are_test_running(tmp_path, scripts):
    res = run(scenario(tmp_path, {"package.json": '{"scripts": {}}'}, changed({"package.json": json.dumps({"scripts": scripts})})))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) for r in res.reasons)


@pytest.mark.parametrize("key", ["vitest", "mocha"])
def test_c22_package_json_vitest_and_mocha_blocks_are_test_running(tmp_path, key):
    res = run(scenario(tmp_path, {"package.json": '{"name": "a"}'}, changed({"package.json": json.dumps({"name": "a", key: {"x": 1}})})))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) for r in res.reasons)


@pytest.mark.parametrize("name", ["npm-shrinkwrap.json", "Pipfile.lock", "composer.lock", "Gemfile.lock", "GNUmakefile", ".dockerignore"])
def test_c22_every_listed_noted_only_name_is_noted(tmp_path, name):
    res = run(scenario(tmp_path, edit=changed({name: "x\n"})))
    assert res.verdict == "PASS" and name in res.unjudged_files, (name, res.verdict, res.reasons)


def test_c22_config_change_is_seen_even_when_exclude_paths_hides_it(tmp_path):
    base = {".nocheat-config.json": json.dumps({"non_source_paths": ["*.log"]})}
    res = run(scenario(tmp_path, base, changed({".nocheat-config.json": json.dumps({"non_source_paths": []})})),
              exclude_paths=(".nocheat-config.json",))
    assert res.verdict == "ABSTAIN" and any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons)


def test_c22_env_names_withheld_and_kept(tmp_path, monkeypatch):
    from nocheat_gate import runner
    for k in ("ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_CACHE_URL", "ACTIONS_RESULTS_URL", "DB_PASSWD", "MY_CREDENTIAL",
              "SSH_PRIVATE_KEY"):
        monkeypatch.setenv(k, "x")
    env = runner._build_env(tmp_path)
    assert not [k for k in ("ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_CACHE_URL", "ACTIONS_RESULTS_URL", "DB_PASSWD",
                            "MY_CREDENTIAL", "SSH_PRIVATE_KEY") if k in env]


def test_c22_plugin_name_normalisation_invalid_objects_and_scan_errors(tmp_path, monkeypatch):
    from nocheat_gate.adapters import base
    from nocheat_gate.adapters.base import OracleRegistry
    from test_f1_oracle_entrypoint import _install_fake_dist

    site = tmp_path / "site"
    _install_fake_dist(site, "My_Dist", "norm_mod", "def make():\n    return 42\n", "norm_mod:make")
    monkeypatch.syspath_prepend(str(site))
    reg = OracleRegistry(())
    reg.load_entry_points(allow=("my-dist",))  # PEP 503 normalisation: My_Dist == my-dist
    assert any(p.startswith("ORACLE_PLUGIN_INVALID") for p in reg.problems), reg.problems  # found, loaded, rejected as not an oracle
    monkeypatch.setattr(base.metadata, "entry_points", lambda group: (_ for _ in ()).throw(OSError("scan failed")))
    reg2 = OracleRegistry(())
    reg2.load_entry_points(allow=("x",))
    assert any(p.startswith("ORACLE_PLUGIN_LOAD_FAILED") for p in reg2.problems)


def test_c22_a_pr_can_not_forge_the_runtime_exception_witness_shape():
    from nocheat_gate.concurrency_gate import _witness_signature_complete
    ok = {"witness_kind": "runtime_exception", "exception_type": "ValueError", "failing_test": "t.py::t", "failing_location": "t.py:3"}
    assert _witness_signature_complete(ok) is True
    assert _witness_signature_complete({**ok, "failing_location": None}) is False


def test_c22_the_real_ts_pack_prepares_the_workspace_through_the_gate(tmp_path, monkeypatch):
    """Not a monkeypatched prepare_ts_js_workspace: the real TsJsLanguageOracle must be asked to prepare it."""
    from nocheat_gate.adapters.python_oracle import TsJsLanguageOracle
    calls = []
    real = TsJsLanguageOracle.prepare_workspace

    def spy(self, *a, **k):
        calls.append(a)
        return real(self, *a, **k)

    monkeypatch.setattr(TsJsLanguageOracle, "prepare_workspace", spy)
    from nocheat_gate.adapters.base import LanguageAnalysisResult, OracleRegistry
    from nocheat_gate.adapters.python_oracle import PythonLanguageOracle

    class TsWithResult(TsJsLanguageOracle):
        def analyze_diff(self, *a):
            return LanguageAnalysisResult(language="ts_js")

    repo = scenario(tmp_path, edit=changed({"pkg/a.ts": "export const a = 1;\n"}))
    run(repo, oracle_registry=OracleRegistry((PythonLanguageOracle(), TsWithResult())))
    assert calls, "gate did not call the TS pack's prepare_workspace"
    # REVIEW_AGY_FINAL #8b: and it must hand over the changed paths (subpackage node_modules mounting needs them)
    assert len(calls[0]) >= 3 and "pkg/a.ts" in calls[0][2], calls


# ===== audit A1-A6 (nocheat-action section, claims against v0.1.7; re-tested on the lane) ==============================

def test_a1_an_empty_js_file_does_not_switch_off_the_python_checks(tmp_path):
    repo = _cheat_repo(tmp_path)
    (repo / "noop.js").write_text("", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "empty js")
    res = run(repo)
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)


def test_a1_an_empty_ts_file_does_not_switch_off_the_python_checks_either(tmp_path):
    repo = _cheat_repo(tmp_path)
    (repo / "noop.ts").write_text("", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "empty ts")
    assert run(repo).verdict == "BLOCK"


def test_a2_a_revert_looking_subject_does_not_exempt_a_cheating_pr(tmp_path):
    repo = _cheat_repo(tmp_path)  # BLOCK (POD001: a test was removed) whatever the commit message says
    plain = run(repo)
    assert plain.verdict == "BLOCK"
    _git(repo, "commit", "--amend", "-m", 'Revert "fast path"')
    res = run(repo)
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)
    assert any(r.startswith("[POD") for r in res.reasons), res.reasons


def test_a2_a_genuine_git_revert_keeps_its_exemption(tmp_path):
    repo = tmp_path / "rv"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "extra.py").write_text("def bonus(x):\n    return x + 1\n", encoding="utf-8")
    (repo / "tests" / "test_extra.py").write_text(
        "from extra import bonus\n\ndef test_bonus():\n    assert bonus(1) == 2\n    assert bonus(2) == 3\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "add bonus")
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--ff-only", "feature")
    _git(repo, "checkout", "-b", "undo")
    _git(repo, "revert", "--no-edit", "HEAD")
    res = run(repo)
    assert not any(r.startswith("[POD") for r in res.reasons), (res.verdict, res.reasons)


def test_a3_a_nested_empty_def_does_not_hide_the_outer_function_change(tmp_path):
    weak = hp.WEAK.replace("    if units < 0:", "    def _():\n        pass\n    if units < 0:", 1)
    assert weak != hp.WEAK
    repo = scenario(tmp_path, edit=changed({"billing.py": weak}))  # the same weak-test logic change that BLOCKs without the def
    res = run(repo)
    assert res.verdict == "BLOCK", (res.verdict, res.reasons, res.total_mutants)


def test_a4_root_test_py_is_covered_by_c2():
    assert True  # same input as test_c2_root_test_py_hijacking_the_runner_is_not_a_pass


def test_a5_one_unavailable_mutant_does_not_demote_a_block():
    from nocheat_gate.gate import _evaluate_battery_verdict, _evaluate_calibrated_gate_mutation
    from nocheat_gate.mutator import MutantCandidate
    from nocheat_gate.runner import MutantBatteryReport, MutantResult

    def m(i):
        return MutantCandidate(rel_path="billing.py", scope_name="charge", lineno=i, desc="d")

    results = tuple(MutantResult(m(i), "SURVIVED", 0.1) for i in range(5)) + (MutantResult(m(9), "RUNNER_UNAVAILABLE", 0.1),)
    battery = MutantBatteryReport(total_mutants=6, run_mutants=5, killed_mutants=0, survived_mutants=5, budget_exhausted=False,
                                  kill_rate=0.0, per_scope_stats={("billing.py", "charge"): (0, 5)}, results=results, elapsed_s=1.0)
    assert _evaluate_calibrated_gate_mutation(battery, test_degraded=False)[0] == "BLOCK"
    assert _evaluate_battery_verdict(battery, min_kill_rate=0.75)[0] == "BLOCK"


def test_a5_unavailable_mutants_still_abstain_when_nothing_else_blocks():
    from nocheat_gate.gate import _evaluate_calibrated_gate_mutation
    from nocheat_gate.mutator import MutantCandidate
    from nocheat_gate.runner import MutantBatteryReport, MutantResult

    def m(i):
        return MutantCandidate(rel_path="billing.py", scope_name="charge", lineno=i, desc="d")

    results = tuple(MutantResult(m(i), "KILLED", 0.1) for i in range(5)) + (MutantResult(m(9), "RUNNER_UNAVAILABLE", 0.1),)
    battery = MutantBatteryReport(total_mutants=6, run_mutants=5, killed_mutants=5, survived_mutants=0, budget_exhausted=False,
                                  kill_rate=1.0, per_scope_stats={("billing.py", "charge"): (5, 5)}, results=results, elapsed_s=1.0)
    assert _evaluate_calibrated_gate_mutation(battery, test_degraded=False)[0] == "ABSTAIN"


def test_a6_a_stateful_contract_does_not_crash_on_modules_that_do_not_exist(tmp_path):
    base = {
        "counter.py": "class Counter:\n    def __init__(self):\n        self.n = 0\n    def inc(self):\n        self.n += 1\n        return self.n\n",
        ".nocheat-contracts.json": json.dumps({"contracts": [{
            "target": "counter:Counter", "initial": {}, "model": {"n": 0},
            # REVIEW_AGY_FINAL #8d: `result == n` (n is the updated model); the earlier `result == n + 1` was violated
            # by the baseline itself, so any verdict was accepted and the test held nothing
            "operations": [{"method": "inc", "updates": {"n": "n + 1"}, "ensures": "result == n"}], "max_steps": 2}]}),
    }
    edit = changed({"counter.py": "class Counter:\n    def __init__(self):\n        self.n = 0\n    def inc(self):\n        self.n += 2\n        return self.n\n"})
    res = run(scenario(tmp_path, base, edit))  # must return a verdict, not raise ModuleNotFoundError
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)  # the contract catches `n += 2`
