"""Owner decision 4 (method, 2026-11-28): copy node_modules once per gate run and let the baseline, probe and
mutant snapshots share that one copy; refuse links that leave the copy.

Known limit (pinned below): snapshots of one run share the copy, so a write by one mutant's tests is visible
to the next mutant's tests. The host and other runs are not affected."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from nocheat_gate import runner
from nocheat_gate.runner import WorkspaceMountError, prepare_ts_js_workspace, temporary_snapshot


def _host(tmp_path: Path, with_library=False) -> Path:
    host = tmp_path / "ws" / "host"
    nm = host / "node_modules"
    (nm / ".bin").mkdir(parents=True)
    (nm / "pkg").mkdir()
    (nm / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (nm / ".bin" / "vitest").write_text("#!/bin/sh\n", encoding="utf-8")
    os.symlink("../pkg/index.js", nm / ".bin" / "rel-link")
    if with_library:
        sub = host / "library" / "node_modules" / ".bin"
        sub.mkdir(parents=True)
        (sub / "vitest").write_text("x\n", encoding="utf-8")
    return host


def _wt(tmp_path: Path, name="run", library=False) -> Path:
    wt = tmp_path / name
    wt.mkdir()
    if library:
        (wt / "library").mkdir()
    (wt / "src.txt").write_text("source\n", encoding="utf-8")
    return wt


# ---- one copy per run ------------------------------------------------------------------------------------------------

def test_many_snapshots_make_exactly_one_node_modules_copy(tmp_path):
    host, wt = _host(tmp_path), _wt(tmp_path)
    before = runner.NODE_MODULES_COPIES
    prepare_ts_js_workspace(host, wt)
    for _ in range(25):  # baseline + probe + up to 24 mutants
        with temporary_snapshot(wt):
            pass
    assert runner.NODE_MODULES_COPIES - before == 1


def test_copy_count_is_one_per_mount_point(tmp_path):
    host, wt = _host(tmp_path, with_library=True), _wt(tmp_path, library=True)
    before = runner.NODE_MODULES_COPIES
    prepare_ts_js_workspace(host, wt, ("library/src/a.ts",))
    for _ in range(10):
        with temporary_snapshot(wt):
            pass
    assert runner.NODE_MODULES_COPIES - before == 2  # root + library/node_modules, nothing per snapshot


def test_snapshot_does_not_copy_node_modules_files(tmp_path, monkeypatch):
    host, wt = _host(tmp_path), _wt(tmp_path)
    prepare_ts_js_workspace(host, wt)
    seen: list[list[str]] = []
    real_run = subprocess.run

    def spy(cmd, *a, **k):
        seen.append([str(c) for c in cmd])
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(runner.subprocess, "run", spy)
    with temporary_snapshot(wt):
        pass
    assert not any(Path(part).name == "node_modules" for cmd in seen for part in cmd), seen


def test_snapshot_links_to_the_runs_copy_and_keeps_the_rest_of_the_tree(tmp_path):
    host, wt = _host(tmp_path), _wt(tmp_path)
    prepare_ts_js_workspace(host, wt)
    with temporary_snapshot(wt) as snap:
        assert (snap / "src.txt").read_text(encoding="utf-8") == "source\n"
        assert (snap / "node_modules").is_symlink()
        assert os.path.realpath(snap / "node_modules") == os.path.realpath(wt / "node_modules")
        assert (snap / "node_modules" / ".bin" / "vitest").exists()
        assert (snap / "node_modules" / ".bin" / "rel-link").resolve().name == "index.js"


def test_package_local_mount_is_linked_in_snapshots_too(tmp_path):
    host, wt = _host(tmp_path, with_library=True), _wt(tmp_path, library=True)
    prepare_ts_js_workspace(host, wt, ("library/src/a.ts",))
    with temporary_snapshot(wt) as snap:
        assert (snap / "library" / "node_modules").is_symlink()
        assert (snap / "library" / "node_modules" / ".bin" / "vitest").exists()


def test_host_is_untouched_by_writes_through_any_snapshot(tmp_path):
    host, wt = _host(tmp_path), _wt(tmp_path)
    prepare_ts_js_workspace(host, wt)
    with temporary_snapshot(wt) as snap:
        (snap / "node_modules" / ".vite-cache").write_text("x", encoding="utf-8")
        with open(snap / "node_modules" / "pkg" / "index.js", "a", encoding="utf-8") as f:
            f.write("// edited\n")
    assert not (host / "node_modules" / ".vite-cache").exists()
    assert (host / "node_modules" / "pkg" / "index.js").read_text(encoding="utf-8") == "module.exports = 1;\n"


def test_known_limit_snapshots_of_one_run_share_the_copy(tmp_path):
    """Pinned limitation, documented in README/CHANGELOG/docstring: a write by one mutant's tests is visible to the next."""
    host, wt = _host(tmp_path), _wt(tmp_path)
    prepare_ts_js_workspace(host, wt)
    with temporary_snapshot(wt) as s1:
        (s1 / "node_modules" / ".cache-marker").write_text("m1", encoding="utf-8")
    with temporary_snapshot(wt) as s2:
        assert (s2 / "node_modules" / ".cache-marker").exists()
    assert not (host / "node_modules" / ".cache-marker").exists()


