# -*- coding: utf-8 -*-
"""Replay runner: gate -> Deep Agent -> guard -> owner approval -> history + one JSONL record per event."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import shutil
import sys
from typing import Callable

from oppagent import gate, history as history_mod
from oppagent.trace import write_record

ROOT = Path(__file__).resolve().parent.parent
MAX_RESUMES = 3  # the prompt asks for one submit; this only stops a model that keeps retrying a rejected one
DEFAULT_REJECT = "사용자 거절"


def guard(decision: str, gate_res: dict) -> str | None:
    """Hard ineligibility wins over the model: an 'act' on a notice the gate found ineligible is forced silent."""
    if decision == "act" and (gate_res.get("eligibility") or {}).get("status") == "ineligible":
        return "guard_override: hard ineligible"
    return None


def cli_approve(event: dict, action: dict, out_dir: Path) -> tuple[str, str | None]:
    print(f"  제출 요청: {action['name']} {json.dumps(action['args'], ensure_ascii=False)}")
    print(f"  초안 위치: {out_dir}")
    if input("승인? [y/N] ").strip().lower() == "y":
        return "approve", None
    return "reject", input(f"거절 사유 (엔터={DEFAULT_REJECT}): ").strip() or DEFAULT_REJECT


def auto_approve(answer: str) -> Callable:
    return lambda event, action, out_dir: ("approve", None) if answer == "y" else ("reject", DEFAULT_REJECT)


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
    """Process events in order. State (history) is saved after every event; an event that raises is recorded as error."""
    hist_path, agent_dir, outbox = workdir / "history.json", workdir / "agent", workdir / "outbox"
    sess = None
    recs = []
    for ev in events:
        rec = {"run_id": run_id, "event_id": ev["event_id"], "profile": profile_name, "notice_id": ev.get("notice_id"),
               "type": ev.get("type"), "guard_override": None, "approval": None, "hold_reason": None}
        try:
            nid = ev["notice_id"]
            g = gate.decide(ev, notices[nid], profile, history, today, notices_by_id=notices)
            rec["gate"] = g
            if g["verdict"] == "silent":
                rec.update(final_action="silent", reason=g["reason"])
            else:
                if sess is None:
                    sess = make_session(profile, notices, history, agent_dir, outbox, today)
                rec["model"] = _model_name(sess)
                r = sess.start(ev)
                ds: list[dict] = []  # one owner decision per pending request, across resumes
                for _ in range(MAX_RESUMES):
                    if not r["interrupt"]:
                        break
                    rec["guard_override"] = guard("act", g)  # at the interrupt the model has already chosen to act
                    new = []
                    for action in r["interrupt"]:
                        decision, reason = ("reject", rec["guard_override"]) if rec["guard_override"] else \
                            approve(ev, action, agent_dir / "out" / ev["event_id"])
                        new.append({"type": decision, **({"message": reason} if decision == "reject" else {})})
                    ds += new
                    r = sess.resume(ev["event_id"], new)
                approval = (ds[0] if len(ds) == 1 else ds) or None
                if r["interrupt"] or r["verdict"] is None:
                    raise RuntimeError("agent did not finish (still interrupted or no verdict)")
                v = r["verdict"]
                rec.update(verdict=v, approval=approval, tool_calls=r["tool_calls"], usage=r["usage"],
                           files_written=r["files_written"])
                rec["guard_override"] = rec["guard_override"] or guard(v["decision"], g)
                if rec["guard_override"]:
                    rec.update(final_action="silent", reason=rec["guard_override"])
                elif v["decision"] == "act":
                    if approval is None:
                        rec["final_action"] = "act_no_submit"
                    elif any(d["type"] == "approve" for d in ds):
                        rec["final_action"] = "act_submitted"
                        if nid not in history["applied"]:
                            history["applied"].append(nid)
                    else:
                        rec["final_action"] = "act_rejected"
                        history["rejected"].append({"id": nid, "reason": ds[0]["message"], "at": today.isoformat()})
                    rec["reason"] = v["reason"]
                elif v["decision"] == "hold":
                    q = v.get("hold_question") or v["reason"]
                    rec.update(final_action="hold", hold_reason=q, reason=v["reason"])
                    history["pending_hold"].append({"id": nid, "question": q, "at": today.isoformat()})
                else:
                    rec.update(final_action="silent", reason=v["reason"])
            history_mod.mark_seen(history, notices[nid])
            history_mod.save(hist_path, history)
        except Exception as e:  # one bad event must not stop the replay; no history change for it
            rec.update(final_action="error", error=f"{type(e).__name__}: {e}")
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
    run_id = a.run_id or f"{datetime.now():%Y%m%d-%H%M%S}-{pname}"
    make_session = lambda p, n, h, ws, ob, t: AgentSession(p, n, h, ws, ob, t)  # noqa: E731
    approve = auto_approve(a.auto_approve) if a.auto_approve else cli_approve
    recs = run_replay(events, profile, pname, load_notices(a.notices), history, make_session, approve,
                      Path(a.records_dir) / f"{run_id}.jsonl", workdir, today, run_id)
    print(f"records: {Path(a.records_dir) / f'{run_id}.jsonl'} ({len(recs)} events)")
    return 1 if any(r["final_action"] == "error" for r in recs) else 0


if __name__ == "__main__":
    raise SystemExit(main())
