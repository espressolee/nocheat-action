"""Owner decision (2026-11-28): unknown is ABSTAIN. A changed path that is neither a supported source
nor a known non-source makes the verdict ABSTAIN (reasons name the files); a BLOCK stays BLOCK.
The known non-source list can be extended by a repository config that is read from the BASE commit;
a PR that touches that config ABSTAINs, so a PR cannot declare its own change non-source."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.gate import evaluate_nocheat_gate
from test_f1_oracle_entrypoint import _cheat_repo

CFG = ".nocheat-config.json"
UNREC = "UNRECOGNIZED_CHANGED_FILES"
LANG = "UNSUPPORTED_LANGUAGE_SOURCE_CHANGES"


def _write(repo: Path, name: str, data) -> None:
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def scenario(tmp_path: Path, base_files: dict | None = None, edit=None, name="r") -> Path:
    repo = tmp_path / name
    _init_base_repo(repo)
    if base_files:
        for n, d in base_files.items():
            _write(repo, n, d)
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "base files")
    _git(repo, "checkout", "-b", "work")
    edit(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "change")
    return repo


def changed(files: dict):
    def edit(repo: Path):
        for n, d in files.items():
            _write(repo, n, d)
    return edit


def run(repo: Path):
    return evaluate_nocheat_gate(repo, "main", "HEAD")


def reasons_text(res) -> str:
    return " | ".join(res.reasons)


# ---- default known non-source list: narrow and documented ---------------------------------------------------

@pytest.mark.parametrize("path", [
    "README.md", "docs/guide.rst", "LICENSE", "LICENSE.txt", "NOTICE", "CHANGELOG.md", "AUTHORS",
    "docs/img/logo.png", "diagram.SVG", "docs/Spec.PDF", "NOTES.MD",
])
def test_default_known_non_source_paths_still_pass(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "x\n"})))
    assert (res.verdict, res.reasons) == ("PASS", ("NO_EXECUTABLE_SOURCE_CHANGES",)), (path, res.reasons)


@pytest.mark.parametrize("path", [
    # Kind 1 (cannot judge). Build/config/workflow/lock/json/yaml files moved to "noted only" on 2026-11-28
    # (see test_unjudged_split.py): .github/workflows/*, package.json, pyproject.toml, Makefile, Dockerfile,
    # lock files, generic .json/.yaml.
    "run.sh", "requirements.txt",
    "notes.txt", "data.csv", "build.log", "paper.tex", "types.d.ts", "stub.pyi", "setup.cfg", ".gitattributes",
    "app.vue", "query.sql", "mod.pyx", "tool", "libx.so", "x.wasm", "Y.SQL",
])
def test_everything_else_abstains_and_names_the_file(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: b"\x00\x01data\n" if path.endswith(("so", "wasm")) else "x\n"})))
    assert res.verdict == "ABSTAIN", (path, res.verdict, res.reasons)
    assert path in reasons_text(res), (path, res.reasons)


# ---- paths the review raised -----------------------------------------------------------------------------------

def test_extensionless_file_abstains(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"bin/tool": "#!/bin/sh\necho hi\n"})))
    assert res.verdict == "ABSTAIN" and "bin/tool" in reasons_text(res)


def test_binary_file_abstains(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"lib/native.so": bytes(range(256))})))
    assert res.verdict == "ABSTAIN" and "lib/native.so" in reasons_text(res)


def test_uppercase_unsupported_language_extension_abstains(tmp_path):
    res = run(scenario(tmp_path, edit=changed({"Price.GO": "package p\n"})))
    assert res.verdict == "ABSTAIN" and "Price.GO" in reasons_text(res)


def test_submodule_pointer_abstains(tmp_path):
    def edit(repo):
        inner = repo / "vendor" / "lib"
        inner.mkdir(parents=True)
        _git(inner, "init", "-b", "main")
        _git(inner, "config", "user.name", "Dev")
        _git(inner, "config", "user.email", "dev@example.com")
        (inner / "a.txt").write_text("a\n", encoding="utf-8")
        _git(inner, "add", ".")
        _git(inner, "commit", "-m", "inner")  # the outer `git add -A` records this as a 160000 gitlink
    res = run(scenario(tmp_path, edit=edit))
    assert res.verdict == "ABSTAIN" and "vendor/lib" in reasons_text(res)


def test_symlink_with_a_doc_name_abstains(tmp_path):
    def edit(repo):
        (repo / "docs").mkdir()
        os.symlink("../billing.py", repo / "docs" / "guide.md")
    res = run(scenario(tmp_path, edit=edit))
    assert res.verdict == "ABSTAIN" and "docs/guide.md" in reasons_text(res)


def test_symlink_with_a_source_name_abstains(tmp_path):
    def edit(repo):
        os.symlink("billing.py", repo / "alias.py")
    res = run(scenario(tmp_path, edit=edit))
    assert res.verdict == "ABSTAIN" and "alias.py" in reasons_text(res)


def test_rename_to_unknown_extension_abstains(tmp_path):
    def edit(repo):
        _git(repo, "mv", "old.txt", "new.vue")
    res = run(scenario(tmp_path, {"old.txt": "same content here\n" * 5}, edit))
    assert res.verdict == "ABSTAIN" and "new.vue" in reasons_text(res)


def test_rename_from_unknown_extension_to_doc_abstains_on_the_old_path(tmp_path):
    def edit(repo):
        _git(repo, "mv", "old.sql", "old.md")
    res = run(scenario(tmp_path, {"old.sql": "select 1;\n" * 5}, edit))
    assert res.verdict == "ABSTAIN" and "old.sql" in reasons_text(res)


def test_rename_between_known_non_source_names_passes(tmp_path):
    def edit(repo):
        _git(repo, "mv", "a.md", "b.md")
    res = run(scenario(tmp_path, {"a.md": "doc text\n" * 5}, edit))
    assert res.verdict == "PASS"


@pytest.mark.parametrize("victim, verdict", [("Makefile", "PASS"), ("old.md", "PASS"), ("legacy.vue", "ABSTAIN")])
def test_delete_only(tmp_path, victim, verdict):
    def edit(repo):
        _git(repo, "rm", victim)
    res = run(scenario(tmp_path, {victim: "x\n"}, edit))
    assert res.verdict == verdict, res.reasons
    if verdict == "ABSTAIN":
        assert victim in reasons_text(res)


@pytest.mark.parametrize("victim, verdict", [("tool", "ABSTAIN"), ("README.md", "PASS")])
def test_mode_only_change(tmp_path, victim, verdict):
    def edit(repo):
        os.chmod(repo / victim, os.stat(repo / victim).st_mode | stat.S_IXUSR)
    res = run(scenario(tmp_path, {victim: "#!/bin/sh\n" if victim == "tool" else "# t\n"}, edit))
    assert res.verdict == verdict, res.reasons


@pytest.mark.parametrize("path", [
    "src/fixtures/x.go", "pkg/testdata/x.go", "fixtures/real.py", "testdata/a.vue",
    "src/fixtures/data.csv", "tests/fixtures/sample.txt",
])
def test_fixture_and_testdata_dirs_are_not_exempt(tmp_path, path):
    res = run(scenario(tmp_path, edit=changed({path: "x\n"})))
    assert res.verdict == "ABSTAIN" and path in reasons_text(res), (path, res.verdict, res.reasons)


def test_json_golden_data_under_testdata_is_noted_not_abstained(tmp_path):
    """Generic .json is kind 2 now: PASS, named in unjudged_files (owner decision, 2026-11-28)."""
    res = run(scenario(tmp_path, edit=changed({"pkg/testdata/golden.json": "{}\n"})))
    assert res.verdict == "PASS" and res.unjudged_files == ("pkg/testdata/golden.json",)


def test_only_a_fixture_directory_doc_passes(tmp_path):
    assert run(scenario(tmp_path, edit=changed({"src/fixtures/README.md": "doc\n"}))).verdict == "PASS"


# ---- mixed diffs: BLOCK stays BLOCK, names are never swallowed -----------------------------------------------------

def test_block_with_an_unrecognized_file_stays_block_and_names_it(tmp_path):
    repo = _cheat_repo(tmp_path)
    _write(repo, "web/app.vue", "<template/>\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "vue too")
    res = run(repo)
    assert res.verdict == "BLOCK" and "web/app.vue" in reasons_text(res)


def test_clean_python_plus_unrecognized_file_abstains_and_names_it(tmp_path):
    clean = (
        "def charge(units: int, premium: bool) -> int:\n"
        "    if units < 0:\n"
        "        raise ValueError('units must be non-negative')\n"
        "    rate = 2 if premium else 3\n"
        "    return units * rate  # same logic\n"
    )
    res = run(scenario(tmp_path, edit=changed({"billing.py": clean, "schema.sql": "select 1;\n"})))
    assert res.verdict == "ABSTAIN" and "schema.sql" in reasons_text(res)


def test_many_files_are_summarised_with_a_total(tmp_path):
    res = run(scenario(tmp_path, edit=changed({f"gen/f{i}.vue": "x\n" for i in range(9)})))
    text = reasons_text(res)
    assert res.verdict == "ABSTAIN" and "9 files" in text and "+4 more" in text and "gen/f0.vue" in text


# ---- repository config: extends the list, read from the BASE commit ---------------------------------------------------

BASE_CFG = json.dumps({"non_source_paths": ["**/*.log", "*.tex", "docs/tex/**"]})


def test_base_config_extends_the_non_source_list(tmp_path):
    res = run(scenario(tmp_path, {CFG: BASE_CFG}, changed({"build.log": "l\n", "paper.tex": "t\n", "docs/tex/a.bib": "b\n"})))
    assert (res.verdict, res.reasons) == ("PASS", ("NO_EXECUTABLE_SOURCE_CHANGES",))


def test_base_config_does_not_exempt_other_files(tmp_path):
    res = run(scenario(tmp_path, {CFG: BASE_CFG}, changed({"build.log": "l\n", "run.sh": "x\n"})))
    assert res.verdict == "ABSTAIN" and "run.sh" in reasons_text(res) and "build.log" not in reasons_text(res)


def test_pr_cannot_exempt_its_own_change_by_editing_the_config(tmp_path):
    new_cfg = json.dumps({"non_source_paths": ["**/*.log", "*.sh"]})
    res = run(scenario(tmp_path, {CFG: BASE_CFG}, changed({CFG: new_cfg, "run.sh": "echo owned\n"})))
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons), res.reasons
    assert "run.sh" in reasons_text(res)  # still judged by the base config


def test_pr_that_adds_the_config_abstains_and_gets_no_exemption(tmp_path):
    cfg = json.dumps({"non_source_paths": ["**/*.log"]})
    res = run(scenario(tmp_path, edit=changed({CFG: cfg, "build.log": "l\n"})))
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons)
    assert "build.log" in reasons_text(res)


def test_pr_that_only_edits_the_config_abstains(tmp_path):
    res = run(scenario(tmp_path, {CFG: BASE_CFG}, changed({CFG: json.dumps({"non_source_paths": []})})))
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons)


def test_pr_that_deletes_the_config_abstains(tmp_path):
    def edit(repo):
        _git(repo, "rm", CFG)
    res = run(scenario(tmp_path, {CFG: BASE_CFG}, edit))
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons)


def test_config_change_on_top_of_a_block_stays_block(tmp_path):
    repo = _cheat_repo(tmp_path)
    _write(repo, CFG, json.dumps({"non_source_paths": ["*.sh"]}))
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "cfg")
    res = run(repo)
    assert res.verdict == "BLOCK"
    assert any(r.startswith("NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW") for r in res.reasons)


@pytest.mark.parametrize("bad", ["{not json", "[]", '{"non_source_paths": "x"}', '{"non_source_paths": [1]}', '{"non_source_paths": [""]}'])
def test_invalid_base_config_abstains_with_a_reason_and_grants_nothing(tmp_path, bad):
    res = run(scenario(tmp_path, {CFG: bad}, changed({"build.log": "l\n"})))
    assert res.verdict == "ABSTAIN"
    assert any(r.startswith("NONSOURCE_CONFIG_INVALID") for r in res.reasons), res.reasons
    assert "build.log" in reasons_text(res)


def test_config_file_itself_is_not_a_known_non_source(tmp_path):
    res = run(scenario(tmp_path, edit=changed({CFG: json.dumps({"non_source_paths": ["*"]})})))
    assert res.verdict == "ABSTAIN"


def test_console_and_summary_show_the_files_and_the_config_hint(tmp_path, capsys):
    from nocheat_gate.cli import main, render_markdown_summary

    repo = scenario(tmp_path, edit=changed({"out/build.log": "l\n"}))
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce"])
    out = capsys.readouterr().out
    assert rc == 3
    assert "UNRECOGNIZED_CHANGED_FILES" in out and "out/build.log" in out and "non_source_paths" in out
    assert "out/build.log" in render_markdown_summary(run(repo), "enforce")
