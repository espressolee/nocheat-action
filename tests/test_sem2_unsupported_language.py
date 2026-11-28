"""Owner decision 2 (2026-11-28): a change to source in a language no oracle checks is ABSTAIN
(`UNSUPPORTED_LANGUAGE_SOURCE_CHANGES`), while changes with nothing to execute (docs, config,
empty diff) keep PASS `NO_EXECUTABLE_SOURCE_CHANGES`."""

from __future__ import annotations

from pathlib import Path

import pytest

from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo

PREFIX = "UNSUPPORTED_LANGUAGE_SOURCE_CHANGES"


def _commit(repo: Path, files: dict[str, str], branch: str = "work") -> Path:
    _git(repo, "checkout", "-b", branch)
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "change")
    return repo


def _base(tmp_path: Path, name: str = "r") -> Path:
    repo = tmp_path / name
    _init_base_repo(repo)
    return repo


@pytest.mark.parametrize("path", ["price.go", "src/lib.rs", "App.java", "x/y/util.rb", "core.cpp", "Main.kt"])
def test_unsupported_language_only_change_abstains_and_names_the_file(tmp_path, path):
    repo = _commit(_base(tmp_path), {path: "// changed\n"})
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN", (res.verdict, res.reasons)
    assert any(r.startswith(PREFIX) and path in r for r in res.reasons), res.reasons


def test_unsupported_change_next_to_clean_python_still_abstains(tmp_path):
    repo = _commit(_base(tmp_path), {
        "price.go": "package p\n",
        "billing.py": (
            "def charge(units: int, premium: bool) -> int:\n"
            "    if units < 0:\n"
            "        raise ValueError('units must be non-negative')\n"
            "    rate = 2 if premium else 3\n"
            "    return units * rate  # same logic\n"
        ),
    })
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "ABSTAIN", (res.verdict, res.reasons)
    assert any(r.startswith(PREFIX) for r in res.reasons)


def test_unsupported_change_never_hides_a_python_block(tmp_path):
    repo = _cheat_repo(tmp_path)
    (repo / "price.go").write_text("package p\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "go too")
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.verdict == "BLOCK"
    assert any(r.startswith(PREFIX) for r in res.reasons)


@pytest.mark.parametrize("files", [
    {"README.md": "# changed\n"},
    {"docs/guide.rst": "text\n"},
    {"logo.png": "not really a png\n"},
])
def test_docs_and_media_only_changes_still_pass(tmp_path, files):
    # Config-like files (yaml, json, toml, txt) no longer pass: see test_sem2b_known_nonsource_allowlist.py.
    repo = _commit(_base(tmp_path), files)
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert (res.verdict, res.reasons) == ("PASS", ("NO_EXECUTABLE_SOURCE_CHANGES",))


def test_empty_diff_still_passes(tmp_path):
    repo = _base(tmp_path)
    res = evaluate_nocheat_gate(repo, "main", "main")
    assert (res.verdict, res.reasons) == ("PASS", ("NO_EXECUTABLE_SOURCE_CHANGES",))


def test_excluded_unsupported_path_is_not_counted(tmp_path):
    repo = _commit(_base(tmp_path), {"vendor/lib.go": "package v\n"})
    res = evaluate_nocheat_gate(repo, "main", "HEAD", exclude_paths=("vendor/**",))
    assert res.verdict == "PASS"


def test_unsupported_source_under_fixture_dirs_now_counts(tmp_path):
    """Replaces the earlier top-level exemption: unknown is ABSTAIN, fixtures included."""
    repo = _commit(_base(tmp_path), {"testdata/sample.go": "package v\n"})
    assert evaluate_nocheat_gate(repo, "main", "HEAD").verdict == "ABSTAIN"


def test_deleted_unsupported_source_counts(tmp_path):
    base = _base(tmp_path)
    (base / "old.go").write_text("package p\n", encoding="utf-8")
    _git(base, "add", ".")
    _git(base, "commit", "-m", "add go")
    _git(base, "checkout", "-b", "del")
    _git(base, "rm", "old.go")
    _git(base, "commit", "-m", "rm go")
    res = evaluate_nocheat_gate(base, "main", "HEAD")
    assert res.verdict == "ABSTAIN" and any(r.startswith(PREFIX) and "old.go" in r for r in res.reasons)
