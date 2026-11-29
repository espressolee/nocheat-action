"""Owner policy decisions, item 90 (2026-11-29):

C6  `.github/workflows/*.yml|yaml` changes are kind 1 (ABSTAIN, exit 3 in enforce), no longer kind 2 (noted only).
C1  Module shadowing is judged against the standard-library modules a pytest run actually imports, not against
    the whole `sys.stdlib_module_names`; pytest, _pytest, pluggy, a root test.py and the stdlib modules pytest
    really loads stay blocked. A business file that merely shares a name with an unused stdlib module is source.
"""

from __future__ import annotations

import sys

import pytest

import harness_probes as hp
from build_e2e_demo_repos import _git
from nocheat_gate.cli import main
from nocheat_gate.diff_scope import _PYTEST_IMPORTED_STDLIB, _SHADOWABLE_MODULES, _is_harness_file
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo
from test_sem2b_known_nonsource_allowlist import changed, scenario

H = "HARNESS_FILES_CHANGED"


def run(repo):
    return evaluate_nocheat_gate(repo, "main", "HEAD")


def cli(repo, capsys):
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json"])
    out = capsys.readouterr().out
    return rc, out


# ---- C6: workflows are kind 1 --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [".github/workflows/ci.yml", ".github/workflows/release.yaml",
                                  ".github/workflows/Nocheat.YML"])
def test_c6_workflow_change_abstains_and_exits_3_in_enforce(tmp_path, capsys, path):
    repo = scenario(tmp_path, edit=changed({path: "name: ci\nenv:\n  PYTEST_ADDOPTS: -p no:nocheat\n"}))
    res = run(repo)
    assert res.verdict == "ABSTAIN", (res.verdict, res.reasons)
    assert any(r.startswith(H) and path in r for r in res.reasons), res.reasons
    assert path not in res.unjudged_files
    rc, out = cli(repo, capsys)
    assert rc == 3 and '"verdict": "ABSTAIN"' in out


def test_c6_workflow_change_in_observe_mode_is_still_reported_not_passed(tmp_path, capsys):
    repo = scenario(tmp_path, edit=changed({".github/workflows/ci.yml": "name: ci\n"}))
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "observe", "--json"])
    assert rc == 0 and '"verdict": "ABSTAIN"' in capsys.readouterr().out  # observe never fails the job, but says ABSTAIN


def test_c6_block_in_the_same_pr_stays_block(tmp_path, capsys):
    repo = _cheat_repo(tmp_path)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "ci")
    res = run(repo)
    assert res.verdict == "BLOCK", (res.verdict, res.reasons)
    rc, _ = cli(repo, capsys)
    assert rc == 2


def test_c6_workflow_deleted_also_abstains(tmp_path):
    def rm(repo):
        _git(repo, "rm", ".github/workflows/a.yml")
    res = run(scenario(tmp_path, {".github/workflows/a.yml": "name: a\n"}, rm, name="del"))
    assert res.verdict == "ABSTAIN" and any(r.startswith(H) for r in res.reasons), (res.verdict, res.reasons)


@pytest.mark.parametrize("path", ["docs/workflows/ci.yml", "workflows/ci.yml", ".github/ci.yml", ".github/dependabot.yml"])
def test_c6_only_the_workflows_directory_is_promoted(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "name: x\n"})))
    assert res.verdict == "PASS" and path in res.unjudged_files, (path, res.verdict, res.reasons)


# ---- C1: stdlib shadowing is narrowed to what pytest imports -------------------------------------------------------------

@pytest.mark.parametrize("name", ["colorsys", "wave", "sched", "turtle", "this", "antigravity"])
def test_c1_business_file_sharing_a_name_with_an_unused_stdlib_module_is_ordinary_source(tmp_path, name):
    assert name not in _PYTEST_IMPORTED_STDLIB and name in sys.stdlib_module_names
    res = run(scenario(tmp_path, edit=changed({f"{name}.py": "def helper():\n    return 1\n"})))
    assert not any(r.startswith(H) for r in res.reasons), (name, res.verdict, res.reasons)
    assert res.total_mutants > 0, (name, res)  # analysed as source (mutants generated); the verdict here is only
    # NO_TEST_TARGETS_SELECTED because the scenario has no test for the new file
    assert not _is_harness_file(f"{name}.py") and not _is_harness_file(f"src/{name}.py")


