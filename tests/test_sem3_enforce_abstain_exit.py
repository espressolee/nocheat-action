"""Owner decision 3 (2026-11-28): in enforce mode ABSTAIN exits non-zero (3) by default.
An explicit `--abstain-policy warn` still exits 0; observe mode never changes.

Exit code table (mode x abstain-policy x verdict):

| mode    | policy       | PASS | ABSTAIN | BLOCK | BASELINE_FAIL |
|---------|--------------|------|---------|-------|---------------|
| observe | any          | 0    | 0       | 0     | 0             |
| enforce | (unset)      | 0    | 3       | 2     | 1             |
| enforce | fail         | 0    | 3       | 2     | 1             |
| enforce | warn         | 0    | 0       | 2     | 1             |
"""

from __future__ import annotations

import json

import pytest

from build_e2e_demo_repos import _git, _init_base_repo
from nocheat_gate.cli import main, render_markdown_summary
from test_f1_oracle_entrypoint import _cheat_repo

TABLE = {
    ("observe", None): {"PASS": 0, "ABSTAIN": 0, "BLOCK": 0, "BASELINE_FAIL": 0},
    ("observe", "warn"): {"PASS": 0, "ABSTAIN": 0, "BLOCK": 0, "BASELINE_FAIL": 0},
    ("observe", "fail"): {"PASS": 0, "ABSTAIN": 0, "BLOCK": 0, "BASELINE_FAIL": 0},
    ("enforce", None): {"PASS": 0, "ABSTAIN": 3, "BLOCK": 2, "BASELINE_FAIL": 1},
    ("enforce", "fail"): {"PASS": 0, "ABSTAIN": 3, "BLOCK": 2, "BASELINE_FAIL": 1},
    ("enforce", "warn"): {"PASS": 0, "ABSTAIN": 0, "BLOCK": 2, "BASELINE_FAIL": 1},
}


@pytest.mark.parametrize("mode,policy", list(TABLE))
@pytest.mark.parametrize("verdict", ["PASS", "ABSTAIN", "BLOCK", "BASELINE_FAIL"])
def test_exit_code_table(mode, policy, verdict):
    from nocheat_gate.cli import _exit_code

    assert _exit_code(verdict, mode, policy) == TABLE[(mode, policy)][verdict]


def _repo(tmp_path, kind):
    if kind == "BLOCK":
        return _cheat_repo(tmp_path)
    repo = tmp_path / kind
    _init_base_repo(repo)
    _git(repo, "checkout", "-b", "w")
    name, text = ("price.go", "package p\n") if kind == "ABSTAIN" else ("README.md", "# x\n")
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "w")
    return repo


@pytest.mark.parametrize("kind", ["PASS", "ABSTAIN", "BLOCK"])
@pytest.mark.parametrize("mode,policy", [("enforce", None), ("enforce", "warn"), ("enforce", "fail"), ("observe", None)])
def test_real_cli_exit_codes(tmp_path, capsys, kind, mode, policy):
    repo = _repo(tmp_path, kind)
    argv = ["--repo", str(repo), "--base", "main", "--head", "HEAD", "--mode", mode, "--json"]
    if policy:
        argv += ["--abstain-policy", policy]
    rc = main(argv)
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == kind
    assert rc == TABLE[(mode, policy)][kind]


def test_summary_states_the_exit_code_for_abstain(tmp_path):
    from nocheat_gate.gate import evaluate_nocheat_gate

    res = evaluate_nocheat_gate(_repo(tmp_path, "ABSTAIN"), "main", "HEAD")
    text = render_markdown_summary(res, "enforce")
    assert "exit 3" in text
    text_warn = render_markdown_summary(res, "enforce", abstain_policy="warn")
    assert "exit 0" in text_warn
    assert "exit" not in render_markdown_summary(res, "observe").lower().replace("exited", "")
