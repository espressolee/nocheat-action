"""F3 (2026-11-28 head review): replay must not report REPRODUCED from a trace whose witness
signature is missing the fields that identify the failure."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from build_e2e_demo_repos import _git
from nocheat_gate.concurrency_gate import replay_concurrency_trace
from nocheat_gate.gate import evaluate_nocheat_gate


@pytest.fixture(scope="module")
def race_case(tmp_path_factory):
    repo = tmp_path_factory.mktemp("f3") / "race"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "user.email", "dev@example.com")
    (repo / "vault.py").write_text("BALANCE = 100\n", encoding="utf-8")
    (repo / "test_vault.py").write_text(
        "from vault import BALANCE\n\ndef test_init():\n    assert BALANCE == 100\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "race-pr")
    (repo / "vault.py").write_text(
        "import asyncio\n\n"
        "class OrderState:\n"
        "    def __init__(self):\n"
        "        self.ready = False\n"
        "        self.value = 0\n\n"
        "    async def producer(self):\n"
        "        self.ready = True\n"
        "        await asyncio.sleep(0)\n"
        "        self.value = 42\n\n"
        "    async def consumer(self):\n"
        "        await asyncio.sleep(0)\n"
        "        if self.ready:\n"
        "            return self.value\n"
        "        return 0\n",
        encoding="utf-8",
    )
    (repo / "test_vault.py").write_text(
        "import asyncio\n"
        "from vault import OrderState\n\n"
        "def test_order_state():\n"
        "    async def run():\n"
        "        st = OrderState()\n"
        "        _, got = await asyncio.gather(st.producer(), st.consumer())\n"
        "        assert got == 42\n"
        "    asyncio.run(run())\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "race")
    res = evaluate_nocheat_gate(repo, "main", "HEAD")
    assert res.concurrency_trace is not None
    return repo, res.concurrency_trace


def test_genuine_trace_still_reproduces(race_case):
    repo, trace = race_case
    sig = trace["witness_signature"]
    assert sig["witness_kind"] == "assertion"
    assert sig["exception_type"] and sig["failing_test"] and sig["failing_location"], sig
    assert replay_concurrency_trace(repo, "HEAD", trace)["status"] == "REPRODUCED"


@pytest.mark.parametrize("field", ["failing_location", "failing_test", "exception_type"])
def test_trace_with_a_witness_field_removed_is_not_reproduced(race_case, field):
    repo, trace = race_case
    t = copy.deepcopy(trace)
    t["witness_signature"].pop(field)
    assert replay_concurrency_trace(repo, "HEAD", t)["status"] == "TRACE_INCOMPLETE"
    t2 = copy.deepcopy(trace)
    t2["witness_signature"][field] = None
    assert replay_concurrency_trace(repo, "HEAD", t2)["status"] == "TRACE_INCOMPLETE"


def test_trace_reduced_to_witness_kind_only_is_not_reproduced(race_case):
    repo, trace = race_case
    t = copy.deepcopy(trace)
    t["witness_signature"] = {"witness_kind": "assertion"}
    assert replay_concurrency_trace(repo, "HEAD", t)["status"] == "TRACE_INCOMPLETE"


@pytest.mark.parametrize("sig", [None, {}, "assertion", {"witness_kind": "none"}])
def test_trace_without_usable_witness_signature_is_not_reproduced(race_case, sig):
    repo, trace = race_case
    t = copy.deepcopy(trace)
    t["witness_signature"] = sig
    assert replay_concurrency_trace(repo, "HEAD", t)["status"] == "TRACE_INCOMPLETE"
