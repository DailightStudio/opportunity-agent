# -*- coding: utf-8 -*-
"""Offline agent tests with a scripted fake model: HITL interrupt/resume, tools, trace. Run: python tests/test_agent.py"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from oppagent import history as history_mod  # noqa: E402
from oppagent.agent import AgentSession  # noqa: E402

NID = "lk-369171"
EV = {"event_id": "evt-01", "type": "new", "notice_id": NID}


class ScriptedModel(BaseChatModel):
    """Replays a fixed list of AIMessages; tool calls are (name, args) pairs."""
    script: list = []
    i: int = 0
    seen: list = []  # first human message of every model call

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
        self.seen.append([m for m in messages if m.type == "human"][0])
        step = self.script[self.i]
        self.i += 1
        calls = [{"name": n, "args": a, "id": f"c{self.i}-{k}"} for k, (n, a) in enumerate(step)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=calls))])


def _notices():
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "data" / "notices").glob("*.json")}


def _session(script, tmp):
    profile = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
    hist = history_mod.load(ROOT / "data" / "history_seed.json")
    return AgentSession(profile, _notices(), hist, Path(tmp) / "ws", Path(tmp) / "outbox",
                        date(2026, 12, 7), model=ScriptedModel(script=script))


VERDICT = {"decision": "act", "reason": "ok", "evidence": [{"line": 6, "quote": "대상 제한 없음"}]}
ACT = [
    [("read_file", {"file_path": "/inbox/evt-01.md"})],
    [("check_eligibility", {"notice_id": NID}), ("lookup_history", {"query": NID})],
    [("write_file", {"file_path": "/out/evt-01/draft.md", "content": "# d\n대상 제한 없음 [L6]\n"}),
     ("write_file", {"file_path": "/out/evt-01/checklist.md", "content": "# c\n- [ ] 대상 제한 없음 [L6]\n"})],
    [("submit_registration", {"notice_id": NID, "summary": "제출"})],
    [("Verdict", VERDICT)],
]


def test_approve_writes_outbox_and_traces():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session(ACT, tmp)
        r = s.start(EV)
        assert [a["name"] for a in r["interrupt"]] == ["submit_registration"] and r["verdict"] is None
        assert not (Path(tmp) / "outbox").exists(), "submit must not run before approval"
        r = s.resume("evt-01", "approve")
        assert r["verdict"]["decision"] == "act" and r["interrupt"] is None
        assert json.loads((Path(tmp) / "outbox" / f"{NID}.json").read_text(encoding="utf-8"))["notice_id"] == NID
        names = [c["name"] for c in r["tool_calls"]]
        assert "check_eligibility" in names and "lookup_history" in names and "submit_registration" in names
        assert r["files_written"] == ["out/evt-01/checklist.md", "out/evt-01/draft.md"]
        elig = json.loads(next(c for c in r["tool_calls"] if c["name"] == "check_eligibility")["output"])
        assert elig["status"] == "eligible"
        assert r["approval"] == [{"type": "approve"}]
        assert r["usage"] == {"input_tokens": 0, "output_tokens": 0}


def test_reject_skips_outbox():
    with tempfile.TemporaryDirectory() as tmp:
        script = ACT[:4] + [[("Verdict", VERDICT)]]
        s = _session(script, tmp)
        s.start(EV)
        r = s.resume("evt-01", "reject", "마음에 안 듦")
        assert r["verdict"]["decision"] == "act"
        assert not (Path(tmp) / "outbox").exists()
        assert r["approval"] == [{"type": "reject", "message": "마음에 안 듦"}]
        assert "submit_registration" not in [c["name"] for c in r["tool_calls"]]


def test_silent_has_no_interrupt_or_files():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([[("check_eligibility", {"notice_id": NID})],
                      [("Verdict", {"decision": "silent", "reason": "주제 밖"})]], tmp)
        r = s.start(EV)
        assert r["verdict"]["decision"] == "silent" and r["interrupt"] is None and r["files_written"] == []


def test_lookup_history_tool():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([], tmp)
        out = json.loads(s._lookup_history()("wv-112696"))
        assert out["notice"]["rejected"] and out["matches"][0]["rejected"]
        assert json.loads(s._submit_registration()("nope", "x"))["error"]


def test_repeated_read_call_gets_a_decide_now_nudge():
    """Live run: the model called check_eligibility 30+ times until GraphRecursionError. A repeat now says so."""
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([], tmp)
        chk = s._check_eligibility()
        first, again = json.loads(chk(NID)), json.loads(chk(NID))
        assert "repeat" not in first and again["repeat"] is True and again["result"] == first and "Verdict" in again["note"]
        s._calls = {}  # start() resets per event
        assert "repeat" not in json.loads(chk(NID))
        lk = s._lookup_history()
        assert "repeat" not in json.loads(lk(NID)) and json.loads(lk(NID))["repeat"] is True
        assert "repeat" not in json.loads(lk("other"))


def test_looping_attempt_is_aborted_and_retried_once():
    chk = [("check_eligibility", {"notice_id": NID})]
    silent = {"decision": "silent", "reason": "x", "evidence": []}
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([chk, chk, chk, [("Verdict", silent)]], tmp)  # 3rd identical call -> LoopDetected -> fresh thread
        r = s.start({"event_id": "evt-01", "type": "new", "notice_id": NID})
        assert r["verdict"]["decision"] == "silent"
        assert [c["name"] for c in r["tool_calls"]] == ["check_eligibility"] * 3 + ["_loop_retry"]
        assert len({t for t in s.threads.values()}) == 1 and s._n == 2
        first_msgs = [m.content for m in s.model.seen]
        assert "끊겼다" not in first_msgs[0] and "끊겼다" in first_msgs[3], "the retry gets a different input than the attempt that looped"
        assert '"status"' in first_msgs[3] and first_msgs[3].count("check_eligibility") == 1, "the retry carries the one real result, not the repeats"
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([chk] * 6, tmp)  # loops again on the retry -> raises
        try:
            s.start({"event_id": "evt-01", "type": "new", "notice_id": NID})
            raise AssertionError("expected LoopDetected")
        except Exception as e:
            assert type(e).__name__ == "LoopDetected", e


def test_claude_models_use_native_structured_output():
    from oppagent.agent import response_format
    from langchain.agents.structured_output import ProviderStrategy, ToolStrategy

    class M:
        model_name = "anthropic/claude-sonnet-5.5"
    assert isinstance(response_format(M()), ProviderStrategy)
    M.model_name = "deepseek/deepseek-v4-flash"
    assert isinstance(response_format(M()), ToolStrategy)


def test_two_parallel_submits_get_one_decision_each():
    two = [ACT[0], ACT[1], ACT[2],
           [("submit_registration", {"notice_id": NID, "summary": "a"}), ("submit_registration", {"notice_id": NID, "summary": "b"})],
           [("Verdict", VERDICT)]]
    with tempfile.TemporaryDirectory() as tmp:
        s = _session(two, tmp)
        r = s.start(EV)
        assert len(r["interrupt"]) == 2 and r["interrupt"][1]["args"]["summary"] == "b"
        try:
            s.resume("evt-01", [{"type": "approve"}])
            raise AssertionError("one decision for two requests must be refused")
        except ValueError:
            pass
        assert s.approvals["evt-01"] is None, "a failed resume must not record an approval"
        r = s.resume("evt-01", [{"type": "approve"}, {"type": "reject", "message": "b 는 빼"}])
        assert r["interrupt"] is None and [d["type"] for d in r["approval"]] == ["approve", "reject"]
    with tempfile.TemporaryDirectory() as tmp:
        s = _session(two, tmp)
        s.start(EV)
        assert [d["type"] for d in s.resume("evt-01", "approve")["approval"]] == ["approve", "approve"]


def test_resume_without_pending_interrupt_is_refused():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session([[("Verdict", {"decision": "silent", "reason": "x"})]], tmp)
        s.start(EV)
        try:
            s.resume("evt-01", "approve")
            raise AssertionError("no interrupt was pending")
        except ValueError:
            pass
        assert s.approvals["evt-01"] is None


def test_each_start_has_its_own_thread():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session(ACT + ACT, tmp)
        s.start(EV)
        t1 = s.threads["evt-01"]
        s.resume("evt-01", "reject")
        s.start(EV)  # replay of the same event id must start fresh, not continue the finished thread
        assert s.threads["evt-01"] != t1 and s.pending["evt-01"] == 1 and s.approvals["evt-01"] is None


def test_files_written_is_recursive_and_from_real_writes():
    script = [[("write_file", {"file_path": "/out/evt-01/sub/a.md", "content": "x [L6]"}),
               ("write_file", {"file_path": "/out/evt-01/b.md", "content": "y"})],
              [("Verdict", {"decision": "hold", "reason": "r", "hold_question": "q"})]]
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "ws" / "out" / "evt-01").mkdir(parents=True)
        (Path(tmp) / "ws" / "out" / "evt-01" / "stale.md").write_text("old", encoding="utf-8")  # not written by this run
        r = _session(script, tmp).start(EV)
        assert r["files_written"] == ["out/evt-01/b.md", "out/evt-01/sub/a.md"]


def test_serial_backend_parallel_writes():
    import threading
    from oppagent.agent import SerialBackend
    with tempfile.TemporaryDirectory() as tmp:
        b, errs = SerialBackend(root_dir=tmp, virtual_mode=True), []

        def w(i):
            for k in range(20):
                try:
                    b.write(f"/out/e{k}/f{i}.txt", "x")
                except Exception as e:  # noqa: BLE001
                    errs.append(e)
        ts = [threading.Thread(target=w, args=(i,)) for i in range(3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not errs and len(list(Path(tmp, "out").glob("*/*.txt"))) == 60


def test_ics_is_written_with_crlf():
    # root cause: the model writes LF and the backend stored it as-is; RFC 5545 requires CRLF
    from oppagent.agent import SerialBackend
    with tempfile.TemporaryDirectory() as tmp:
        b = SerialBackend(root_dir=tmp, virtual_mode=True)
        b.write("/out/e/event.ics", "BEGIN:VCALENDAR\nEND:VCALENDAR\r\n")
        b.write("/out/e/draft.md", "a\nb\n")
        assert Path(tmp, "out/e/event.ics").read_bytes() == b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
        assert Path(tmp, "out/e/draft.md").read_bytes() == b"a\nb\n"
        r = b.edit("/out/e/event.ics", "END:VCALENDAR", "X-NOTE:edited\nEND:VCALENDAR")  # the model edits with LF too
        assert not r.error and Path(tmp, "out/e/event.ics").read_bytes() == b"BEGIN:VCALENDAR\r\nX-NOTE:edited\r\nEND:VCALENDAR\r\n"


def test_ics_has_uid_dtstamp_and_75_octet_folds_deterministically():
    from oppagent.agent import SerialBackend
    ics = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:" + "한" * 60 + "\nDTSTART;VALUE=DATE:20261217\nEND:VEVENT\nEND:VCALENDAR\n"
    outs = []
    for _ in range(2):  # two separate dirs, same path + date -> identical bytes
        with tempfile.TemporaryDirectory() as tmp:
            b = SerialBackend(root_dir=tmp, virtual_mode=True, today=date(2026, 12, 7))
            b.write("/out/e/event.ics", ics)
            outs.append(Path(tmp, "out/e/event.ics").read_bytes())
    assert outs[0] == outs[1]
    raw = outs[0].decode("utf-8")
    assert raw.count("UID:") == 1 and "DTSTAMP:20261207T000000Z\r\n" in raw and "\n" not in raw.replace("\r\n", "")
    lines = raw.split("\r\n")[:-1]
    assert max(len(ln.encode("utf-8")) for ln in lines) <= 75 and any(ln.startswith(" ") for ln in lines)
    assert "".join(ln[1:] if ln.startswith(" ") else "\n" + ln for ln in lines).count("한" * 60) == 1  # unfolds losslessly


def test_default_model_follows_provider_when_opp_model_unset(monkeypatch):
    # root cause: .env.example shipped an OpenRouter-format OPP_MODEL, so PROVIDER=deepseek sent "deepseek/..." to api.deepseek.com
    from oppagent.agent import DEFAULT_MODEL, make_model
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    for provider in DEFAULT_MODEL:
        monkeypatch.setenv("PROVIDER", provider)
        for unset in ("", None):  # an empty `OPP_MODEL=` line counts as unset
            monkeypatch.delenv("OPP_MODEL", raising=False) if unset is None else monkeypatch.setenv("OPP_MODEL", unset)
            assert make_model().model_name == DEFAULT_MODEL[provider]
    monkeypatch.setenv("PROVIDER", "openrouter")
    monkeypatch.setenv("OPP_MODEL", "x/y")
    assert make_model().model_name == "x/y"


def test_deepseek_rejects_openrouter_style_model_id(monkeypatch):
    # root cause: an OpenRouter slug ("deepseek/deepseek-v4-flash") reaches api.deepseek.com, which answers 400 model-not-exist
    import pytest
    from oppagent.agent import make_model
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.setenv("PROVIDER", "deepseek")
    monkeypatch.setenv("OPP_MODEL", "deepseek/deepseek-v4-flash")
    with pytest.raises(ValueError, match="OpenRouter-style"):
        make_model()


def test_prompt_ties_act_verdict_to_submit():
    # root cause: "결과가 나왔으면 곧바로 결정하고 Verdict 를 낸다" let deepseek end an act with a Verdict right after
    # lookup_history, with no draft files and no submit_registration (records/01 evt-03, act_no_submit)
    from oppagent.agent import PROMPT
    assert "결정하고 Verdict 를 낸다" not in PROMPT
    assert "act 면 아래 a~d 를 마친 뒤에만 Verdict" in PROMPT and "act 의 Verdict 는 d(submit_registration 호출) 뒤에만" in PROMPT

def test_prompt_states_one_citation_rule_for_cite_py():
    # the prompt and cite.py describe the same rule: per-line [L<n>], numbers only from the cited lines, [알림일] for the computed date
    from oppagent import cite
    from oppagent.agent import PROMPT
    assert "줄마다 따로" in PROMPT and "지어내지 않는다" in PROMPT and cite.REMIND in PROMPT and "'인용 위반'" in PROMPT


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("ok")
