# -*- coding: utf-8 -*-
"""Replay runner: gate -> Deep Agent -> guard -> owner approval -> history + one JSONL record per event."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid
from typing import Callable

from oppagent import cite, gate, history as history_mod
from oppagent.trace import write_record

ROOT = Path(__file__).resolve().parent.parent
MAX_RESUMES = 3  # the prompt asks for one submit; this only stops a model that keeps retrying a rejected one
DEFAULT_REJECT = "사용자 거절"
AUTO_REJECT = "자동 거절(auto)"  # --auto-approve n: no human decided, so history must not read like an owner's reason


def guard(decision: str, gate_res: dict, tool_calls: list[dict] | None = None, nid: str | None = None) -> str | None:
    """Hard ineligibility wins over the model: an 'act' on a notice found ineligible is forced silent. Checks the gate's
    result and the agent's own check_eligibility output for THIS notice (checking a related notice proves nothing)."""
    if decision != "act":
        return None
    if (gate_res.get("eligibility") or {}).get("status") == "ineligible" or any(
            c["name"] == "check_eligibility" and (c.get("args") or {}).get("notice_id") == nid and re.search(r'"status":\s*"ineligible"', str(c.get("output") or ""))
            for c in tool_calls or []):
        return "guard_override: hard ineligible"
    return None


