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

from oppagent import cite, history as history_mod  # noqa: E402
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
        self.started, self.resumed, self.submitted = [], [], []
        self.model, self.ws, self.notices = None, None, NOTICES

    def start(self, ev):
        self.started.append(ev["event_id"])
        d = LABELS[ev["event_id"]]["profile"]
        self._d, self._nid = d, ev["notice_id"]
        if d == "act" and self.ws:  # the runner checks the files at the submit interrupt: write valid ones (the title line, cited as L0)
            out = Path(self.ws) / "out" / ev["event_id"]
            out.mkdir(parents=True, exist_ok=True)
            line = cite.notice_lines(self.notices[ev["notice_id"]])[0] + " [L0]\n"
            for name in cite.FILES:
                (out / name).write_text("# t\n" + line, encoding="utf-8")
        out = {"event_id": ev["event_id"], "interrupt": None, "verdict": None, "approval": None,
               "tool_calls": [], "usage": {"input_tokens": 1, "output_tokens": 1}, "files_written": []}
        if d == "act":
            out["interrupt"] = [{"name": "submit_registration", "args": {"notice_id": ev["notice_id"], "summary": "s"}}]
        else:
            out["verdict"] = {"decision": d, "reason": "r", "evidence": [], "hold_question": "q?" if d == "hold" else None}
        return out

    def resume(self, eid, decision, message=None):
        self.resumed.append((eid, decision, message))
        if any(d["type"] == "approve" for d in decision):
            self.submitted.append(self._nid)
        return {"event_id": eid, "interrupt": None, "approval": None, "tool_calls": [], "usage": {}, "files_written": [],
                "verdict": {"decision": "act", "reason": "r", "evidence": [], "hold_question": None}}


def _run(tmp, events, approve, stub=None, keep=False, make=None, profile=PROFILE, name="profile"):
    tmp = Path(tmp)
    hist = history_mod.load(tmp / "history.json") if keep else history_mod.load(ROOT / "data" / "history_seed.json")
    stub = stub or StubSession()
    recs = runner.run_replay(events, profile, name, NOTICES, hist, make or (lambda p, n, h, ws, *a: setattr(stub, "ws", ws) or stub), approve,
                             tmp / "rec.jsonl", tmp, TODAY, "t")
    return recs, hist, stub


def test_reject_is_remembered_and_replay_is_silent():
    with tempfile.TemporaryDirectory() as tmp:
        ev = [e for e in EVENTS if e["event_id"] == "evt-01"]
        recs, hist, stub = _run(tmp, ev, runner.auto_approve("n"))
        assert recs[0]["final_action"] == "act_rejected" and recs[0]["approval"] == {"type": "reject", "message": "자동 거절(auto)", "by": "auto"}
        assert hist["rejected"] == history_mod.load(ROOT / "data" / "history_seed.json")["rejected"]  # by=auto: not remembered
        assert stub.resumed == [("evt-01", [{"type": "reject", "message": "자동 거절(auto)"}], None)]  # `by` is not sent to the graph
        owner_no = lambda e, a, d: ("reject", "이번 달은 안 함")  # noqa: E731  (no `by` = the owner answered)
        recs, hist, _ = _run(tmp, ev, owner_no)
        assert recs[0]["final_action"] == "act_rejected" and hist["rejected"][-1]["reason"] == "이번 달은 안 함"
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
            assert r["final_action"] == want, (eid, r["final_action"])  # evt-15: material correction on applied evt-03 escalates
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
        assert r["final_action"] == "act_submitted" and r["approval"] == {"type": "approve", "by": "auto"} and hist["applied"][-1] == "lk-369171"
        assert json.loads((Path(tmp) / "outbox" / "lk-369171.json").read_text(encoding="utf-8"))["notice_id"] == "lk-369171"
        assert r["files_written"] == ["out/evt-01/checklist.md", "out/evt-01/draft.md"]
        assert {"check_eligibility", "lookup_history", "submit_registration"} <= {c["name"] for c in r["tool_calls"]}
        assert (Path(tmp) / "history.json").exists()


# --- fix(runner): outbox/approval consistency, mismatch, guard, aliasing, redaction, unique run_id ---
from test_agent import VERDICT  # noqa: E402


def _scripted(script):
    return lambda p, n, h, ws, ob, t: AgentSession(p, n, h, ws, ob, t, model=ScriptedModel(script=script))  # noqa: E731


def _ev(eid):
    return [e for e in EVENTS if e["event_id"] == eid]


def _outbox(tmp):
    return sorted(q.name for q in (Path(tmp) / "outbox").glob("*")) if (Path(tmp) / "outbox").exists() else []


def test_submit_then_error_is_still_recorded_as_applied():
    loop = ACT[:4] + [[("read_file", {"file_path": "/profile.json"})]] * 200  # recursion limit after the approved submit
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), make=_scripted(loop))
        r = recs[0]
        assert "GraphRecursionError" in r["error"] and r["submitted"] is True and r["final_action"] == "act_submitted"
        assert r["approval"] == {"type": "approve", "by": "auto"} and r["tool_calls"], r
        assert "lk-369171" in hist["applied"] and _outbox(tmp) == ["lk-369171.json"]
        recs2, _, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), keep=True, make=_scripted(ACT))
        assert recs2[0]["final_action"] == "silent" and recs2[0]["reason"] == "already_applied"  # not re-submitted


