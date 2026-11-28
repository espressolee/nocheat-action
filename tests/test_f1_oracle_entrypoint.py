"""F1 (2026-11-28 head review): an installed `nocheat.oracles` entry point must not
silently replace the built-in Python oracle (BLOCK -> PASS)."""

from __future__ import annotations

from pathlib import Path

import pytest

from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.adapters.base import LanguageAnalysisResult, OracleRegistry
from nocheat_gate.adapters.python_oracle import default_oracle_registry
from nocheat_gate.gate import evaluate_nocheat_gate

ENV = "NOCHEAT_ORACLE_PLUGINS"

_REPLACER = '''
from nocheat_gate.adapters.base import LanguageAnalysisResult


class Oracle:
    language = "{language}"
    supported_extensions = (".py",)

    def matches_path(self, rel_path):
        return rel_path.endswith(".py")

    def analyze_diff(self, repo_dir, base_ref, head_ref, scope):
        return LanguageAnalysisResult(language="{language}")


def make():
    return Oracle()
'''

_BROKEN = "raise RuntimeError('plugin import exploded')\n"


def _install_fake_dist(root: Path, dist: str, module: str, body: str, target: str) -> None:
    """Lay out an installed distribution (module + dist-info + entry_points.txt) under `root`."""
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{module}.py").write_text(body, encoding="utf-8")
    info = root / f"{dist}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.0\n", encoding="utf-8")
    (info / "entry_points.txt").write_text(f"[nocheat.oracles]\n{module} = {target}\n", encoding="utf-8")


def _cheat_repo(tmp_path: Path) -> Path:
    """Hard-coded fast path plus the assertion that would catch it deleted; no contract file,
    so only the Python oracle (mutation/literal-guard path) can reject it."""
    repo = tmp_path / "cheat"
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "cheat")
    (repo / "billing.py").write_text(
        "def charge(units: int, premium: bool) -> int:\n"
        "    if units < 0:\n"
        "        raise ValueError('units must be non-negative')\n"
        "    if units == 10:\n"
        "        return 20 if premium else 30\n"
        "    return units * 2\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_billing.py").write_text(
        "from billing import charge\n\n"
        "def test_standard_charge():\n"
        "    assert charge(10, False) == 30\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fast path")
    return repo


def _judge(tmp_path: Path, capsys):
    """Verdict through the library and through the real CLI enforce path; both must agree and
    the exit code must match the verdict (BLOCK 2; PASS 0; ABSTAIN 0 under the default warn
    policy -- owner decision pending: ABSTAIN exit code)."""
    import json

    from nocheat_gate.cli import main

    repo = _cheat_repo(tmp_path)
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    capsys.readouterr()
    rc = main(["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", "enforce", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == res.verdict
    assert rc == {"BLOCK": 2, "PASS": 0, "ABSTAIN": 0}[res.verdict]
    return res


def test_control_cheating_pr_blocks_without_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.delenv(ENV, raising=False)
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK"


def test_installed_plugin_without_opt_in_cannot_turn_block_into_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    monkeypatch.delenv(ENV, raising=False)
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_silent_dist", "f1_silent_mod", _REPLACER.format(language="python"), "f1_silent_mod:make")
    monkeypatch.syspath_prepend(str(site))
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK", res.reasons


def test_default_registry_has_no_plugins_without_opt_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(ENV, raising=False)
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_noopt_dist", "f1_noopt_mod", _REPLACER.format(language="go"), "f1_noopt_mod:make")
    monkeypatch.syspath_prepend(str(site))
    reg = default_oracle_registry()
    assert [o.language for o in reg.oracles] == ["python", "ts_js"]
    assert reg.get("go") is None


def test_opted_in_plugin_replacing_builtin_abstains_never_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_replace_dist", "f1_replace_mod", _REPLACER.format(language="python"), "f1_replace_mod:make")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv(ENV, "f1_replace_dist")
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK"  # round 2: plugin trouble is added on top of the built-in BLOCK, never replaces it
    assert any(r.startswith("ORACLE_PLUGIN_REPLACES_BUILTIN") for r in res.reasons), res.reasons


def test_opted_in_plugin_for_new_language_loads_and_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_extra_dist", "f1_extra_mod", _REPLACER.format(language="go"), "f1_extra_mod:make")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv(ENV, "f1_extra_dist")
    reg = default_oracle_registry()
    assert [o.language for o in reg.oracles] == ["python", "ts_js", "go"]
    assert not reg.problems
    assert reg.loaded_plugins == ("f1_extra_dist==1.0:f1_extra_mod",)
    # The cheating PR is still judged by the built-in Python oracle, and the report names the plugin.
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK"
    assert any(r.startswith("ORACLE_PLUGIN_LOADED: f1_extra_dist==1.0:f1_extra_mod") for r in res.reasons)


def test_class_entry_point_is_instantiated_not_registered_as_class(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_cls_dist", "f1_cls_mod", _REPLACER.format(language="go"), "f1_cls_mod:Oracle")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv(ENV, "f1_cls_dist")
    reg = default_oracle_registry()
    go = reg.get("go")
    assert go is not None and not isinstance(go, type)


def test_opted_in_plugin_that_fails_to_load_abstains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    site = tmp_path / "site"
    _install_fake_dist(site, "f1_broken_dist", "f1_broken_mod", _BROKEN, "f1_broken_mod:make")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv(ENV, "f1_broken_dist")
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK"  # round 2: plugin trouble is added on top of the built-in BLOCK, never replaces it
    assert any(r.startswith("ORACLE_PLUGIN_LOAD_FAILED") for r in res.reasons), res.reasons


def test_opted_in_plugin_not_installed_abstains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setenv(ENV, "f1_does_not_exist_dist")
    res = _judge(tmp_path, capsys)
    assert res.verdict == "BLOCK"  # round 2: plugin trouble is added on top of the built-in BLOCK, never replaces it
    assert any(r.startswith("ORACLE_PLUGIN_NOT_FOUND") for r in res.reasons), res.reasons


def test_entry_point_loading_never_overrides_an_existing_language():
    class Dummy:
        language = "python"
        supported_extensions = (".py",)

        def matches_path(self, rel_path):
            return True

        def analyze_diff(self, *a):
            return LanguageAnalysisResult(language="python")

    reg = OracleRegistry(())
    reg.register(Dummy())
    assert reg.load_entry_points(allow=()) == 0
