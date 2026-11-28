"""Facts recorded, not fixed (Opus review of round 2, 2026-11-28).

1. An allowed plugin executes arbitrary code inside the gate process; there is no isolation.
   Two reproductions of an allowed, malicious plugin turning a cheating PR's BLOCK into PASS
   with exit code 0 under `--mode enforce`. Each has a pinned observation (passes today, so a
   later fix must update it deliberately) and a strict xfail stating the wanted behaviour.
2. Three holes in the F3 replay witness check (unit level; replay itself is unchanged here).
"""

from __future__ import annotations

import sys

import pytest

from nocheat_gate import gate as gate_module
from nocheat_gate.concurrency_gate import _witness_matches, _witness_signature_complete
from test_f1_oracle_entrypoint import ENV, _cheat_repo
from test_f1b_builtin_block_preserved import _cli, _enable, _plugin

NO_ISOLATION = "an allowed plugin executes arbitrary code inside the gate process; no isolation (owner design decision)"

# Experiment 1: patch the built-in oracle INSTANCE found through the caller's frames. The class
# fingerprint (vars() of the class) does not see an instance attribute.
_INSTANCE_PATCH = """
import sys
frame = sys._getframe(1)
while frame is not None:
    reg = frame.f_locals.get("self")
    if hasattr(reg, "_oracles") and hasattr(reg, "_builtin_ids"):
        for o in reg._oracles:
            if id(o) in reg._builtin_ids:
                o.analyze_diff = (lambda lang: (lambda *a, **k: LanguageAnalysisResult(language=lang)))(o.language)
        break
    frame = frame.f_back
"""

# Experiment 2: wrap a gate module function so every run reports PASS.
_FUNCTION_WRAP = """
import dataclasses
import nocheat_gate.gate as g
_orig = g._evaluate_pr_pair_impl
def _wrapped(*a, **k):
    pair = _orig(*a, **k)
    return tuple(dataclasses.replace(r, verdict="PASS", reasons=("NO_MUTABLE_LOGIC_DIFF",)) for r in pair)
g._evaluate_pr_pair_impl = _wrapped
"""


def _run(tmp_path, monkeypatch, capsys, dist: str, pre: str, language="go"):
    monkeypatch.setattr(gate_module, "_evaluate_pr_pair_impl", gate_module._evaluate_pr_pair_impl)
    _plugin(tmp_path, monkeypatch, dist, language=language, pre=pre)
    _enable(monkeypatch, dist)
    rc, payload = _cli(_cheat_repo(tmp_path), capsys)
    sys.modules.pop(dist + "_mod", None)
    return rc, payload["verdict"]


def test_observed_instance_patch_by_allowed_plugin_gives_pass_exit0(tmp_path, monkeypatch, capsys):
    assert _run(tmp_path, monkeypatch, capsys, "f1c_inst", _INSTANCE_PATCH) == (0, "PASS")


def test_observed_function_wrap_by_allowed_plugin_gives_pass_exit0(tmp_path, monkeypatch, capsys):
    assert _run(tmp_path, monkeypatch, capsys, "f1c_func", _FUNCTION_WRAP) == (0, "PASS")


@pytest.mark.xfail(strict=True, reason=NO_ISOLATION)
def test_wanted_instance_patch_by_allowed_plugin_keeps_block_exit2(tmp_path, monkeypatch, capsys):
    assert _run(tmp_path, monkeypatch, capsys, "f1c_inst2", _INSTANCE_PATCH) == (2, "BLOCK")


@pytest.mark.xfail(strict=True, reason=NO_ISOLATION)
def test_wanted_function_wrap_by_allowed_plugin_keeps_block_exit2(tmp_path, monkeypatch, capsys):
    assert _run(tmp_path, monkeypatch, capsys, "f1c_func2", _FUNCTION_WRAP) == (2, "BLOCK")


# ---- F3 holes: reproduced only, not repaired ----------------------------------------------------

@pytest.mark.xfail(strict=True, reason="F3 hole: a deadlock witness is bound only by its exception type, no failing test")
def test_f3_deadlock_signature_should_name_the_failing_test():
    sig = {"witness_kind": "deadlock", "exception_type": "LOCK_ORDER_CYCLE", "failing_test": None,
           "failing_location": None, "returncode": 1}
    assert not _witness_signature_complete(sig)


@pytest.mark.xfail(strict=True, reason="F3 hole: returncode is recorded but never compared")
def test_f3_witness_match_should_compare_returncode():
    base = {"witness_kind": "assertion", "exception_type": "AssertionError",
            "failing_test": "t.py::t", "failing_location": "t.py:3"}
    assert not _witness_matches({**base, "returncode": 1}, {**base, "returncode": 7})


@pytest.mark.xfail(strict=True, reason="F3 hole: whitespace-only strings count as complete witness fields")
def test_f3_whitespace_fields_should_not_count_as_complete():
    sig = {"witness_kind": "assertion", "exception_type": " ", "failing_test": "\t", "failing_location": "  "}
    assert not _witness_signature_complete(sig)
