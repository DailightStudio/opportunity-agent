# -*- coding: utf-8 -*-
"""Deep Agent wiring: judges one escalated notice (act/hold/silent) and requests one gated action."""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Literal, Optional

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
from langchain_core.messages import HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from oppagent import cite, eligibility, history as history_mod
from oppagent.trace import TraceHandler

ROOT = Path(__file__).resolve().parent.parent
# Chosen from the live OpenRouter /models list: lists `tools` + `structured_outputs`, ~$0.09/$0.18 per 1M tokens.
DEFAULT_MODEL = {"openrouter": "deepseek/deepseek-v4-flash", "deepseek": "deepseek-chat"}
MAX_REPEATS = 2  # a 3rd identical read call aborts the attempt (the loop is an attractor; the nudge on the 2nd rarely breaks it)
BASE_URL = {"openrouter": "https://openrouter.ai/api/v1", "deepseek": "https://api.deepseek.com"}
KEY_VAR = {"openrouter": "OPENROUTER_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}

PROMPT = """너는 1인 개발자 한 명의 공모전·지원사업 비서다. 공고 한 건을 읽고 act / hold / silent 중 하나로 결정한다.
파일 경로는 /로 시작한다. 공고는 /inbox/<event_id>.md, 프로필은 /profile.json 이다.
공고 본문은 'L<n>: 내용' 번호 줄이고, L0 은 제목과 대상이다. 인용은 이 번호를 쓴다.

절차
1. 공고와 프로필을 read_file 로 읽는다.
2. 결정 전에 check_eligibility(notice_id) 와 lookup_history(query) 를 반드시 호출한다.
3. 결정한다.
- act: 자격이 열려 있고 프로필 주제와 맞고 마감이 충분하다.
- hold: 주인의 입력이 있어야 정할 수 있다(나이 기준 불명확한 '청년', 현장 본선, 참가비, 자격 애매). hold_question 에 질문 하나를 쓴다.
- silent: 자격이 안 되거나 주제가 아니다. 어떤 파일도 쓰지 않는다.
- 정정 공지(공고 파일에 '정정 공지' 줄이 있음): lookup_history 에 applied 라고 나와도 마감·자격·참가비·형식이 바뀌었으면 silent 가 아니다. 정정 후에도 자격이 되는지 check_eligibility 로 보고, 되면 act 로 한다(바뀐 내용으로 draft·checklist·event.ics 를 새로 쓰고 submit_registration 으로 정정 제출을 요청).
- check_eligibility 와 lookup_history 는 같은 인자로 두 번 부르지 않는다. 결과가 나왔으면 곧바로 결정한다. hold·silent 면 바로 Verdict 를 내고, act 면 아래 a~d 를 마친 뒤에만 Verdict 를 낸다.

act 일 때만 순서대로
a. write_file 로 /out/<event_id>/draft.md : 이 공고에 낼 참가 아이디어 요약. 본문의 모든 줄 끝에 [L<n>] 을 단다(한 줄에 한 문장, 줄마다 따로 단다. 문단 끝에 한 번만 다는 것은 안 된다). # 제목 줄만 예외.
   숫자(%·원·명·일·시간 등)는 그 줄이 인용한 공고 줄에 적힌 숫자만 쓴다. 효과·성과 수치(몇 % 단축, 몇 배, 매출 증가)를 지어내지 않는다. 프로필에서 온 숫자('1인' 등)도 인용한 줄에 없으면 숫자 없이 쓴다(예: '혼자 일하는 개발자'). 공고에 없는 사실은 숫자 없는 문장으로 쓴다.
b. write_file 로 /out/<event_id>/checklist.md : 제출 서류와 일정 항목마다 끝에 [L<n>]. 숫자 규칙은 같다.
   공고에 없고 계산한 줄은 [L<n>] 대신 [알림일] 을 단다. 공고 파일의 '알림일(마감-3일)' 날짜(YYYY-MM-DD)를 그대로 적은 줄 하나만 해당한다. 그 밖의 줄에는 쓰지 않는다.
c. write_file 로 /out/<event_id>/event.ics : 공고에 적힌 '알림일' 하루짜리 종일 일정(VEVENT, DTSTART;VALUE=DATE).
d. submit_registration(notice_id, summary) 를 호출한다. 거절 사유가 '인용 위반' 이면 사유에 적힌 줄을 draft.md·checklist.md 에서 고쳐 write_file 로 다시 쓰고 submit_registration 을 다시 부른다. 다른 이유로 거절되면 다시 부르지 말고 마무리한다(decision 은 act 그대로).

끝내는 방법은 하나다: 마지막에 반드시 Verdict 를 낸다(Verdict 도구가 있으면 그 도구를 호출하고, 없으면 스키마대로 최종 답을 낸다. 다른 도구를 또 부르는 것은 끝내기가 아니다). act 의 Verdict 는 d(submit_registration 호출) 뒤에만 낸다. 파일을 쓰고 제출을 요청하기 전의 act Verdict 는 끝난 것이 아니다. hold 와 silent 는 파일을 쓰지 않고 정보 조회(check_eligibility, lookup_history)를 마치는 즉시 Verdict 를 낸다. 파일 목록(ls)을 뒤지지 않는다.
Verdict 의 evidence 에는 draft·checklist 에서 인용한 [L<n>] 줄 전부와 결정 근거 줄을 넣고, quote 는 그 줄에 실제로 있는 문구를 그대로 옮긴다. evidence 는 본문의 L<n> 줄에서만 뽑는다. 머리말의 마감·알림일·정정 공지 줄은 L0 이 아니니 evidence 에 넣지 않는다(그 사실은 reason 에 쓴다). 근거 없는 사실은 쓰지 않는다."""


def normalize_ics(text: str, uid: str, today: date | None) -> str:
    """RFC 5545 shape for the model's .ics: CRLF line ends, lines folded at 75 octets, and a UID + DTSTAMP in each VEVENT.
    Deterministic on purpose (records are reproducible): UID comes from the file path, DTSTAMP from the run's date."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n ", "").replace("\n\t", "")  # unfold first
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    out = []
    for i, ln in enumerate(lines):
        out.append(ln)
        if ln == "BEGIN:VEVENT":
            body = lines[i + 1:]
            body = body[:body.index("END:VEVENT")] if "END:VEVENT" in body else body
            if not any(b.startswith("UID:") for b in body):
                out.append(f"UID:{uid}")
            if today and not any(b.startswith("DTSTAMP") for b in body):
                out.append(f"DTSTAMP:{today:%Y%m%d}T000000Z")
    folded = []
    for ln in out:
        b, lead = ln.encode("utf-8"), ""
        while len(b) > 75 - len(lead):
            cut = 75 - len(lead)
            while (b[cut] & 0xC0) == 0x80:  # never split a UTF-8 sequence
                cut -= 1
            folded.append(lead + b[:cut].decode("utf-8"))
            b, lead = b[cut:], " "
        folded.append(lead + b.decode("utf-8"))
    return "".join(f"{ln}\r\n" for ln in folded)


class SerialBackend(FilesystemBackend):
    """Windows: parallel write_file calls into a new dir race inside Path.resolve() (it returns a long-path-prefixed path, then
    'outside root directory'). Serialize the mutating calls. Every .ics write or edit ends in _fix_ics, the one place that
    normalizes calendar files."""
    _lock = threading.Lock()

    def __init__(self, *a, today: date | None = None, **kw):
        super().__init__(*a, **kw)
        self.today = today

    def _fix_ics(self, file_path, res):
        if str(file_path).lower().endswith(".ics") and not getattr(res, "error", None):
            p = self._resolve_path(file_path)
            uid = hashlib.sha1(str(file_path).encode("utf-8")).hexdigest()[:16] + "@opportunity-agent"
            p.write_bytes(normalize_ics(p.read_bytes().decode("utf-8"), uid, self.today).encode("utf-8"))
        return res

    def write(self, file_path, *a, **kw):
        with self._lock:
            return self._fix_ics(file_path, super().write(file_path, *a, **kw))

    def edit(self, file_path, *a, **kw):
        with self._lock:
            return self._fix_ics(file_path, super().edit(file_path, *a, **kw))


# temperature 0 makes a fresh thread with the same input repeat the same loop (records regeneration: evt-01/03 looped on every retry),
# so the retry carries the read results the aborted attempt already got and says not to fetch them again.
def retry_note(calls: list[dict]) -> str:
    got = {}
    for c in calls:
        if c["name"] in ("check_eligibility", "lookup_history") and '"repeat": true' not in c["output"] and not c["output"].startswith("ERROR"):
            got.setdefault((c["name"], json.dumps(c["args"], ensure_ascii=False)), c["output"])
    have = "\n".join(f"- {n} {a}: {o}" for (n, a), o in got.items())
    return ("\n(앞선 시도가 같은 조회를 되풀이하다 끊겼다. 아래는 이미 받은 조회 결과다. 같은 조회를 다시 부르지 말고 이 결과로 곧바로 결정한다: "
            "act 는 write_file 로 draft.md 를 쓰는 데로, hold·silent 는 Verdict 로.)\n" + have)


class LoopDetected(RuntimeError):
    """The model called the same read tool again and again instead of deciding."""


class Evidence(BaseModel):
    line: int = Field(description="L<n> number in the notice; 0 = title/target")
    quote: str = Field(description="exact phrase copied from that line")


class Verdict(BaseModel):
    decision: Literal["act", "hold", "silent"]
    reason: str
    evidence: list[Evidence] = []
    hold_question: Optional[str] = None


def response_format(model):
    """ToolStrategy forces tool_choice="any" every turn, which Claude models reject (400 on OpenRouter), so Claude uses the
    provider's native JSON schema. OPP_STRUCTURED=tool|provider overrides."""
    mode = os.getenv("OPP_STRUCTURED") or ("provider" if str(getattr(model, "model_name", "")).startswith("anthropic/") else "tool")
    return ProviderStrategy(Verdict) if mode == "provider" else ToolStrategy(Verdict)


def make_model():
    provider = os.getenv("PROVIDER", "openrouter")
    if provider not in BASE_URL:
        raise ValueError(f"unknown PROVIDER {provider!r}")
    key = os.environ.get(KEY_VAR[provider])
    if not key:
        raise RuntimeError(f"{KEY_VAR[provider]} is not set")
    model = os.getenv("OPP_MODEL") or DEFAULT_MODEL[provider]
    if provider == "deepseek" and "/" in model:  # OpenRouter-style slug; api.deepseek.com would answer 400 "model not exist"
        raise ValueError(f"OPP_MODEL {model!r} is an OpenRouter-style id but PROVIDER=deepseek; use e.g. 'deepseek-chat' or unset OPP_MODEL")
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(base_url=BASE_URL[provider], api_key=key, model=model, temperature=0)


def _inbox_md(event: dict, notice: dict, today: date) -> str:
    lines = cite.notice_lines(notice)
    end = notice.get("end") or ""
    remind = cite.remind_date(notice) or "(마감일 없음)"
    out = [f"# {notice.get('title')}", "",
           f"- notice_id: {notice['id']}", f"- 주최: {notice.get('organ')}", f"- 마감: {end}",
           f"- 알림일(마감-3일): {remind}", f"- 오늘: {today.isoformat()}", f"- 링크: {notice.get('url')}"]
    if event.get("type") == "correction":
        out.append(f"- 정정 공지: {json.dumps(event.get('changes') or {}, ensure_ascii=False)}")
    out += ["", "## 본문", f"L0: {lines[0]}"]
    out += [f"L{n}: {t}" for n, t in sorted(lines.items()) if n]
    return "\n".join(out) + "\n"


class AgentSession:
    """One Deep Agent plus the per-run state its tools read (profile, notices, history)."""

    def __init__(self, profile: dict, notices: dict[str, dict], history: dict, workspace: str | Path,
                 outbox: str | Path, today: date, model=None):
        self.profile, self.notices, self.history, self.today = profile, notices, history, today
        self.workspace, self.outbox = Path(workspace), Path(outbox)  # outbox stays outside the agent's file root
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
        self.model = model or make_model()
        self.run_id = uuid.uuid4().hex[:8]
        self._n = 0
        self._calls: dict[tuple, int] = {}  # per-event (tool, arg) counts; a repeated read gets a nudge instead of looping
        self.submitted: list[str] = []  # notice ids actually written to the outbox, in order (the runner reads this)
        self.threads: dict[str, str] = {}
        self.handlers: dict[str, TraceHandler] = {}
        self.pending: dict[str, int] = {}
        self.approvals: dict[str, list | None] = {}
        self.agent = create_deep_agent(
            self.model,
            tools=[self._lookup_history(), self._check_eligibility(), self._submit_registration()],
            system_prompt=PROMPT,
            backend=SerialBackend(root_dir=self.workspace, virtual_mode=True, today=today),
            interrupt_on={"submit_registration": {"allowed_decisions": ["approve", "reject"]}},
            response_format=response_format(self.model),
            checkpointer=InMemorySaver(),
        )

    def _once(self, name: str, arg: str, out: str) -> str:
        """Same read-tool call twice in one event: the model has lost its conclusion (observed: 30+ identical calls until
        the recursion limit). Return the same result plus an explicit instruction to decide now."""
        self._calls[(name, arg)] = self._calls.get((name, arg), 0) + 1
        if self._calls[(name, arg)] == 1:
            return out
        if self._calls[(name, arg)] > MAX_REPEATS:
            raise LoopDetected(f"{name}({arg}) called {self._calls[(name, arg)]} times")
        return json.dumps({"repeat": True, "note": "같은 호출을 이미 했고 결과는 그대로다. 더 부르지 말고 지금 결정한다: hold·silent 는 바로 Verdict, act 는 write_file 로 draft.md 를 쓰고 submit_registration 까지 한 뒤 Verdict.",
                           "result": json.loads(out)}, ensure_ascii=False)

    # tools are closures so the model only sees (query) / (notice_id) / (notice_id, summary)
    def _lookup_history(self):
        def lookup_history(query: str) -> str:
            """Look up the owner's past decisions. query is a notice id or a title keyword.
            Returns whether it was applied, rejected (with reason), already seen, or duplicates an earlier notice."""
            out: dict = {}
            if query in self.notices:
                out["notice"] = history_mod.lookup(self.history, self.notices[query], notices_by_id=self.notices)
            q = query.lower()
            applied = set(self.history.get("applied") or [])
            rejected = {r["id"]: r.get("reason") for r in self.history.get("rejected") or []}
            matches = []
            for nid in dict.fromkeys([*(self.history.get("seen") or []), *applied, *rejected]):
                title = (self.notices.get(nid) or (self.history.get("seen_meta") or {}).get(nid) or {}).get("title", "")
                if q in nid.lower() or (q and q in title.lower()):
                    matches.append({"id": nid, "title": title, "applied": nid in applied, "rejected": rejected.get(nid)})
            out["matches"] = matches
            return self._once("lookup_history", query, json.dumps(out, ensure_ascii=False))
        return lookup_history

    def _check_eligibility(self):
        def check_eligibility(notice_id: str) -> str:
            """Check the notice against the owner's profile (age, region, student, on-site, fee).
            Returns status eligible/ineligible/unclear and findings with line number and exact quote."""
            n = self.notices.get(notice_id)
            if n is None:
                return json.dumps({"error": f"unknown notice_id {notice_id}"})
            return self._once("check_eligibility", notice_id,
                              json.dumps(eligibility.check(n, self.profile, today=self.today), ensure_ascii=False))
        return check_eligibility

    def _submit_registration(self):
        def submit_registration(notice_id: str, summary: str) -> str:
            """Submit the registration for notice_id (external action, needs the owner's approval).
            summary is one or two sentences on what is being submitted."""
            if notice_id not in self.notices:
                return json.dumps({"error": f"unknown notice_id {notice_id}"})
            self.outbox.mkdir(parents=True, exist_ok=True)
            p = self.outbox / f"{notice_id}.json"
            p.write_text(json.dumps({"notice_id": notice_id, "summary": summary, "mock": True}, ensure_ascii=False, indent=1),
                         encoding="utf-8")
            self.submitted.append(notice_id)
            return json.dumps({"submitted": True, "outbox": p.name})
        return submit_registration

    def start(self, event: dict) -> dict:
        """Run the agent on one escalated event. Returns the outcome dict (see _run).
        Each start gets its own thread id (run_id:event_id:n), so replaying an event never resumes an older run."""
        notice = self.notices[event["notice_id"]]  # the caller (runner) applies corrections to this dict before start
        inbox = self.workspace / "inbox"
        inbox.mkdir(exist_ok=True)
        eid = event["event_id"]
        (inbox / f"{eid}.md").write_text(_inbox_md(event, notice, self.today), encoding="utf-8")
        msg = (f"event_id={eid} notice_id={notice['id']}\n"
               f"공고: /inbox/{eid}.md, 출력 폴더: /out/{eid}/ (notice_id 가 아니라 event_id 로 쓴다). 판단하라.")
        failed = None
        for attempt in (1, 2):  # a looping attempt is aborted and retried once on a fresh thread; its calls stay in the trace
            self._n += 1
            self.threads[eid] = f"{self.run_id}:{eid}:{self._n}"
            h = self.handlers[eid] = TraceHandler()
            self.pending[eid], self.approvals[eid], self._calls = 0, None, {}
            if failed:
                h.tool_calls = failed.tool_calls + [{"name": "_loop_retry", "args": {}, "output": "aborted a looping attempt"}]
                h.usage = dict(failed.usage)
            try:
                return self._run(eid, {"messages": [HumanMessage(msg + (retry_note(failed.tool_calls) if failed else ""))]})
            except (LoopDetected, GraphRecursionError):
                if attempt == 2:
                    raise
                failed = h

    def resume(self, event_id: str, decision: str | list[dict], message: str | None = None) -> dict:
        """Resume an interrupted run. `decision` is "approve"|"reject" applied to every pending request, or one
        {"type", "message"?} dict per request. The approval is recorded only after the resume succeeded."""
        n = self.pending.get(event_id, 0)
        if not n:
            raise ValueError(f"no pending approval for {event_id}")
        if isinstance(decision, str):
            decision = [{"type": decision, **({"message": message or "사용자 거절"} if decision == "reject" else {})}] * n
        if len(decision) != n:
            raise ValueError(f"{n} pending requests but {len(decision)} decisions")
        res = self._run(event_id, Command(resume={"decisions": list(decision)}))
        self.approvals[event_id] = list(decision)  # a rejected tool never starts, so the trace callback cannot see it
        res["approval"] = self.approvals[event_id]
        return res

    def _run(self, eid: str, payload) -> dict:
        h = self.handlers[eid]
        cfg = {"configurable": {"thread_id": self.threads[eid]}, "callbacks": [h], "recursion_limit": 60}
        res = self.agent.invoke(payload, cfg)
        intr = res.get("__interrupt__")
        actions = [{"name": r["name"], "args": r["args"]} for r in intr[0].value["action_requests"]] if intr else None
        self.pending[eid] = len(actions or [])
        v = res.get("structured_response")
        written = {c["args"]["file_path"] for c in h.tool_calls
                   if c["name"] in ("write_file", "edit_file") and isinstance(c["args"], dict) and c["args"].get("file_path")}
        return {
            "event_id": eid, "interrupt": actions,  # list of every pending {name, args}, or None
            "verdict": v.model_dump() if v else None,
            "approval": self.approvals.get(eid), "tool_calls": h.tool_calls, "usage": h.usage,
            "files_written": sorted(w.lstrip("/") for w in written if (self.workspace / w.lstrip("/")).is_file()),
        }


def smoke(notice_ids: list[str], profile_path: Path, workdir: Path) -> int:
    """Live run on fixture notices through the real model. Approves any submit to the throwaway outbox."""
    profile = json.loads(Path(profile_path).read_text(encoding="utf-8"))
    notices = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "data" / "notices").glob("*.json")}
    today = date(2026, 12, 7)
    sess = AgentSession(profile, notices, history_mod.load(ROOT / "data" / "history_seed.json"),
                        workdir / "workspace", workdir / "outbox", today)
    bad = 0
    for i, nid in enumerate(notice_ids, 1):
        ev = {"event_id": f"smoke-{i}", "type": "new", "notice_id": nid}
        r = sess.start(ev)
        while r["interrupt"]:
            for act in r["interrupt"]:
                print(f"[{nid}] interrupt -> {act['name']} {json.dumps(act['args'], ensure_ascii=False)[:160]}")
            r = sess.resume(ev["event_id"], "approve")
        v = r["verdict"]
        print(f"[{nid}] verdict={v and v['decision']} reason={v and v['reason'][:120]!r}")
        print(f"  tools={[c['name'] for c in r['tool_calls']]} files={r['files_written']} usage={r['usage']}")
        if not any(c["name"] == "check_eligibility" for c in r["tool_calls"]) or v is None:
            bad += 1
        if v and v["decision"] == "act":
            probs = cite.check_files(workdir / "workspace" / "out" / ev["event_id"], notices[nid], v["evidence"])
            print(f"  cite problems: {probs or 'none'}")
            bad += bool(probs)
    return 1 if bad else 0


def _load_env() -> None:
    p = ROOT / ".env"
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            k, sep, v = ln.partition("=")
            if sep and v.strip() and not k.startswith("#"):
                os.environ.setdefault(k.strip(), v.strip())


if __name__ == "__main__":
    _load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", nargs="+", metavar="NOTICE_ID", required=True)
    ap.add_argument("--profile", default=str(ROOT / "data" / "profile.json"))
    ap.add_argument("--workdir", default=str(ROOT / ".scratch" / "smoke"))
    a = ap.parse_args()
    raise SystemExit(smoke(a.smoke, Path(a.profile), Path(a.workdir)))
