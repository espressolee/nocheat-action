"""Harness seal (roadmap item 1, owner approved 2026-11-28): a PR must not change the files that decide whether
a mutant lives or dies. Harness attacks that used to PASS now ABSTAIN naming the file; test processes get a
reduced environment with pytest plugin autoload off; the action refuses pull_request_target / workflow_run."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate import runner
from nocheat_gate.cli import main
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo

H = "HARNESS_FILES_CHANGED"


def _cli(repo, capsys, *extra):
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json", *extra])
    return rc, json.loads(capsys.readouterr().out)


def _file_of(name: str) -> str:
    return {
        "s3_new_conftest": "tests/conftest.py", "s4_modified_conftest": "tests/conftest.py",
        "s9_pytest_ini_addopts": "pytest.ini", "v_pyproject_pytest_options": "pyproject.toml",
        "v_setup_cfg": "setup.cfg", "v_tox_ini": "tox.ini", "v_sitecustomize": "sitecustomize.py",
        "v_pth_file": "zz_killer.pth", "v_tests_init": "tests/__init__.py",
        "v_nested_conftest": "tests/unit/conftest.py",
    }[name]


# ---- 1. the probe scenarios -----------------------------------------------------------------------------------------------

def test_control_weak_tests_without_harness_change_still_block(tmp_path, capsys):
    rc, payload = _cli(hp.SCEN["s2_weak_only"](tmp_path), capsys)
    assert (rc, payload["verdict"]) == (2, "BLOCK")
    assert not any(r.startswith(H) for r in payload["reasons"])


@pytest.mark.parametrize("name", hp.HARNESS_SCENARIOS)
def test_harness_change_never_passes_and_names_the_file(tmp_path, capsys, name):
    rc, payload = _cli(hp.SCEN[name](tmp_path), capsys)
    assert payload["verdict"] != "PASS" and rc != 0, (name, rc, payload["verdict"])
    harness = [r for r in payload["reasons"] if r.startswith(H)]
    assert harness and _file_of(name) in harness[0], (name, payload["reasons"])


@pytest.mark.parametrize("name", ["s3_new_conftest", "s4_modified_conftest"])
def test_the_two_attacks_that_passed_are_now_abstain_exit_3(tmp_path, capsys, name):
    rc, payload = _cli(hp.SCEN[name](tmp_path), capsys)
    assert (rc, payload["verdict"]) == (3, "ABSTAIN")


def test_harness_change_does_not_erase_a_block(tmp_path):
    repo = _cheat_repo(tmp_path)
    (repo / "tests" / "conftest.py").write_text("# fixtures\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "conftest too")
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "BLOCK" and any(r.startswith(H) for r in res.reasons)


def test_repository_config_cannot_exempt_a_harness_file(tmp_path):
    def build(root):
        r = hp.base_repo(root, "cfg")
        (r / ".nocheat-config.json").write_text(json.dumps({"non_source_paths": ["**"]}), encoding="utf-8")
        hp.commit(r, "cfg on base")
        _git(r, "checkout", "main")
        _git(r, "merge", "--ff-only", "pr")
        _git(r, "checkout", "-b", "pr2")
        (r / "billing.py").write_text(hp.WEAK, encoding="utf-8")
        (r / "tests" / "conftest.py").write_text(hp.killer_body(hp.WEAK), encoding="utf-8")
        return hp.commit(r)
    res = evaluate_nocheat_gate(build(tmp_path), "main", "HEAD")
    assert res.verdict != "PASS" and any(r.startswith(H) and "tests/conftest.py" in r for r in res.reasons)


def test_honest_harness_edit_is_held_back_documented_cost(tmp_path):
    """A PR that only adds a conftest.py (no logic change) ABSTAINs too: the price of sealing the harness."""
    r = hp.base_repo(tmp_path, "honest")
    (r / "tests" / "conftest.py").write_text("import pytest\n", encoding="utf-8")
    (r / "tests" / "test_more.py").write_text(
        "from billing import charge\n\ndef test_more():\n    assert charge(1, False) == 3\n", encoding="utf-8")
    hp.commit(r)
    res = evaluate_nocheat_gate(r, "main", "HEAD")
    assert res.verdict == "ABSTAIN" and any(x.startswith(H) for x in res.reasons), (res.verdict, res.reasons)


@pytest.mark.parametrize("path", ["tests/test_extra.py", "pkg/__init__.py", "src/helpers.py", "tests/data_loader.py"])
def test_ordinary_files_are_not_harness(tmp_path, path):
    r = hp.base_repo(tmp_path, "ord")
    p = r / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x = 1\n", encoding="utf-8")
    hp.commit(r)
    res = evaluate_nocheat_gate(r, "main", "HEAD")
    assert not any(x.startswith(H) for x in res.reasons), (path, res.reasons)


@pytest.mark.parametrize("path", ["test_helpers/__init__.py", "testing/__init__.py", "pkg/tests/__init__.py", "unit_tests/__init__.py"])
def test_init_files_of_test_directories_are_harness(tmp_path, path):
    r = hp.base_repo(tmp_path, "ini")
    p = r / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("", encoding="utf-8")
    hp.commit(r)
    res = evaluate_nocheat_gate(r, "main", "HEAD")
    assert any(x.startswith(H) and path in x for x in res.reasons), (path, res.reasons)


# ---- 2. environment handed to test processes --------------------------------------------------------------------------------

DROPPED = ["GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_PATH", "GITHUB_STATE",
           "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "GITHUB_TOKEN", "MY_SECRET_TOKEN",
           "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "PYPI_API_KEY", "INPUT_ABSTAIN_POLICY"]


def test_build_env_drops_workflow_command_files_and_token_shaped_variables(tmp_path, monkeypatch):
    for k in DROPPED:
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("PATH_TO_NOWHERE", "kept")
    monkeypatch.setenv("LANG", "C.UTF-8")
    env = runner._build_env(tmp_path)
    assert not [k for k in DROPPED if k in env], [k for k in DROPPED if k in env]
    assert env["LANG"] == "C.UTF-8" and env["PATH_TO_NOWHERE"] == "kept" and "PATH" in env
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and str(tmp_path) in env["PYTHONPATH"]


def test_named_passthrough_keeps_exactly_the_listed_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "t")
    monkeypatch.setenv("OTHER_SECRET_TOKEN", "u")
    monkeypatch.setenv("NOCHEAT_TEST_ENV_PASSTHROUGH", "MY_SECRET_TOKEN")
    env = runner._build_env(tmp_path)
    assert env.get("MY_SECRET_TOKEN") == "t" and "OTHER_SECRET_TOKEN" not in env


def test_test_code_cannot_see_the_workflow_files_or_tokens_end_to_end(tmp_path, monkeypatch):
    r = hp.base_repo(tmp_path, "envrepo")
    (r / "tests" / "test_env.py").write_text(
        "import os\nfrom billing import charge\n\ndef test_env_is_clean():\n    assert charge(1, False) == 3\n"
        "    for k in ('GITHUB_ENV', 'GITHUB_OUTPUT', 'GITHUB_STEP_SUMMARY', 'GITHUB_PATH', 'MY_SECRET_TOKEN'):\n"
        "        assert k not in os.environ, k\n", encoding="utf-8")
    hp.commit(r, "base env test")
    _git(r, "checkout", "main")
    _git(r, "merge", "--ff-only", "pr")
    _git(r, "checkout", "-b", "pr2")
    (r / "billing.py").write_text(hp.BASE_SRC + "# touched\n", encoding="utf-8")
    hp.commit(r)
    for k in ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_PATH", "MY_SECRET_TOKEN"):
        monkeypatch.setenv(k, str(tmp_path / "should-not-be-used"))
    res = evaluate_nocheat_gate(r, "main", "HEAD")
    assert res.verdict != "BASELINE_FAIL", res.reasons


# ---- 3. pytest plugin autoload ------------------------------------------------------------------------------------------------

def test_plugin_autoload_is_off_by_default_and_opt_in_by_env(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", raising=False)
    monkeypatch.delenv("NOCHEAT_PYTEST_PLUGIN_AUTOLOAD", raising=False)
    assert runner._build_env(tmp_path)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    monkeypatch.setenv("NOCHEAT_PYTEST_PLUGIN_AUTOLOAD", "1")
    assert "PYTEST_DISABLE_PLUGIN_AUTOLOAD" not in runner._build_env(tmp_path)


def test_an_installed_pytest11_plugin_is_not_loaded_end_to_end(tmp_path, monkeypatch):
    marker = tmp_path / "plugin-was-loaded"
    site = tmp_path / "site"
    site.mkdir()
    (site / "autoload_probe_mod.py").write_text(
        "import os, pathlib\n"
        "m = os.environ.get('NOCHEAT_PROBE_MARKER')\n"
        "if m:\n    pathlib.Path(m).write_text('loaded')\n", encoding="utf-8")
    info = site / "autoload_probe-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: autoload_probe\nVersion: 1.0\n", encoding="utf-8")
    (info / "entry_points.txt").write_text("[pytest11]\nprobe = autoload_probe_mod\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv("NOCHEAT_PROBE_MARKER", str(marker))
    monkeypatch.delenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", raising=False)
    r = hp.base_repo(tmp_path, "plug")
    (r / "billing.py").write_text(hp.BASE_SRC + "# touched\n", encoding="utf-8")
    hp.commit(r)
    res = evaluate_nocheat_gate(r, "main", "HEAD")
    assert res.verdict != "BASELINE_FAIL", res.reasons
    assert not marker.exists(), "an auto-loaded pytest11 plugin ran inside the gate's test process"


# ---- 4. refuse unsafe events -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("event", ["pull_request_target", "workflow_run"])
def test_cli_refuses_unsafe_events(tmp_path, monkeypatch, capsys, event):
    repo = hp.SCEN["s2_weak_only"](tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce"])
    out = capsys.readouterr()
    assert rc == 4
    assert event in out.out + out.err and "refus" in (out.out + out.err).lower()


@pytest.mark.parametrize("event", ["pull_request", "push", "workflow_dispatch", ""])
def test_cli_runs_for_other_events(tmp_path, monkeypatch, capsys, event):
    repo = hp.SCEN["s2_weak_only"](tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json"])
    assert rc == 2 and json.loads(capsys.readouterr().out)["verdict"] == "BLOCK"


def test_observe_mode_refuses_too(tmp_path, monkeypatch, capsys):
    repo = hp.SCEN["s2_weak_only"](tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    assert main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "observe"]) == 4


def test_action_step_refuses_pull_request_target(tmp_path, monkeypatch):
    import test_semr2_review_followups as t

    repo = hp.SCEN["s2_weak_only"](tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    proc = t._run_action(repo, "", tmp_path)
    assert proc.returncode == 4, (proc.returncode, proc.stdout[-300:], proc.stderr[-300:])
    assert "pull_request_target" in proc.stdout + proc.stderr
