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

from oppagent import cite, history as history_mod  # noqa: E402
from oppagent.agent import AgentSession  # noqa: E402

NID = "lk-369171"
EV = {"event_id": "evt-01", "type": "new", "notice_id": NID}


class ScriptedModel(BaseChatModel):
    """Replays a fixed list of AIMessages; tool calls are (name, args) pairs."""
    script: list = []
    i: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kw):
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
    [("write_file", {"file_path": "/out/evt-01/draft.md", "content": "# d\n대상 제한 없음 [L6]\n"})],
    [("submit_registration", {"notice_id": NID, "summary": "제출"})],
    [("Verdict", VERDICT)],
]


def test_approve_writes_outbox_and_traces():
    with tempfile.TemporaryDirectory() as tmp:
        s = _session(ACT, tmp)
        r = s.start(EV)
        assert r["interrupt"]["name"] == "submit_registration" and r["verdict"] is None
        assert not (Path(tmp) / "outbox").exists(), "submit must not run before approval"
        r = s.resume("evt-01", "approve")
        assert r["verdict"]["decision"] == "act" and r["interrupt"] is None
        assert json.loads((Path(tmp) / "outbox" / f"{NID}.json").read_text(encoding="utf-8"))["notice_id"] == NID
        names = [c["name"] for c in r["tool_calls"]]
        assert "check_eligibility" in names and "lookup_history" in names and "submit_registration" in names
        assert r["files_written"] == ["out/evt-01/draft.md"]
        elig = json.loads(next(c for c in r["tool_calls"] if c["name"] == "check_eligibility")["output"])
        assert elig["status"] == "eligible"
        assert r["approval"] == {"type": "approve"}
        assert r["usage"] == {"input_tokens": 0, "output_tokens": 0}


def test_reject_skips_outbox():
    with tempfile.TemporaryDirectory() as tmp:
        script = ACT[:4] + [[("Verdict", VERDICT)]]
        s = _session(script, tmp)
        s.start(EV)
        r = s.resume("evt-01", "reject", "마음에 안 듦")
        assert r["verdict"]["decision"] == "act"
        assert not (Path(tmp) / "outbox").exists()
        assert r["approval"] == {"type": "reject", "message": "마음에 안 듦"}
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


def test_cite_validate():
    n = _notices()[NID]
    lines = cite.notice_lines(n)
    assert lines[6] == "대상 제한 없음" and "2026 LangChain" in lines[0]
    ev = [{"line": 6, "quote": "대상  제한 없음"}]
    assert cite.validate("# t\n사실 [L6]\n", lines, ev) == []
    assert any("does not exist" in p for p in cite.validate("x [L99]", lines, ev))
    assert any("no evidence" in p for p in cite.validate("x [L3]", lines, ev))
    assert any("uncited" in p for p in cite.validate("인용 없음", lines, ev))
    assert any("not found" in p for p in cite.validate("x [L6]", lines, [{"line": 6, "quote": "없는 문구"}]))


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


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("ok")