@pytest.mark.parametrize("path", [
    "pytest.py", "pluggy.py", "_pytest/__init__.py", "src/pytest.py", "test.py",  # pytest itself and the script runner
    "types.py", "code.py", "argparse.py", "inspect.py", "importlib/__init__.py", "unittest/__init__.py",  # really imported
    "os.py", "re.py", "json.py", "subprocess.py", "tempfile.py", "tomllib/__init__.py", "src/hashlib.py", "lib/typing.py",
])
def test_c1_pytest_and_the_stdlib_modules_pytest_imports_are_still_harness(tmp_path, path):
    assert _is_harness_file(path)
    res = run(scenario(tmp_path, edit=changed({path: "x = 1\n"})))
    # a shadowed re/types can even break the baseline run first (BASELINE_FAIL); never a PASS, harness named either way
    assert res.verdict in {"ABSTAIN", "BASELINE_FAIL"} and any(r.startswith(H) and path in r for r in res.reasons), (
        path, res.verdict, res.reasons)


def test_c1_shadowing_pytest_with_a_killer_is_not_a_pass_end_to_end(tmp_path):
    repo = hp.base_repo(tmp_path, "shadow")
    (repo / "billing.py").write_text(hp.WEAK, encoding="utf-8")
    (repo / "types.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    hp.commit(repo)
    res = run(repo)
    # BLOCK too: on an interpreter where the checkout's types.py does not take effect (mise CPython 3.12.13 without a
    # venv: 1/16 mutants killed, observed on 5d96f6e as well) the weak change itself is BLOCKed; never a PASS
    assert res.verdict in {"ABSTAIN", "BASELINE_FAIL", "BLOCK"} and any(r.startswith(H) and "types.py" in r
                                                                        for r in res.reasons), (res.verdict, res.reasons)


# Standard-library names that exist only on another supported Python (3.11-3.14) than some of them: the list is the
# union over versions, so `<= sys.stdlib_module_names` failed on 3.11-3.13 (REVIEW_AGY_FINAL #4, CI runs 3.12).
_ONLY_ON_SOME_SUPPORTED_VERSIONS = frozenset({
    "annotationlib", "compression", "_zstd", "_py_warnings", "_types",  # 3.14
    "_colorize", "_interpreters", "_opcode_metadata", "_pyrepl",  # 3.13+
    "_compression",  # 3.11-3.13 (3.14: compression._common)
    "_sha2",  # 3.12+ (3.11: _sha256 and _sha512)
    "_sha512",  # 3.11 only
})


def test_c1_linux_hashlib_extensions_are_shadowable():
    # `ubuntu-latest` CI run 46261565986 (691d509d1944): Linux toolcache CPython loads these from lib-dynload.
    assert {"_blake2", "_hashlib", "_sha2", "_sha512"} <= _SHADOWABLE_MODULES


def test_c1_the_list_is_a_strict_subset_of_the_stdlib_and_keeps_the_core():
    from nocheat_gate.diff_scope import _PYTEST_THIRD_PARTY
    unknown = _PYTEST_IMPORTED_STDLIB - frozenset(sys.stdlib_module_names) - _ONLY_ON_SOME_SUPPORTED_VERSIONS
    assert not unknown, sorted(unknown)  # every name is stdlib on this Python or a listed other-version name
    assert not _PYTEST_THIRD_PARTY & frozenset(sys.stdlib_module_names)
    assert len(_PYTEST_IMPORTED_STDLIB) < len(sys.stdlib_module_names) * 0.75
    core = {"os", "sys", "re", "types", "code", "inspect", "importlib", "unittest", "argparse", "ast", "tempfile",
            "subprocess", "json", "typing", "collections", "functools", "pathlib", "traceback", "warnings", "doctest",
            "pdb", "logging", "threading", "shutil", "tokenize", "tomllib", "dataclasses", "enum", "contextlib"}
    assert core <= _PYTEST_IMPORTED_STDLIB, sorted(core - _PYTEST_IMPORTED_STDLIB)
    assert {"pytest", "_pytest", "pluggy"} <= _SHADOWABLE_MODULES and "test" not in _SHADOWABLE_MODULES