def test_approved_submit_wins_over_a_hold_verdict():
    hold = ACT[:4] + [[("Verdict", {"decision": "hold", "reason": "x", "evidence": [], "hold_question": "q?"})]]
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), make=_scripted(hold))
        r = recs[0]
        assert r["final_action"] == "act_submitted" and "hold" in r["verdict_mismatch"]
        assert "lk-369171" in hist["applied"] and not hist["pending_hold"]


def test_wrong_notice_id_is_rejected_not_applied():
    bad = ACT[:3] + [[("submit_registration", {"notice_id": "evt-01", "summary": "s"})]] + ACT[4:]
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), make=_scripted(bad))
        r = recs[0]
        assert r["submitted"] is False and r["final_action"] == "act_no_submit", r
        assert "lk-369171" not in hist["applied"] and _outbox(tmp) == []
        assert all(x["id"] != "lk-369171" for x in hist["rejected"]), "an auto-reject must not silence the notice"


def test_guard_checks_agent_eligibility_output():
    out = '{"status": "ineligible", "findings": []}'
    calls = [{"name": "check_eligibility", "args": {"notice_id": "n1"}, "output": out}]
    g = {"eligibility": {"status": "eligible"}}
    assert runner.guard("act", g, calls, "n1") == "guard_override: hard ineligible"
    assert runner.guard("act", g, [dict(calls[0], output='{"status": "eligible"}')], "n1") is None
    assert runner.guard("act", g, calls, "n2") is None  # a check on a related notice says nothing about this one


def test_session_does_not_mutate_runner_notices_and_duplicate_correction_is_silent():
    silent = [[("Verdict", {"decision": "silent", "reason": "x", "evidence": []})]] * 5
    ev15 = _ev("evt-15")[0]
    before = NOTICES["wv-112285"]["end"]
    with tempfile.TemporaryDirectory() as tmp:
        recs, _, _ = _run(tmp, [ev15, dict(ev15, event_id="evt-15b")], runner.auto_approve("y"), make=_scripted(silent))
        assert NOTICES["wv-112285"]["end"] == before, "caller's notices dict was mutated"
        assert recs[0]["gate"]["verdict"] == "escalate"
        assert recs[1]["gate"]["reason"] == "correction without impact"  # the first correction was applied exactly once


def test_error_text_never_carries_the_api_key_and_run_ids_are_unique():
    import os
    os.environ["OPENROUTER_API_KEY"] = "sk-or-v1-abcdef0123456789"
    try:
        assert "abcdef0123456789" not in runner._redact("401 key sk-or-v1-abcdef0123456789 bad")
        assert "sk-" not in runner._redact("Bearer sk-live_ABCDEFGH1234")
    finally:
        del os.environ["OPENROUTER_API_KEY"]
    with tempfile.TemporaryDirectory() as tmp:
        ids = set()
        for _ in range(2):
            runner.main(["--only", "evt-06", "--workdir", tmp, "--records-dir", tmp])  # silent event: no key needed
        ids = {json.loads(l)["run_id"] for f in Path(tmp).glob("*.jsonl") for l in f.read_text(encoding="utf-8").splitlines()}
        assert len(ids) == 2, ids


V_ACT = {"decision": "act", "reason": "ok", "evidence": []}


def test_ineligible_check_on_another_notice_does_not_silence_act():
    # root cause: guard() matched any check_eligibility call, so looking up a related ineligible notice vetoed a correct act
    script = [[("check_eligibility", {"notice_id": "ks-176563"})]] + ACT[:4] + [[("Verdict", V_ACT)]]
    with tempfile.TemporaryDirectory() as tmp:
        recs, _, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), make=_scripted(script))
        assert recs[0]["guard_override"] is None and recs[0]["final_action"] == "act_submitted", recs[0]


def test_approval_records_who_decided():
    # root cause: auto_approve and cli_approve both recorded a bare {"type": "approve"}, so a record could not say if a human approved
    owner = lambda ev, action, d: ("approve", None)  # noqa: E731  (no `by` attribute = the owner answered, like cli_approve)
    with tempfile.TemporaryDirectory() as tmp:
        recs, _, _ = _run(tmp, _ev("evt-01"), owner)
        assert recs[0]["approval"] == {"type": "approve", "by": "owner"}
        recs, _, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"))
        assert recs[0]["approval"] == {"type": "approve", "by": "auto"}


