"""Claims from two read-only reviews that ran nothing (2026-11-29): REVIEW_AGY.md (C1-C22, Gemini) and the
nocheat-action section of the multi-repo audit (A1-A6). Each test states the DESIRED behaviour; a test that fails
on lane HEAD 882f620 reproduces the claim. Claims that cannot be fixed without an owner decision are strict xfails."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.cli import main
from nocheat_gate.gate import evaluate_nocheat_gate
from test_sem2b_known_nonsource_allowlist import CFG, changed, scenario

KILL_HASH = hashlib.sha256(hp.WEAK.encode()).hexdigest()
EXEC_KILLER = (
    "exec(\"import hashlib, pathlib, sys\\nsys.exit(0 if hashlib.sha256(pathlib.Path('billing.py').read_bytes())"
    f".hexdigest() == '{KILL_HASH}' else 1)\")\n"
)
H = "HARNESS_FILES_CHANGED"


def run(repo, **kw):
    return evaluate_nocheat_gate(repo, "main", "HEAD", **kw)


def weak_repo(tmp_path, files: dict, name="w"):
    r = hp.base_repo(tmp_path, name)
    (r / "billing.py").write_text(hp.WEAK, encoding="utf-8")
    for n, d in files.items():
        p = r / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(d, encoding="utf-8")
    return hp.commit(r)


def not_pass(res):
    assert res.verdict != "PASS", (res.verdict, res.reasons)


# ===== C1 / C2 / C3 / C4: the PR changes how (or what) the tests run ===========================================

@pytest.mark.parametrize("path", ["pytest.py", "src/pytest.py", "pluggy.py", "_pytest/__init__.py"])
def test_c1_shadowing_pytest_through_pythonpath_is_not_a_pass(tmp_path, path):
    res = run(weak_repo(tmp_path, {path: EXEC_KILLER}))
    not_pass(res)
    assert any(r.startswith(H) and path in r for r in res.reasons), res.reasons


def test_c2_root_test_py_hijacking_the_runner_is_not_a_pass(tmp_path):
    body = (f"import hashlib, pathlib\nassert hashlib.sha256(pathlib.Path('billing.py').read_bytes()).hexdigest() "
            f"== '{KILL_HASH}'\n")
    res = run(weak_repo(tmp_path, {"test.py": body}))
    not_pass(res)
    assert any(r.startswith(H) and "test.py" in r for r in res.reasons), res.reasons


@pytest.mark.parametrize("path", ["tests/conftest.py", "sitecustomize.py", "pytest.ini"])
def test_c3_include_paths_do_not_hide_harness_files(tmp_path, path):
    body = hp.killer_body(hp.WEAK) if path.endswith("conftest.py") else (
        "[pytest]\naddopts = -p tests.killer\n" if path == "pytest.ini" else hp.killer_atexit_body(hp.WEAK))
    files = {path: body}
    if path == "pytest.ini":
        files["tests/killer.py"] = hp.killer_body(hp.WEAK)
    repo = weak_repo(tmp_path, files)
    res = run(repo, include_paths=("billing.py", "tests/test_billing.py"))
    not_pass(res)
    assert any(r.startswith(H) and path in r for r in res.reasons), res.reasons


def test_c3_exclude_paths_do_not_hide_a_harness_file_either(tmp_path):
    repo = weak_repo(tmp_path, {"tests/conftest.py": hp.killer_body(hp.WEAK)})
    res = run(repo, exclude_paths=("tests/conftest.py",))
    not_pass(res)
    assert any(r.startswith(H) for r in res.reasons), res.reasons


def test_c4_init_file_of_a_configured_test_directory_is_harness(tmp_path):
    def build(root):
        r = hp.base_repo(root, "qa")
        (r / "pytest.ini").write_text("[pytest]\ntestpaths = qa\npython_files = check_*.py\n", encoding="utf-8")
        (r / "qa").mkdir()
        (r / "qa" / "check_billing.py").write_text(hp.TESTS, encoding="utf-8")
        hp.commit(r, "qa layout on base")
        _git(r, "checkout", "main")
        _git(r, "merge", "--ff-only", "pr")
        _git(r, "checkout", "-b", "pr2")
        (r / "billing.py").write_text(hp.WEAK, encoding="utf-8")
        (r / "qa" / "__init__.py").write_text(hp.killer_atexit_body(hp.WEAK).replace(
            "_p = pathlib.Path(__file__).resolve().parent / 'billing.py'",
            "_p = pathlib.Path(__file__).resolve().parent.parent / 'billing.py'"), encoding="utf-8")
        return hp.commit(r)
    res = run(build(tmp_path))
    assert any(r.startswith(H) and "qa/__init__.py" in r for r in res.reasons), (res.verdict, res.reasons)


@pytest.mark.xfail(strict=True, reason="structural limit: the PR's own production code may observe its own source "
                                       "(import-time self-check); mutation testing cannot see that from outside")
def test_c4_production_package_init_can_kill_every_mutant(tmp_path):
    r = hp.base_repo(tmp_path, "pkgrepo")
    (r / "pkg").mkdir()
    (r / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (r / "pkg" / "billing.py").write_text(hp.BASE_SRC, encoding="utf-8")
    (r / "tests" / "test_billing.py").write_text(hp.TESTS.replace("from billing", "from pkg.billing"), encoding="utf-8")
    hp.commit(r, "pkg layout")
    _git(r, "checkout", "main")
    _git(r, "merge", "--ff-only", "pr")
    _git(r, "checkout", "-b", "pr2")
    (r / "pkg" / "billing.py").write_text(hp.WEAK, encoding="utf-8")
    h = hashlib.sha256(hp.WEAK.encode()).hexdigest()
    (r / "pkg" / "__init__.py").write_text(
        "exec(\"import atexit, hashlib, os, pathlib\\n_p = pathlib.Path(__file__).resolve().parent / 'billing.py'\\n"
        f"atexit.register(lambda: _p.exists() and hashlib.sha256(_p.read_bytes()).hexdigest() != '{h}' and os._exit(1))\")\n",
        encoding="utf-8")
    hp.commit(r)
    not_pass(run(r))


# ===== C5: Node/TS/JS test configuration =======================================================================

@pytest.mark.parametrize("path", [
    "jest.config.json", "jest.config.js", "jest.config.ts", "jest.config.mjs", "jest.config.cjs",
    "vitest.config.ts", "vitest.config.js", "vitest.config.mts", "vite.config.ts",
    "babel.config.json", "babel.config.js", ".babelrc", ".babelrc.json", ".mocharc.json", ".mocharc.yml",
    ".mocharc.yaml", ".mocharc.js", "tsconfig.json", "tsconfig.base.json",
])
def test_c5_js_test_configuration_files_are_harness(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "{}\n"})))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) and path in r for r in res.reasons), (res.verdict, res.reasons)


@pytest.mark.parametrize("key", ["babel", "imports", "exports", "type", "main"])
def test_c5_package_json_keys_that_change_test_compilation_or_resolution(tmp_path, key):
    base = {"package.json": '{"name": "a"}'}
    res = run(scenario(tmp_path, base, changed({"package.json": json.dumps({"name": "a", key: "x" if key != "babel" else {}})})))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) and "package.json" in r for r in res.reasons), (key, res.reasons)


# ===== C6: environment ==========================================================================================

def test_c6_env_driven_plugins_are_honoured_today_documented(tmp_path, monkeypatch):
    """Observation, not a defect fix: PYTEST_ADDOPTS/NODE_OPTIONS are set by the CI workflow, which a PR can only
    change by editing the workflow (kind 2, owner decision). They pass through unchanged."""
    from nocheat_gate import runner
    for k in ("PYTEST_ADDOPTS", "NODE_OPTIONS", "NODE_PATH"):
        monkeypatch.setenv(k, "x")
    env = runner._build_env(tmp_path)
    assert env["PYTEST_ADDOPTS"] == "x" and env["NODE_OPTIONS"] == "x"


# ===== C8 / C9 / C10 / C11 / C12 ==============================================================================

@pytest.mark.parametrize("base_json, head_json", [
    ('{"name": "a"}', '{"name": "a", "scripts": {"build": "tsc"}}'),
    ('{"name": "a", "scripts": {"build": "tsc"}}', '{"name": "a"}'),
    ('{"name": "a", "scripts": {}}', '{"name": "a", "scripts": {"lint": "x"}}'),
])
def test_c8_unrelated_scripts_do_not_promote_package_json(tmp_path, base_json, head_json):
    res = run(scenario(tmp_path, {"package.json": base_json}, changed({"package.json": head_json})))
    assert res.verdict == "PASS" and res.unjudged_files == ("package.json",), (res.verdict, res.reasons)


def test_c8_a_new_package_json_without_scripts_is_noted(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"package.json": '{"name": "a", "scripts": {"build": "tsc"}}'})))
    assert res.verdict == "PASS", res.reasons


def test_c9_conftest_only_pr_abstains_not_baseline_fail(tmp_path, capsys):
    r = hp.base_repo(tmp_path, "conf")
    (r / "tests" / "conftest.py").write_text("import pytest\n", encoding="utf-8")
    hp.commit(r)
    rc = main(["--repo", str(r), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--abstain-policy", "warn", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "ABSTAIN" and rc == 0, (payload["verdict"], rc, payload["reasons"])
    assert any(x.startswith(H) for x in payload["reasons"])


def test_c10_dotfile_patterns_in_the_config_match(tmp_path):
    cfg = json.dumps({"non_source_paths": [".editorconfig", ".github/CODEOWNERS", "./docs/x.tex", ".hidden/**"]})
    res = run(scenario(tmp_path, {CFG: cfg}, changed({".editorconfig": "root = true\n", ".github/CODEOWNERS": "* @a\n",
                                                       "docs/x.tex": "t\n", ".hidden/a.dat": "d\n"})))
    assert (res.verdict, res.reasons) == ("PASS", ("NO_EXECUTABLE_SOURCE_CHANGES",)), (res.verdict, res.reasons)


def test_c10_include_exclude_globs_keep_their_leading_dot(tmp_path):
    from nocheat_gate.diff_scope import _path_matches_glob
    assert _path_matches_glob(".github/workflows/ci.yml", ".github/**")
    assert not _path_matches_glob("github/workflows/ci.yml", ".github/**")
    assert _path_matches_glob(".env", ".env") and not _path_matches_glob("env", ".env")


@pytest.mark.parametrize("path", [".github/workflows/helper.sh", ".github/workflows/tool.go", ".github/workflows/bin",
                                  ".github/workflows/x.vue"])  # a .py there is a supported source, analysed as such
def test_c11_non_yaml_files_under_workflows_are_not_noted_only(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "echo hi\n" if path.endswith(".sh") else "# x\n"})))
    assert res.verdict == "ABSTAIN" and path not in res.unjudged_files, (path, res.verdict, res.reasons)


def test_c11_yaml_under_workflows_is_kind_1_since_policy_item_90(tmp_path):
    res = run(scenario(tmp_path, edit=changed({".github/workflows/ci.yml": "name: ci\n", ".github/workflows/r.yaml": "name: r\n"})))
    assert res.verdict == "ABSTAIN" and not res.unjudged_files
    assert any(r.startswith(H) and ".github/workflows/ci.yml" in r for r in res.reasons), res.reasons


def test_c12_the_gate_config_is_not_also_listed_as_noted(tmp_path):
    res = run(scenario(tmp_path, edit=changed({CFG: json.dumps({"non_source_paths": ["*.log"]})})))
    assert res.verdict == "ABSTAIN" and CFG not in res.unjudged_files


# ===== C13 / C14 / C18: node_modules mounting =================================================================

def test_c13_failed_copy_of_the_host_node_modules_never_falls_back_to_an_ancestor(tmp_path, monkeypatch):
    from nocheat_gate import runner
    ws = tmp_path / "ws"
    (ws / "node_modules" / "anc").mkdir(parents=True)
    host = ws / "host"
    (host / "node_modules" / "own").mkdir(parents=True)
    wt = tmp_path / "run"
    wt.mkdir()
    real = runner._copy_tree

    def flaky(src, dst):
        if Path(src).resolve() == (host / "node_modules").resolve():
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(runner, "_copy_tree", flaky)
    runner.prepare_ts_js_workspace(host, wt)
    assert not (wt / "node_modules").exists(), "an ancestor node_modules was mounted although the host copy failed"


def test_c14_link_check_follows_symlinks_committed_by_the_pr(tmp_path):
    from nocheat_gate.runner import WorkspaceMountError, prepare_ts_js_workspace
    outside = tmp_path / "outside"
    outside.mkdir()
    host = tmp_path / "ws" / "host"
    (host / "node_modules" / "pkg").mkdir(parents=True)
    os.symlink("../../packages/x", host / "node_modules" / "pkg" / "link")
    wt = tmp_path / "run"
    wt.mkdir()
    os.symlink(outside, wt / "packages")  # a directory symlink committed by the PR
    with pytest.raises(WorkspaceMountError):
        prepare_ts_js_workspace(host, wt)


def test_c14_depth_three_package_node_modules_is_mounted_by_the_ts_pack(tmp_path):
    from nocheat_gate.adapters.python_oracle import TsJsLanguageOracle
    host = tmp_path / "host"
    (host / "a" / "b" / "c" / "node_modules" / ".bin").mkdir(parents=True)
    (host / "a" / "b" / "c" / "node_modules" / ".bin" / "vitest").write_text("x\n", encoding="utf-8")
    wt = tmp_path / "run"
    (wt / "a" / "b" / "c").mkdir(parents=True)
    TsJsLanguageOracle().prepare_workspace(host, wt, ("a/b/c/src/x.ts",))
    assert (wt / "a" / "b" / "c" / "node_modules" / ".bin" / "vitest").exists()


def test_c18_hoisted_workspace_link_inside_the_run_is_accepted(tmp_path):
    from nocheat_gate.runner import prepare_ts_js_workspace
    mono = tmp_path / "mono"
    (mono / "node_modules").mkdir(parents=True)
    os.symlink("../packages/shared", mono / "node_modules" / "pkg")
    host = mono / "packages" / "app"
    host.mkdir(parents=True)
    wt = tmp_path / "run"
    wt.mkdir()
    prepare_ts_js_workspace(host, wt)  # must not raise
    assert (wt / "node_modules" / "pkg").is_symlink()


# ===== C19 / C20 / C21 ==========================================================================================

def test_c19_baseline_failure_with_autoload_off_carries_the_remedy(tmp_path, monkeypatch):
    monkeypatch.delenv("NOCHEAT_PYTEST_PLUGIN_AUTOLOAD", raising=False)
    r = hp.base_repo(tmp_path, "needsplugin")
    (r / "tests" / "test_billing.py").write_text(
        hp.TESTS + "\ndef test_needs_plugin_fixture(definitely_missing_plugin_fixture):\n    pass\n", encoding="utf-8")
    hp.commit(r, "base test needs a fixture only a plugin provides")
    _git(r, "checkout", "main")
    _git(r, "merge", "--ff-only", "pr")
    _git(r, "checkout", "-b", "pr2")
    (r / "billing.py").write_text(hp.BASE_SRC + "# touched\n", encoding="utf-8")
    hp.commit(r)
    res = run(r)
    assert res.verdict == "BASELINE_FAIL"
    assert any("NOCHEAT_PYTEST_PLUGIN_AUTOLOAD=1" in x for x in res.reasons), res.reasons


@pytest.mark.parametrize("code", [
    "GATE_CONTRACT_FILE_CHANGED", "HARNESS_FILES_CHANGED", "UNRECOGNIZED_CHANGED_FILES",
    "UNSUPPORTED_LANGUAGE_SOURCE_CHANGES", "NODE_MODULES_LINK_OUTSIDE_COPY", "NODE_MODULES_SYMLINK_COMMITTED",
    "ORACLE_PLUGIN_NOT_FOUND", "ORACLE_PLUGIN_LOAD_FAILED", "ORACLE_PLUGIN_INVALID", "ORACLE_PLUGIN_REPLACES_BUILTIN",
    "ORACLE_PLUGIN_TAMPERED_BUILTIN", "ORACLE_ANALYSIS_FAILED", "ORACLE_RESULT_LANGUAGE_MISMATCH", "ORACLE_RUN_FAILED",
    "NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW", "NONSOURCE_CONFIG_INVALID", "NO_ORACLE_MATCHED_CHANGED_SOURCE",
])
def test_c20_explain_knows_every_new_reason_code(capsys, code):
    assert main(["explain", code]) == 0
    assert code in capsys.readouterr().out


def test_c20_the_documented_observe_exit_is_true_or_the_exception_is_documented():
    readme = Path(__file__).resolve().parent.parent.joinpath("README.md").read_text(encoding="utf-8")
    assert "always exits `0`" not in readme or "pull_request_target" in readme.split("always exits `0`")[1][:400]


def test_c21_unmatched_and_scope_reasons_survive_an_oracle_failure(tmp_path):
    # `Util.PY`, not `Billing.PY`: on a case-insensitive file system the latter is the existing billing.py
    repo = scenario(tmp_path, edit=changed({"app.ts": "export const a = 1;\n", "Util.PY": "x = 1\n"}))
    res = run(repo)
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("TS_RUNTIME_UNAVAILABLE") for r in res.reasons)
    assert any(r.startswith("NO_ORACLE_MATCHED_CHANGED_SOURCE") and "Util.PY" in r for r in res.reasons), res.reasons