def test_two_runs_do_not_share_copies(tmp_path):
    host = _host(tmp_path)
    wt1, wt2 = _wt(tmp_path, "run1"), _wt(tmp_path, "run2")
    prepare_ts_js_workspace(host, wt1)
    prepare_ts_js_workspace(host, wt2)
    with temporary_snapshot(wt1) as s1:
        (s1 / "node_modules" / "marker").write_text("x", encoding="utf-8")
    with temporary_snapshot(wt2) as s2:
        assert not (s2 / "node_modules" / "marker").exists()


def test_snapshot_of_a_worktree_without_mounts_is_a_plain_copy(tmp_path):
    wt = _wt(tmp_path)
    (wt / "sub").mkdir()
    (wt / "sub" / "f.txt").write_text("x\n", encoding="utf-8")
    with temporary_snapshot(wt) as snap:
        assert (snap / "sub" / "f.txt").read_text(encoding="utf-8") == "x\n"


# ---- links that leave the copy are refused ---------------------------------------------------------------------------------

def _refused(tmp_path, link_setup, match):
    host, wt = _host(tmp_path), _wt(tmp_path)
    link_setup(host / "node_modules")
    with pytest.raises(WorkspaceMountError, match=match):
        prepare_ts_js_workspace(host, wt)
    assert not (wt / "node_modules").exists() and not (wt / "node_modules").is_symlink()


def test_absolute_link_to_outside_is_refused_and_named(tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    _refused(tmp_path, lambda nm: os.symlink(outside, nm / "pkg" / "abs"), r"pkg/abs.*elsewhere")


def test_absolute_link_into_the_host_node_modules_is_refused(tmp_path):
    _refused(tmp_path, lambda nm: os.symlink(nm / "pkg", nm / "self-abs"), r"self-abs")


def test_relative_link_that_climbs_out_of_the_run_is_refused(tmp_path):
    _refused(tmp_path, lambda nm: os.symlink("../../../../../../../../../tmp", nm / "pkg" / "climb"), r"pkg/climb")


def test_relative_link_to_a_workspace_package_inside_the_run_is_allowed(tmp_path):
    host, wt = _host(tmp_path), _wt(tmp_path)
    os.symlink("../../packages/app", host / "node_modules" / "pkg" / "workspace-app")  # resolves inside the run
    prepare_ts_js_workspace(host, wt)
    assert (wt / "node_modules" / "pkg" / "workspace-app").is_symlink()


def test_pr_committed_node_modules_symlinks_are_refused_at_every_visited_level(tmp_path):
    host, wt = _host(tmp_path, with_library=True), _wt(tmp_path, library=True)
    os.symlink(tmp_path, wt / "library" / "node_modules")
    with pytest.raises(WorkspaceMountError, match=r"library/node_modules"):
        prepare_ts_js_workspace(host, wt, ("library/src/a.ts",))


def test_pr_committed_node_modules_symlink_in_an_unvisited_directory_is_refused(tmp_path):
    host, wt = _host(tmp_path), _wt(tmp_path)
    (wt / "deep" / "er").mkdir(parents=True)
    os.symlink(tmp_path, wt / "deep" / "er" / "node_modules")
    with pytest.raises(WorkspaceMountError, match=r"deep/er/node_modules"):
        prepare_ts_js_workspace(host, wt)


# ---- the gate turns a refused workspace into ABSTAIN with the link in the reason ------------------------------------------------

def test_gate_abstains_with_the_link_path_when_the_workspace_is_refused(tmp_path, monkeypatch):
    from build_e2e_demo_repos import _git, _init_base_repo
    from nocheat_gate import gate as gate_module
    from nocheat_gate.adapters.base import LanguageAnalysisResult, OracleRegistry
    from nocheat_gate.adapters.python_oracle import PythonLanguageOracle

    class FakeTs:
        language = "ts_js"
        supported_extensions = (".ts",)

        def matches_path(self, p):
            return p.endswith(".ts")

        def analyze_diff(self, *a):
            return LanguageAnalysisResult(language="ts_js")

    def refuse(*a, **k):
        raise WorkspaceMountError("NODE_MODULES_LINK_OUTSIDE_COPY: node_modules/pkg/abs -> /somewhere")

    monkeypatch.setattr(gate_module, "prepare_ts_js_workspace", refuse)
    repo = tmp_path / "r"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "w")
    (repo / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "ts")
    reg = OracleRegistry((PythonLanguageOracle(), FakeTs()))
    res = gate_module.evaluate_nocheat_gate(repo, "main", "HEAD", oracle_registry=reg)
    assert res.verdict == "ABSTAIN"
    assert any("NODE_MODULES_LINK_OUTSIDE_COPY" in r and "pkg/abs" in r for r in res.reasons), res.reasons