def _redact(text: str) -> str:
    """Error strings go into committed records: strip API keys (env values and sk-... shaped tokens)."""
    for k in ("OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "LANGSMITH_API_KEY"):
        if os.environ.get(k):
            text = text.replace(os.environ[k], "***")
    return re.sub(r"sk-[A-Za-z0-9_-]{8,}", "***", text)


def cli_approve(event: dict, action: dict, out_dir: Path) -> tuple[str, str | None]:
    print(f"  제출 요청: {action['name']} {json.dumps(action['args'], ensure_ascii=False)}")
    print(f"  초안 위치: {out_dir}")
    if input("승인? [y/N] ").strip().lower() == "y":
        return "approve", None
    return "reject", input(f"거절 사유 (엔터={DEFAULT_REJECT}): ").strip() or DEFAULT_REJECT


def auto_approve(answer: str) -> Callable:
    def decide(event, action, out_dir):
        return ("approve", None) if answer == "y" else ("reject", AUTO_REJECT)
    decide.by = "auto"  # recorded as approval.by; callbacks without `by` (cli_approve) are the owner
    return decide


def load_events(path: str | Path) -> list[dict]:
    return [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def load_notices(path: str | Path) -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in Path(path).glob("*.json")}


def _model_name(sess) -> str | None:
    m = getattr(sess, "model", None)
    return getattr(m, "model_name", None) or getattr(m, "model", None) or (type(m).__name__ if m else None)


def run_replay(events: list[dict], profile: dict, profile_name: str, notices: dict[str, dict], history: dict,
               make_session: Callable, approve: Callable, records_path: Path, workdir: Path, today: date,
               run_id: str) -> list[dict]:
    """Process events in order. State (history) is saved after every event; an event that raises is recorded as error.
    A submit that really happened (sess.submitted) is recorded in history and the record right after the resume that
    ran it, so no later error can leave an outbox file the history does not know about."""
    hist_path, agent_dir, outbox = workdir / "history.json", workdir / "agent", workdir / "outbox"
    notices = dict(notices)  # the runner is the only place corrections are applied; the session reads this dict by reference
    sess = None
    recs = []
    for ev in events:
        rec = {"run_id": run_id, "event_id": ev["event_id"], "profile": profile_name, "notice_id": ev.get("notice_id"),
               "type": ev.get("type"), "guard_override": None, "approval": None, "hold_reason": None, "submitted": False}
        n0 = len(getattr(sess, "submitted", ()))
        ds: list[dict] = []  # one decision per pending request, across resumes, each with who decided (by: auto|owner)
        asked_rej: list[dict] = []  # rejections from the approve callback, with by (the runner's own guard/dup rejects are not here)
        try:
            nid = ev["notice_id"]
            g = gate.decide(ev, notices[nid], profile, history, today, notices_by_id=notices)
            rec["gate"] = g
            if ev.get("type") == "correction":  # before the agent starts, so its tools see the corrected notice
                notices[nid] = gate._apply_changes(notices[nid], ev.get("changes"))[0]
            if g["verdict"] == "silent":
                rec.update(final_action="silent", reason=g["reason"])
            else:
                if sess is None:
                    sess = make_session(profile, notices, history, agent_dir, outbox, today)
                    n0 = 0
                rec["model"] = _model_name(sess)
                r = sess.start(ev)
                for _ in range(MAX_RESUMES):
                    if not r["interrupt"]:
                        break
                    guard_reason = guard("act", g, r["tool_calls"], nid)  # at the interrupt the model has already chosen to act
                    rec["guard_override"] = rec["guard_override"] or guard_reason
                    # the same check as `python -m oppagent.cite`: a submit whose files break it is sent back with the problems
                    cite_probs = [] if guard_reason else cite.check_files(agent_dir / "out" / ev["event_id"], notices[nid])
                    new, approved_now = [], False
                    for action in r["interrupt"]:
                        by = "auto"  # the runner's own rejections; only the approve callback can be the owner
                        if guard_reason:
                            decision, reason = "reject", guard_reason
                        elif (action["args"] or {}).get("notice_id") != nid:
                            decision, reason = "reject", f"notice_id 는 {nid} 여야 함 (event_id 가 아님)"
                        elif nid in sess.submitted[n0:] or approved_now:  # a notice is submitted once per event
                            decision, reason = "reject", "이미 제출됨"
                        elif cite_probs:
                            decision, reason = "reject", "인용 위반: " + "; ".join(cite_probs[:8])
                        else:
                            decision, reason = approve(ev, action, agent_dir / "out" / ev["event_id"])
                            by = getattr(approve, "by", "owner")
                            approved_now = approved_now or decision == "approve"
                            if decision == "reject":
                                asked_rej.append({"message": reason, "by": by})
                        new.append({"type": decision, **({"message": reason} if decision == "reject" else {})})
                        ds.append({**new[-1], "by": by})
                    try:
                        r = sess.resume(ev["event_id"], new)
                    finally:  # the outbox write happens inside resume, before the verdict: record it even if resume raises
                        rec["approval"] = (ds[0] if len(ds) == 1 else ds) or None
                        if nid in sess.submitted[n0:] and not rec["submitted"]:
                            rec["submitted"] = True
                            if nid not in history["applied"]:
                                history["applied"].append(nid)
                            history_mod.save(hist_path, history)
                if r["interrupt"] or r["verdict"] is None:
                    raise RuntimeError("agent did not finish (still interrupted or no verdict)")
                v = r["verdict"]
                rec.update(verdict=v, tool_calls=r["tool_calls"], usage=r["usage"], files_written=r["files_written"])
                if v["decision"] == "act":  # the verdict's evidence is only known now; a violation that survives is recorded, never hidden
                    probs = cite.check_files(agent_dir / "out" / ev["event_id"], notices[nid], v["evidence"])
                    if probs:
                        rec["cite_problems"] = probs
                if not rec["submitted"]:
                    rec["guard_override"] = rec["guard_override"] or guard(v["decision"], g, r["tool_calls"], nid)
                if rec["submitted"]:  # an approved submit that ran is the outcome, whatever the model's verdict says
                    rec.update(final_action="act_submitted", reason=v["reason"])
                    if v["decision"] != "act":
                        rec["verdict_mismatch"] = f"verdict {v['decision']} after an approved submit"
                elif rec["guard_override"]:
                    rec.update(final_action="silent", reason=rec["guard_override"])
                elif v["decision"] == "act":
                    rec["final_action"] = "act_rejected" if asked_rej else "act_no_submit"
                    if asked_rej and asked_rej[0]["by"] == "owner":  # only the owner's rejection is remembered; --auto-approve n (by=auto) is recorded but must not silence the notice later
                        history["rejected"].append({"id": nid, "reason": asked_rej[0]["message"], "at": today.isoformat()})
                    rec["reason"] = v["reason"]
                elif v["decision"] == "hold":
                    q = v.get("hold_question") or v["reason"]
                    rec.update(final_action="hold", hold_reason=q, reason=v["reason"])
                    history["pending_hold"].append({"id": nid, "question": q, "at": today.isoformat()})
                else:
                    rec.update(final_action="silent", reason=v["reason"])
            history_mod.mark_seen(history, notices[nid])
            history_mod.save(hist_path, history)
        except Exception as e:  # one bad event must not stop the replay; no seen/hold change for it
            rec.update(error=_redact(f"{type(e).__name__}: {e}"), final_action="act_submitted" if rec["submitted"] else "error")
            h = getattr(sess, "handlers", {}).get(ev.get("event_id"))
            if h:  # keep what the agent did before it failed (a loop is only diagnosable from its tool calls)
                rec.update(tool_calls=h.tool_calls, usage=h.usage)
            print(f"[error] {ev.get('event_id')} {rec['error']}", file=sys.stderr)
        recs.append(write_record(records_path, rec))
        _print(rec)
    return recs


def _print(rec: dict) -> None:
    fa, tag = rec["final_action"], "act" if rec["final_action"].startswith("act") else rec["final_action"]
    detail = rec["hold_reason"] if fa == "hold" else rec.get("reason") or rec.get("error") or ""
    extra = {"act_submitted": " (승인, outbox)", "act_rejected": " (거절)", "act_no_submit": " (제출 없음)"}.get(fa, "")
    print(f"[{tag}] {rec['event_id']} {rec['notice_id']}{extra} {detail}")


def main(argv: list[str] | None = None) -> int:
    from oppagent.agent import AgentSession, _load_env
    _load_env()
    ap = argparse.ArgumentParser(description="Replay an event stream through gate + Deep Agent.")
    ap.add_argument("--events", default=str(ROOT / "events" / "replay.jsonl"))
    ap.add_argument("--profile", default=str(ROOT / "data" / "profile.json"))
    ap.add_argument("--history", default=str(ROOT / "data" / "history_seed.json"))
    ap.add_argument("--notices", default=str(ROOT / "data" / "notices"))
    ap.add_argument("--workdir", default=str(ROOT / "workspace"), help="history.json, agent/ and outbox/ live here")
    ap.add_argument("--records-dir", default=str(ROOT / "records"))
    ap.add_argument("--auto-approve", choices=["y", "n"], help="skip the prompt (recordings, tests)")
    ap.add_argument("--only", nargs="+", metavar="EVENT_ID")
    ap.add_argument("--keep-history", action="store_true", help="continue from workdir/history.json instead of the seed")
    ap.add_argument("--today", help="YYYY-MM-DD; default = date of the first event's arrived_at")
    ap.add_argument("--run-id")
    a = ap.parse_args(argv)

    events = load_events(a.events)
    if a.only:
        events = [e for e in events if e["event_id"] in a.only]
        if not events:
            ap.error("--only matched no event")
    pname = Path(a.profile).stem
    profile = json.loads(Path(a.profile).read_text(encoding="utf-8"))
    workdir = Path(a.workdir)
    hist_path = workdir / "history.json"
    if not (a.keep_history and hist_path.exists()):
        for d in ("agent", "outbox"):
            shutil.rmtree(workdir / d, ignore_errors=True)
        history_mod.save(hist_path, history_mod.load(a.history))  # copy: data/ is never mutated
    history = history_mod.load(hist_path)
    today = date.fromisoformat(a.today or (events[0].get("arrived_at") or "")[:10] or date.today().isoformat())
    run_id = a.run_id or f"{datetime.now():%Y%m%d-%H%M%S}-{pname}-{uuid.uuid4().hex[:4]}"
    make_session = lambda p, n, h, ws, ob, t: AgentSession(p, n, h, ws, ob, t)  # noqa: E731
    approve = auto_approve(a.auto_approve) if a.auto_approve else cli_approve
    recs = run_replay(events, profile, pname, load_notices(a.notices), history, make_session, approve,
                      Path(a.records_dir) / f"{run_id}.jsonl", workdir, today, run_id)
    print(f"records: {Path(a.records_dir) / f'{run_id}.jsonl'} ({len(recs)} events)")
    return 1 if any(r.get("error") for r in recs) else 0


if __name__ == "__main__":
    raise SystemExit(main())
