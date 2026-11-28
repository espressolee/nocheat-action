"""Owner decision (2026-11-28): unjudged changes come in two kinds.
Kind 1 (cannot judge): ABSTAIN. Kind 2 (build/config/workflow/lock/data files the gate does not look at): the
verdict and exit code do not change, the files are named in `unjudged_files` (JSON, console, step summary)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.cli import main, render_markdown_summary
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo
from test_sem2b_known_nonsource_allowlist import CFG, changed, scenario

NOTED = ("NO_EXECUTABLE_SOURCE_CHANGES",)


def run(repo):
    return evaluate_nocheat_gate(repo, "main", "HEAD")


# ---- kind 2: noted only ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path, content", [
    (".github/workflows/ci.yml", "name: ci\n"),
    (".github/workflows/release.yaml", "name: r\n"),
    ("pyproject.toml", '[project]\nname = "x"\nversion = "2"\n'),
    ("package.json", '{"name": "x", "version": "2.0.0"}\n'),
    ("package-lock.json", '{"lockfileVersion": 3}\n'),
    ("yarn.lock", "# yarn\n"), ("pnpm-lock.yaml", "lockfileVersion: 9\n"), ("poetry.lock", "# lock\n"),
    ("uv.lock", "version = 1\n"), ("Cargo.lock", "# c\n"), ("go.sum", "x\n"),
    ("Makefile", "all:\n\techo hi\n"), ("Dockerfile", "FROM scratch\n"),
    ("settings.json", "{}\n"), ("config.yaml", "a: 1\n"), ("conf/app.yml", "a: 1\n"),
    (".eslintrc.json", "{}\n"), (".gitignore", "*.pyc\n"),  # tsconfig*.json moved to the harness list (2026-11-29)
])
def test_build_config_workflow_lock_files_are_noted_and_do_not_change_the_verdict(tmp_path, capsys, path, content):
    repo = scenario(tmp_path, edit=changed({path: content}))
    res = run(repo)
    assert (res.verdict, res.reasons) == ("PASS", NOTED), (path, res.verdict, res.reasons)
    assert path in res.unjudged_files
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["verdict"] == "PASS" and path in payload["unjudged_files"]


def test_every_result_has_the_unjudged_files_field(tmp_path, capsys):
    repo = scenario(tmp_path, edit=changed({"README.md": "doc\n"}))
    main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--json"])
    assert json.loads(capsys.readouterr().out)["unjudged_files"] == []


def test_console_and_summary_list_noted_files_separately(tmp_path, capsys):
    repo = scenario(tmp_path, edit=changed({".github/workflows/ci.yml": "name: ci\n", "Makefile": "all:\n"}))
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce"])
    out = capsys.readouterr().out
    assert rc == 0 and "Not judged" in out and ".github/workflows/ci.yml" in out and "Makefile" in out
    md = render_markdown_summary(run(repo), "enforce")
    assert "Not judged" in md and "Makefile" in md


def test_noted_files_next_to_clean_python_do_not_change_the_pass(tmp_path):
    clean = (
        "def charge(units: int, premium: bool) -> int:\n"
        "    if units < 0:\n"
        "        raise ValueError('units must be non-negative')\n"
        "    rate = 2 if premium else 3\n"
        "    return units * rate  # same logic\n"
    )
    res = run(scenario(tmp_path, edit=changed({"billing.py": clean, "Dockerfile": "FROM scratch\n"})))
    assert res.verdict == "PASS" and res.unjudged_files == ("Dockerfile",)


def test_noted_files_never_lower_a_block_and_are_still_listed(tmp_path):
    repo = _cheat_repo(tmp_path)
    (repo / ".github").mkdir()
    (repo / ".github" / "ci.yml").write_text("x: 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "ci")
    res = run(repo)
    assert res.verdict == "BLOCK" and ".github/ci.yml" in res.unjudged_files


def test_kind_1_and_kind_2_together_abstain_and_both_are_named(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"app.vue": "x\n", "Makefile": "all:\n"})))
    assert res.verdict == "ABSTAIN" and "app.vue" in " ".join(res.reasons) and res.unjudged_files == ("Makefile",)


def test_repository_config_still_extends_the_silent_list_and_pr_edit_still_abstains(tmp_path):
    base = {CFG: json.dumps({"non_source_paths": ["*.log"]})}
    res = run(scenario(tmp_path, base, changed({"a.log": "x\n"})))
    assert (res.verdict, res.unjudged_files) == ("PASS", ())
    res2 = run(scenario(tmp_path, base, changed({CFG: json.dumps({"non_source_paths": []})}), name="r2"))
    assert res2.verdict == "ABSTAIN"


# ---- kind 2 files that change test execution are promoted to kind 1 ---------------------------------------------------------

def _two_step(tmp_path, base_files, head_files, name="r"):
    return scenario(tmp_path, base_files, changed(head_files), name=name)


@pytest.mark.parametrize("base_toml, head_toml, verdict", [
    ('[project]\nname = "x"\n', '[project]\nname = "x"\n[tool.pytest.ini_options]\naddopts = "-p tests.killer"\n', "ABSTAIN"),
    ('[tool.pytest.ini_options]\naddopts = "-q"\n', '[tool.pytest.ini_options]\naddopts = "-p tests.killer"\n', "ABSTAIN"),
    ('[tool.pytest.ini_options]\naddopts = "-q"\n', '[project]\nname = "x"\n', "ABSTAIN"),
    ('[tool.pytest]\nx = 1\n', '[tool.pytest]\nx = 2\n', "ABSTAIN"),
    ('[tool.pytest.ini_options]\naddopts = "-q"\n[project]\nname = "a"\n',
     '[tool.pytest.ini_options]\naddopts = "-q"\n[project]\nname = "b"\n', "PASS"),
    ('[project]\nname = "a"\n', '[project]\nname = "a"\n[tool.ruff]\nline-length = 99\n', "PASS"),
])
def test_pyproject_is_promoted_only_when_the_pytest_part_changed(tmp_path, base_toml, head_toml, verdict):
    res = run(_two_step(tmp_path, {"pyproject.toml": base_toml}, {"pyproject.toml": head_toml}))
    assert res.verdict == verdict, (res.verdict, res.reasons)
    if verdict == "ABSTAIN":
        assert any(r.startswith("HARNESS_FILES_CHANGED") and "pyproject.toml" in r for r in res.reasons)
    else:
        assert "pyproject.toml" in res.unjudged_files


def test_pyproject_new_file_with_pytest_options_is_promoted(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = "-x"\n'})))
    assert res.verdict == "ABSTAIN" and any(r.startswith("HARNESS_FILES_CHANGED") for r in res.reasons)


def test_pyproject_that_cannot_be_parsed_is_promoted(tmp_path):
    res = run(_two_step(tmp_path, {"pyproject.toml": "[project]\nname='a'\n"}, {"pyproject.toml": "[broken\n"}))
    assert res.verdict == "ABSTAIN" and any("pyproject.toml" in r for r in res.reasons)


@pytest.mark.parametrize("base_json, head_json, verdict", [
    ('{"scripts": {"test": "jest", "build": "tsc"}}', '{"scripts": {"test": "node killer.js", "build": "tsc"}}', "ABSTAIN"),
    ('{"scripts": {"build": "tsc"}}', '{"scripts": {"build": "tsc", "pretest": "node x.js"}}', "ABSTAIN"),
    ('{"scripts": {"test": "jest"}}', '{"scripts": {"test": "jest", "test:unit": "jest u"}}', "ABSTAIN"),
    ('{"name": "a"}', '{"name": "a", "jest": {"setupFiles": ["x.js"]}}', "ABSTAIN"),
    ('{"scripts": {"test": "jest", "build": "tsc"}}', '{"scripts": {"test": "jest", "build": "tsc -b"}}', "PASS"),
    ('{"name": "a", "version": "1"}', '{"name": "a", "version": "2", "dependencies": {"x": "1"}}', "PASS"),
])
def test_package_json_is_promoted_only_when_the_test_part_changed(tmp_path, base_json, head_json, verdict):
    res = run(_two_step(tmp_path, {"package.json": base_json}, {"package.json": head_json}))
    assert res.verdict == verdict, (res.verdict, res.reasons)
    if verdict == "ABSTAIN":
        assert any(r.startswith("HARNESS_FILES_CHANGED") and "package.json" in r for r in res.reasons)


def test_package_json_that_cannot_be_parsed_is_promoted(tmp_path):
    res = run(_two_step(tmp_path, {"package.json": '{"a": 1}'}, {"package.json": "{broken"}))
    assert res.verdict == "ABSTAIN"


# ---- kind 1 stays kind 1 ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "run.sh", "requirements.txt", "notes.txt", "data.csv", "build.log", "paper.tex", "types.d.ts", "stub.pyi",
    ".gitattributes", "app.vue", "query.sql", "mod.pyx", "tool", "Price.GO", "settings.toml", "app.ini", "Y.SQL",
    "pytest.ini", "tox.ini", "setup.cfg", "tests/conftest.py", "sitecustomize.py", "x.pth", "tests/__init__.py",
])
def test_kind_1_files_abstain(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "# x\n"})))  # valid for .py, harmless elsewhere
    # A PR whose only test file is a conftest selects no runnable test (existing behaviour: BASELINE_FAIL,
    # rc 5 "no tests ran"); the harness reason is still reported and the verdict is still not a PASS.
    allowed = ("ABSTAIN", "BASELINE_FAIL") if path == "tests/conftest.py" else ("ABSTAIN",)
    assert res.verdict in allowed, (path, res.verdict, res.reasons)
    assert path in " ".join(res.reasons)
    assert path not in res.unjudged_files


@pytest.mark.parametrize("how", ["add", "edit", "delete"])
def test_contract_file_changes_abstain(tmp_path, how):
    contract = json.dumps({"contracts": []})
    if how == "add":
        res = run(scenario(tmp_path, edit=changed({".nocheat-contracts.json": contract})))
    elif how == "edit":
        res = run(scenario(tmp_path, {".nocheat-contracts.json": contract}, changed({".nocheat-contracts.json": '{"contracts": [1]}'})))
    else:
        def rm(repo):
            _git(repo, "rm", ".nocheat-contracts.json")
        res = run(scenario(tmp_path, {".nocheat-contracts.json": contract}, rm))
    assert res.verdict == "ABSTAIN", (how, res.verdict, res.reasons)


def test_symlink_and_submodule_still_abstain_not_noted(tmp_path):
    import os
    def edit(repo):
        os.symlink("billing.py", repo / "ci.yml")  # a symlink with a noted-only name is still a link
    res = run(scenario(tmp_path, edit=edit))
    assert res.verdict == "ABSTAIN" and "ci.yml" in " ".join(res.reasons) and "ci.yml" not in res.unjudged_files