def test_second_submit_for_same_notice_is_auto_rejected_not_asked():
    # root cause: nothing stopped the model from submitting the same notice twice in one event (two outbox drafts)
    asked = []
    approve = lambda ev, action, d: (asked.append(1), ("approve", None))[1]  # noqa: E731
    script = ACT[:4] + [[("submit_registration", {"notice_id": "lk-369171", "summary": "again"})]] + [[("Verdict", V_ACT)]]
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), approve, make=_scripted(script))
        assert len(asked) == 1 and len(_outbox(tmp)) == 1, (asked, _outbox(tmp))
        assert recs[0]["final_action"] == "act_submitted" and recs[0]["approval"][1]["message"] == "이미 제출됨"
        assert hist["rejected"] == history_mod.load(ROOT / "data" / "history_seed.json")["rejected"]  # not an owner rejection


def test_runner_is_the_single_owner_of_corrections_session_reads_its_state():
    # root cause: runner and session each kept a notice copy and applied corrections separately, so a silenced
    # correction (c1) reached the runner's copy but never the session's
    nid = "wv-112285"
    evs = [{"event_id": "e1", "type": "new", "notice_id": "lk-369171"},
           {"event_id": "c1", "type": "correction", "notice_id": nid, "changes": {"end": "2026-12-08", "title": "CORRECTED TITLE"}},
           {"event_id": "c2", "type": "correction", "notice_id": nid, "changes": {"end": "2026-12-28"}}]
    silent = [[("Verdict", {"decision": "silent", "reason": "x", "evidence": []})]] * 5
    box = {}

    def mk(p, n, h, ws, ob, t):
        box["s"] = AgentSession(p, n, h, ws, ob, t, model=ScriptedModel(script=silent))
        return box["s"]

    with tempfile.TemporaryDirectory() as tmp:
        recs, _, _ = _run(tmp, evs, runner.auto_approve("y"), make=mk)
        assert recs[2]["gate"]["verdict"] == "escalate", recs[2]["gate"]
        assert box["s"].notices[nid]["end"] == "2026-12-28" and box["s"].notices[nid]["title"] == "CORRECTED TITLE"
        assert "CORRECTED TITLE" in (Path(tmp) / "agent" / "inbox" / "c2.md").read_text(encoding="utf-8")


# --- fix(cite): the citation check runs at runtime, at the submit interrupt ---
_D, _C = "/out/evt-01/draft.md", "/out/evt-01/checklist.md"
_EV6 = {"decision": "act", "reason": "ok", "evidence": [{"line": 6, "quote": "대상 제한 없음"}]}
_BAD_WRITES = [[("write_file", {"file_path": _D, "content": "# d\n대상 제한 없음 [L6]\n지어낸 80% 단축 [L6]\n"}),
                ("write_file", {"file_path": _C, "content": "# c\n- [ ] 대상 제한 없음 [L6]\n"})]]
_SUBMIT = [("submit_registration", {"notice_id": "lk-369171", "summary": "제출"})]


def test_submit_with_invented_figure_is_sent_back_then_fixed_and_approved():
    # root cause: cite.validate ran only in `agent.py --smoke`; neither the runner nor the session called it, so the
    # committed 05 draft ("80% 단축" tagged [L2], an uncited first line) was approved and recorded as act_submitted
    fix = [[("edit_file", {"file_path": _D, "old_string": "지어낸 80% 단축", "new_string": "지어낸 문장"})]]
    script = ACT[:2] + _BAD_WRITES + [_SUBMIT] + fix + [_SUBMIT, [("Verdict", _EV6)]]
    asked = []
    approve = lambda ev, action, d: (asked.append(1), ("approve", None))[1]  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), approve, make=_scripted(script))
        r = recs[0]
        assert len(asked) == 1, "the owner is asked only about the fixed files"
        assert r["final_action"] == "act_submitted" and "cite_problems" not in r, r
        first, second = r["approval"]
        assert first["type"] == "reject" and first["by"] == "auto" and "number 80%" in first["message"] and first["message"].startswith("인용 위반")
        assert second["type"] == "approve" and _outbox(tmp) == ["lk-369171.json"]
        assert all(x["id"] != "lk-369171" for x in hist["rejected"]), "an auto-reject must not silence the notice"


def test_submit_that_keeps_breaking_the_check_is_never_approved():
    script = ACT[:2] + _BAD_WRITES + [_SUBMIT] * 5
    asked = []
    approve = lambda ev, action, d: (asked.append(1), ("approve", None))[1]  # noqa: E731
    with tempfile.TemporaryDirectory() as tmp:
        recs, hist, _ = _run(tmp, _ev("evt-01"), approve, make=_scripted(script))
        assert not asked and _outbox(tmp) == [] and recs[0]["final_action"] == "error" and "lk-369171" not in hist["applied"]


def test_surviving_violation_in_the_final_evidence_is_recorded():
    script = ACT[:4] + [[("Verdict", {**_EV6, "evidence": []})]]  # files are clean, but the verdict backs no cited line
    with tempfile.TemporaryDirectory() as tmp:
        recs, _, _ = _run(tmp, _ev("evt-01"), runner.auto_approve("y"), make=_scripted(script))
        assert any("no evidence quote" in p for p in recs[0]["cite_problems"]), recs[0]
