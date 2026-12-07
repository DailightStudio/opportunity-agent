# -*- coding: utf-8 -*-
"""Offline runner tests: stub agent (decisions from eval/labels.json) and a real AgentSession on a scripted model."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from oppagent import history as history_mod  # noqa: E402
from oppagent import runner  # noqa: E402
from oppagent.agent import AgentSession  # noqa: E402
from test_agent import ACT, ScriptedModel  # noqa: E402

LABELS = json.loads((ROOT / "eval" / "labels.json").read_text(encoding="utf-8"))
EVENTS = runner.load_events(ROOT / "events" / "replay.jsonl")
NOTICES = runner.load_notices(ROOT / "data" / "notices")
PROFILE = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 7)


class StubSession:
    """Fake agent: decides from the label, interrupts on act. Counts calls."""

    def __init__(self):
        self.started, self.resumed = [], []
        self.model = None

    def start(self, ev):
        self.started.append(ev["event_id"])
        d = LABELS[ev["event_id"]]["profile"]
        self._d = d
        out = {"event_id": ev["event_id"], "interrupt": None, "verdict": None, "approval": None,
               "tool_calls": [], "usage": {"input_tokens": 1, "output_tokens": 1}, "files_written": []}
        if d == "act":
            out["interrupt"] = [{"name": "submit_registration", "args": {"notice_id": ev["notice_id"], "summary": "s"}}]
        else:
            out["verdict"] = {"decision": d, "reason": "r", "evidence": [], "hold_question": "q?" if d == "hold" else None}
        return out

    def resume(self, eid, decision, message=None):
        self.resumed.append((eid, decision, message))
        return {"event_id": eid, "interrupt": None, "approval": None, "tool_calls": [], "usage": {}, "files_written": [],
                "verdict": {"decision": "act", "reason": "r", "evidence": [], "hold_question": None}}


def _run(tmp, events, approve, stub=None, keep=False, make=None, profile=PROFILE, name="profile"):
    tmp = Path(tmp)
    hist = history_mod.load(tmp / "history.json") if keep else history_mod.load(ROOT / "data" / "history_seed.json")
    stub = stub or StubSession()
    recs = runner.run_replay(events, profile, name, NOTICES, hist, make or (lambda *a: stub), approve,
                             tmp / "rec.jsonl", tmp, TODAY, "t")
    return recs, hist, stub


def test_reject_is_remembered_and_replay_is_silent():
    with tempfile.TemporaryDirectory() as tmp:
        ev = [e for e in EVENTS if e["event_id"] == "evt-01"]
        recs, hist, stub = _run(tmp, ev, runner.auto_approve("n"))
        assert recs[0]["final_action"] == "act_rejected" and recs[0]["approval"] == {"type": "reject", "message": "사용자 거절"}
        assert hist["rejected"][-1]["id"] == "lk-369171" and hist["rejected"][-1]["reason"] == "사용자 거절"
        assert stub.resumed == [("evt-01", [{"type": "reject", "message": "사용자 거절"}], None)]
        recs, _, stub2 = _run(tmp, ev, runner.auto_approve("y"), keep=True)  # saved history reloaded
        assert recs[0]["final_action"] == "silent" and recs[0]["reason"].startswith("rejected_before")
        assert stub2.started == []


def test_full_replay_one_record_each_and_silent_never_calls_agent():
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, stub = _run(tmp, EVENTS, runner.auto_approve("y"))
        assert [r["event_id"] for r in recs] == [e["event_id"] for e in EVENTS]
        lines = (Path(tmp) / "rec.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == len(EVENTS)
        for r in recs:
            assert r["final_action"] and (r["final_action"] != "hold" or r["hold_reason"]), r
            if r["gate"]["verdict"] == "silent":
                assert r["event_id"] not in stub.started and r["verdict"] is None
        by = {r["event_id"]: r for r in recs}
        for eid, r in by.items():
            lab = LABELS[eid]["profile"]
            want = "act_submitted" if lab == "act" else lab
            if eid == "evt-15":  # correction of an item evt-03 already submitted: gate says already_applied
                assert r["final_action"] == "silent" and r["reason"] == "already_applied"
            else:
                assert r["final_action"] == want, (eid, r["final_action"])
        assert {"lk-369171", "wv-112285"} <= set(hist["applied"])
        assert {p["id"] for p in hist["pending_hold"]} >= {"ks-179824", "ck-202612030016-noage"}
        assert all(e["notice_id"] in hist["seen"] for e in EVENTS)
        seed = json.loads((ROOT / "data" / "history_seed.json").read_text(encoding="utf-8"))
        assert "pending_hold" not in seed, "data/ must not be mutated"


def test_agent_error_is_recorded_and_replay_continues():
    class Boom(StubSession):
        def start(self, ev):
            raise ValueError("model down")
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, EVENTS[:2], runner.auto_approve("y"), stub=Boom())
        assert [r["final_action"] for r in recs] == ["error", "error"] and "model down" in recs[0]["error"]
        assert "lk-369171" not in hist["seen"]


def test_guard_forces_silent_on_hard_ineligible():
    assert runner.guard("act", {"eligibility": {"status": "ineligible"}}) == "guard_override: hard ineligible"
    assert runner.guard("act", {"eligibility": {"status": "unclear"}}) is None
    assert runner.guard("hold", {"eligibility": {"status": "ineligible"}}) is None


def test_auto_approve_writes_outbox_with_real_session():
    with tempfile.TemporaryDirectory() as tmp:
        make = lambda p, n, h, ws, ob, t: AgentSession(p, n, h, ws, ob, t, model=ScriptedModel(script=ACT))  # noqa: E731
        ev = [e for e in EVENTS if e["event_id"] == "evt-01"]
        recs, hist, _ = _run(tmp, ev, runner.auto_approve("y"), make=make)
        r = recs[0]
        assert r["final_action"] == "act_submitted" and r["approval"] == {"type": "approve"} and hist["applied"][-1] == "lk-369171"
        assert json.loads((Path(tmp) / "outbox" / "lk-369171.json").read_text(encoding="utf-8"))["notice_id"] == "lk-369171"
        assert r["files_written"] == ["out/evt-01/draft.md"]
        assert {"check_eligibility", "lookup_history", "submit_registration"} <= {c["name"] for c in r["tool_calls"]}
        assert (Path(tmp) / "history.json").exists()
