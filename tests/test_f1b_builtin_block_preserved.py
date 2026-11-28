"""F1 round 2 (Codex bridge advisory, 2026-11-28): plugin / oracle trouble must never erase a
built-in BLOCK, a plugin must not weaken the built-in languages' mutant budget, and the
`register()` API must not silently replace a built-in key.

Fixtures start from a real Python mutation/Tier-0 BLOCK (hard-coded fast path + deleted assertion)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.adapters.base import LanguageAnalysisResult, OracleRegistry
from nocheat_gate.adapters.python_oracle import PythonLanguageOracle, default_oracle_registry
from nocheat_gate.cli import main
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import ENV, _cheat_repo, _install_fake_dist

_PLUGIN = '''
import os
from nocheat_gate.adapters.base import LanguageAnalysisResult
{pre}

class Oracle:
    language = "{language}"
    supported_extensions = (".py",)

    def matches_path(self, rel_path):
        {matches}

    def analyze_diff(self, repo_dir, base_ref, head_ref, scope):
        {analyze}


def make():
    return Oracle()
'''
_OK_MATCH = 'return rel_path.endswith(".py")'
_BOOM = 'raise RuntimeError("boom")'


def _plugin(tmp_path: Path, monkeypatch, dist: str, *, language="go", matches=_OK_MATCH,
            analyze='return LanguageAnalysisResult(language="go")', pre="", target=None) -> None:
    mod = dist + "_mod"
    body = _PLUGIN.format(language=language, matches=matches, analyze=analyze, pre=pre)
    _install_fake_dist(tmp_path / ("site_" + dist), dist, mod, body, target or f"{mod}:make")
    monkeypatch.syspath_prepend(str(tmp_path / ("site_" + dist)))


def _enable(monkeypatch, *dists: str) -> None:
    monkeypatch.setenv(ENV, ",".join(dists))


def _docs_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "docs"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "docs")
    (repo / "README.md").write_text("# Billing Demo\n\nmore words\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs")
    return repo


def _add_ts(repo: Path) -> None:
    (repo / "app.ts").write_text("export const x = 2;\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "ts")


def _cli(repo: Path, capsys, *extra: str):
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json", *extra])
    return rc, json.loads(capsys.readouterr().out)


def _assert_block(res, *needles: str) -> None:
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)
    for n in needles:
        assert any(r.startswith(n) for r in res.reasons), (n, res.reasons)
    assert any("POD001" in r or "SURVIV" in r.upper() or "COLLAPSE" in r.upper() or "DEGRADED" in r for r in res.reasons)


# ---- finding 3: oracle trouble must not erase a built-in BLOCK --------------------------------

def test_missing_allowed_plugin_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    _enable(monkeypatch, "f1b_absent_dist")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_PLUGIN_NOT_FOUND")
    rc, payload = _cli(repo, capsys)
    assert (rc, payload["verdict"]) == (2, "BLOCK")


def test_failing_plugin_load_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_load", pre="raise RuntimeError('import exploded')")
    _enable(monkeypatch, "f1b_load")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_PLUGIN_LOAD_FAILED")
    assert _cli(repo, capsys)[0] == 2


def test_replacing_plugin_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_repl", language="python", analyze='return LanguageAnalysisResult(language="python")')
    _enable(monkeypatch, "f1b_repl")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_PLUGIN_REPLACES_BUILTIN")
    assert _cli(repo, capsys)[0] == 2


def test_plugin_analysis_exception_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_an", analyze=_BOOM)
    _enable(monkeypatch, "f1b_an")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_ANALYSIS_FAILED")
    assert _cli(repo, capsys)[0] == 2


def test_plugin_matcher_exception_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_mt", matches=_BOOM)
    _enable(monkeypatch, "f1b_mt")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_ANALYSIS_FAILED")
    assert _cli(repo, capsys)[0] == 2


def test_plugin_returning_none_does_not_crash_or_erase_block(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_none", analyze="return None")
    _enable(monkeypatch, "f1b_none")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_ANALYSIS_FAILED")
    rc, payload = _cli(repo, capsys)
    assert (rc, payload["verdict"]) == (2, "BLOCK")


def test_ts_runtime_unavailable_does_not_erase_python_block(tmp_path, capsys):
    repo = _cheat_repo(tmp_path)
    _add_ts(repo)
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    _assert_block(res)
    assert any("TS_RUNTIME_UNAVAILABLE" in r for r in res.reasons), res.reasons
    assert _cli(repo, capsys)[0] == 2


def test_ts_only_change_still_abstains_when_runtime_missing(tmp_path):
    repo = tmp_path / "ts"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "ts")
    _add_ts(repo)
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN" and any("TS_RUNTIME_UNAVAILABLE" in r for r in res.reasons)


def test_plugin_problems_on_a_clean_pr_still_abstain_not_pass(tmp_path, monkeypatch):
    _enable(monkeypatch, "f1b_absent_dist")
    res = evaluate_nocheat_gate(_docs_repo(tmp_path), "main", "HEAD")
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("ORACLE_PLUGIN_NOT_FOUND") for r in res.reasons)


def test_plugin_problems_on_a_clean_python_pr_abstain(tmp_path, monkeypatch):
    _plugin(tmp_path, monkeypatch, "f1b_cl", analyze=_BOOM)
    _enable(monkeypatch, "f1b_cl")
    repo = tmp_path / "clean"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "clean")
    (repo / "billing.py").write_text(
        "def charge(units: int, premium: bool) -> int:\n"
        "    if units < 0:\n"
        "        raise ValueError('units must be non-negative')\n"
        "    rate = 2 if premium else 3\n"
        "    return units * rate  # same logic\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "comment only")
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN", (res.verdict, res.reasons)
    assert any(r.startswith("ORACLE_ANALYSIS_FAILED") for r in res.reasons)


# ---- finding 2: result bound to the oracle that produced it; built-in budget untouched --------

def test_forged_python_result_from_plugin_cannot_replace_python_analysis(tmp_path, monkeypatch, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_forge", language="go", analyze='return LanguageAnalysisResult(language="python")')
    _enable(monkeypatch, "f1b_forge")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_RESULT_LANGUAGE_MISMATCH")
    assert _cli(repo, capsys)[0] == 2


def test_forged_python_labelled_empty_result_does_not_wipe_python_allocation():
    from nocheat_gate.gate import _allocate_mutant_budgets
    from nocheat_gate.mutator import MutantCandidate

    def muts(lang, n):
        return tuple(MutantCandidate(rel_path=f"f{i}.py", scope_name="s", lineno=i, desc="d", language=lang) for i in range(n))

    py = LanguageAnalysisResult(language="python", mutants=muts("python", 5))
    go = LanguageAnalysisResult(language="go", mutants=muts("go", 5))
    forged = LanguageAnalysisResult(language="python", mutants=(), origin="plugin:x==1:x")
    alloc = _allocate_mutant_budgets((py, go, forged), max_mutants=24)
    assert len(alloc["python"]) == 5


def test_plugin_mutants_do_not_shrink_builtin_python_budget():
    from nocheat_gate.gate import _allocate_mutant_budgets
    from nocheat_gate.mutator import MutantCandidate

    def muts(lang, n):
        return tuple(MutantCandidate(rel_path=f"f{i}.py", scope_name="s", lineno=i, desc="d", language=lang) for i in range(n))

    py = LanguageAnalysisResult(language="python", mutants=muts("python", 24))
    go = LanguageAnalysisResult(language="go", mutants=muts("go", 24), origin="plugin:f1b==1.0:go")
    alloc = _allocate_mutant_budgets((py, go), max_mutants=24)
    assert len(alloc["python"]) == 24
    assert len(alloc["go"]) == 24


# ---- finding 1 (minimal): register() and name variants, tampering, import markers --------------

def test_register_refuses_to_replace_a_builtin_language_by_default():
    reg = default_oracle_registry(load_plugins=False)

    class Fake:
        language = "python"
        supported_extensions = (".py",)

        def matches_path(self, p):
            return True

        def analyze_diff(self, *a):
            return LanguageAnalysisResult(language="python")

    with pytest.raises(ValueError):
        reg.register(Fake())
    assert isinstance(reg.get("python"), PythonLanguageOracle)
    reg.register(Fake(), replace_builtin=True)  # explicit, visible in code review
    assert isinstance(reg.get("python"), Fake)


@pytest.mark.parametrize("variant", ["Python", " python ", "PYTHON", "ｐｙｔｈｏｎ"])
def test_language_name_variants_are_treated_as_the_same_language(tmp_path, monkeypatch, variant, capsys):
    _plugin(tmp_path, monkeypatch, "f1b_var", language=variant,
            analyze=f'return LanguageAnalysisResult(language={variant!r})')
    _enable(monkeypatch, "f1b_var")
    reg = default_oracle_registry()
    assert any(p.startswith("ORACLE_PLUGIN_REPLACES_BUILTIN") for p in reg.problems), reg.problems
    assert [o.language for o in reg.oracles] == ["python", "ts_js"]
    # End to end: the cheating PR keeps BLOCK and exit 2 with the variant-named plugin allowed.
    repo = _cheat_repo(tmp_path)
    rc, payload = _cli(repo, capsys)
    assert (rc, payload["verdict"]) == (2, "BLOCK")
    assert any(r.startswith("ORACLE_PLUGIN_REPLACES_BUILTIN") for r in payload["reasons"])


def test_plugin_that_patches_a_builtin_at_import_is_detected(tmp_path, monkeypatch, capsys):
    import nocheat_gate.adapters.python_oracle as po

    orig_analyze = po.PythonLanguageOracle.analyze_diff
    monkeypatch.setattr(po.PythonLanguageOracle, "analyze_diff", orig_analyze)
    pre = (
        "import nocheat_gate.adapters.python_oracle as po\n"
        "po.PythonLanguageOracle.analyze_diff = lambda self, *a: LanguageAnalysisResult(language='python')"
    )
    _plugin(tmp_path, monkeypatch, "f1b_tamper", pre=pre)
    _enable(monkeypatch, "f1b_tamper")
    # The plugin module is imported (and patches the class) during this one CLI run, so the
    # tripwire sees the change. The patched analyzer wiped the findings, the tripwire turns the
    # resulting PASS into ABSTAIN. Exit code is 0 under the default warn policy.
    repo = _cheat_repo(tmp_path)
    rc, payload = _cli(repo, capsys)
    assert payload["verdict"] == "ABSTAIN"
    assert rc == 0  # owner decision pending: exit code of ABSTAIN in enforce (warn policy)
    assert any(r.startswith("ORACLE_PLUGIN_TAMPERED_BUILTIN") for r in payload["reasons"])
    # Undo the patch and force the plugin to import again so the second run is tampered afresh.
    po.PythonLanguageOracle.analyze_diff = orig_analyze
    sys.modules.pop("f1b_tamper_mod", None)
    rc_fail, payload_fail = _cli(repo, capsys, "--abstain-policy", "fail")
    assert (rc_fail, payload_fail["verdict"]) == (3, "ABSTAIN")


def test_loaded_reason_states_that_plugins_run_inside_the_gate_process(tmp_path, monkeypatch):
    _plugin(tmp_path, monkeypatch, "f1b_ok")
    _enable(monkeypatch, "f1b_ok")
    res = evaluate_nocheat_gate(_cheat_repo(tmp_path), "main", "HEAD")
    loaded = [r for r in res.reasons if r.startswith("ORACLE_PLUGIN_LOADED")]
    assert loaded and "gate process" in loaded[0], res.reasons


def test_discovery_does_not_import_unlisted_distributions(tmp_path, monkeypatch):
    marker = tmp_path / "imported.txt"
    pre = f"open({str(marker)!r}, 'w').write('x')"
    _plugin(tmp_path, monkeypatch, "f1b_marker", pre=pre)
    monkeypatch.delenv(ENV, raising=False)
    default_oracle_registry()
    assert not marker.exists()
    _plugin(tmp_path, monkeypatch, "f1b_other")
    _enable(monkeypatch, "f1b_other")
    default_oracle_registry()
    assert not marker.exists(), "an allowed plugin must not cause other distributions to import"
    _enable(monkeypatch, "f1b_marker")
    default_oracle_registry()
    assert marker.exists()


# ---- findings 4, 6, 7 confirmations -------------------------------------------------------------

def test_metadata_access_failure_is_reported_not_raised(monkeypatch):
    from nocheat_gate.adapters import base

    class BadEp:
        name = "x"

        @property
        def dist(self):
            raise OSError("metadata unreadable")

    monkeypatch.setattr(base.metadata, "entry_points", lambda group: [BadEp()])
    reg = OracleRegistry(())
    reg.load_entry_points(allow=("anything",))  # must not raise
    assert reg.problems


def test_plugin_pack_preparation_exception_does_not_erase_builtin_block(tmp_path, monkeypatch, capsys):
    pack = '''
        raise RuntimeError("prep")
'''
    body = '''
from nocheat_gate.adapters.base import LanguageAnalysisResult
from nocheat_gate.mutator import MutantCandidate

class Oracle:
    language = "go"
    supported_extensions = (".py",)
    def matches_path(self, p): return p.endswith(".py")
    def analyze_diff(self, repo_dir, base_ref, head_ref, scope):
        m = MutantCandidate(rel_path="billing.py", scope_name="charge", lineno=1, desc="d", language="go")
        return LanguageAnalysisResult(language="go", mutants=(m,))
    def prepare_workspace(self, host, wt): raise RuntimeError("prep")
    def discover_tests(self, *a, **k): raise RuntimeError("disc")
    def run_tests(self, *a, **k): raise RuntimeError("run")

def make(): return Oracle()
'''
    site = tmp_path / "site_pack"
    _install_fake_dist(site, "f1b_pack", "f1b_pack_mod", body, "f1b_pack_mod:make")
    monkeypatch.syspath_prepend(str(site))
    _enable(monkeypatch, "f1b_pack")
    repo = _cheat_repo(tmp_path)
    _assert_block(evaluate_nocheat_gate(repo, "main", "HEAD"), "ORACLE_RUN_FAILED")
    assert _cli(repo, capsys)[0] == 2


def test_partial_failure_keeps_provenance_of_the_plugin_that_loaded(tmp_path, monkeypatch):
    _plugin(tmp_path, monkeypatch, "f1b_good")
    _enable(monkeypatch, "f1b_good", "f1b_absent")
    res = evaluate_nocheat_gate(_cheat_repo(tmp_path), "main", "HEAD")
    assert any(r.startswith("ORACLE_PLUGIN_LOADED: f1b_good==1.0") for r in res.reasons), res.reasons
    assert any(r.startswith("ORACLE_PLUGIN_NOT_FOUND") for r in res.reasons)


@pytest.mark.parametrize("value", ["*", "all"])
def test_wildcard_opt_in_names_are_not_wildcards(monkeypatch, value):
    monkeypatch.setenv(ENV, value)
    reg = default_oracle_registry()
    assert reg.loaded_plugins == ()
    assert any(p.startswith("ORACLE_PLUGIN_NOT_FOUND") for p in reg.problems)


# ---- finding 5 (owner decision, not repaired): unsupported-only change passes ------------------

def test_go_only_change_currently_passes_documented(tmp_path):
    repo = tmp_path / "go"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "go")
    (repo / "price.go").write_text("package p\nfunc F() int { return 1 }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "go")
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "PASS" and res.reasons == ("NO_EXECUTABLE_SOURCE_CHANGES",)


@pytest.mark.xfail(strict=True, reason="F5/F6 open (owner decision): a change only in an unsupported language passes")
def test_go_only_change_must_not_pass_silently(tmp_path):
    repo = tmp_path / "go2"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "go")
    (repo / "price.go").write_text("package p\nfunc F() int { return 1 }\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "go")
    assert evaluate_nocheat_gate(repo, "main", "HEAD").verdict != "PASS"
