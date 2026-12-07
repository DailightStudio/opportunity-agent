# -*- coding: utf-8 -*-
"""Eval: score replay records against eval/labels.json, gate-only reproducible scoring, profile diff, model comparison.

  python eval/score.py --records records/<run>.jsonl --profile profile        # confusion matrix + mismatches
  python eval/score.py --gate-only [--profile profile_b]                      # no LLM, no key
  python eval/score.py --diff records/A.jsonl records/B.jsonl                 # decisions that flipped between profiles
  python eval/score.py --run --model <openrouter id> [--out DIR]              # live replay of both profiles + table
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent import gate, history as history_mod  # noqa: E402

LABELS = ("act", "hold", "silent")
PROFILES = ("profile", "profile_b")


def decision(rec: dict) -> str:
    fa = rec.get("final_action") or "error"
    return "act" if fa.startswith("act") else fa  # act_submitted/act_rejected/act_no_submit -> act; error stays error


def load_records(path: str | Path) -> dict[str, dict]:
    rows = [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]
    return {r["event_id"]: r for r in rows}  # a re-run event keeps its last record


def score(preds: dict[str, str], labels: dict, profile: str) -> dict:
    """preds: event_id -> predicted decision. Missing events count as 'missing' (wrong)."""
    cols = sorted({*LABELS, *preds.values(), "missing"}, key=lambda c: (c not in LABELS, c))
    matrix = {lab: {c: 0 for c in cols} for lab in LABELS}
    wrong = []
    for eid, lab in labels.items():
        want = lab[profile]
        got = preds.get(eid, "missing")
        matrix[want][got] += 1
        if got != want:
            wrong.append({"event_id": eid, "label": want, "pred": got})
    n = len(labels)
    return {"total": n, "correct": n - len(wrong), "accuracy": (n - len(wrong)) / n if n else 0.0,
            "matrix": matrix, "mismatches": wrong}


def flips(a: dict[str, str], b: dict[str, str], labels: dict, pa: str = "profile", pb: str = "profile_b") -> dict:
    """Labelled flips (label differs between profiles) and how many the agent reproduced (both sides correct)."""
    want = [e for e, lab in labels.items() if lab[pa] != lab[pb]]
    ok = [e for e in want if a.get(e) == labels[e][pa] and b.get(e) == labels[e][pb]]
    return {"labelled": len(want), "reproduced": len(ok), "events": want, "ok": ok}


def gate_only(profile: dict, notices: dict, events: list[dict], hist: dict, today: date) -> dict[str, str]:
    """Gate decision per event without an LLM: 'silent' or 'escalate'. History evolves as a replay would
    (seen after each event; nothing is ever marked applied, so labels never leak into the gate's input)."""
    out = {}
    for ev in events:
        n = notices[ev["notice_id"]]
        res = gate.decide(ev, n, profile, hist, today, notices_by_id=notices)
        out[ev["event_id"]] = res["verdict"]
        if ev.get("type") == "correction":
            notices = {**notices, ev["notice_id"]: gate._apply_changes(n, ev.get("changes"))[0]}
        history_mod.mark_seen(hist, notices[ev["notice_id"]])
    return out


def gate_only_report(preds: dict[str, str], labels: dict, key: str) -> dict:
    silent_ok = [e for e, lab in labels.items() if lab[key] == "silent" and preds[e] == "silent"]
    silent_n = [e for e, lab in labels.items() if lab[key] == "silent"]
    gated = [e for e, lab in labels.items() if lab[key] != "silent" and preds[e] == "silent"]
    return {"silent_labels": len(silent_n), "silent_gated": len(silent_ok), "act_hold_wrongly_gated": gated}


def pricing(model: str, models: list[dict]) -> tuple[float, float] | None:
    """(prompt, completion) USD per token from an OpenRouter /models listing, or None if the id is not listed."""
    for m in models:
        if m["id"] == model:
            return float(m["pricing"]["prompt"]), float(m["pricing"]["completion"])
    return None


def fetch_models() -> list[dict]:
    req = urllib.request.Request("https://openrouter.ai/api/v1/models", headers={"User-Agent": "opportunity-agent-eval"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["data"]


def tokens(recs: dict[str, dict]) -> tuple[int, int]:
    u = [r.get("usage") or {} for r in recs.values()]
    return sum(x.get("input_tokens", 0) for x in u), sum(x.get("output_tokens", 0) for x in u)


def diff(a: dict[str, dict], b: dict[str, dict]) -> list[dict]:
    """Events whose decision differs, with the eligibility findings that differ between the two records."""
    out = []
    for eid in a:
        if eid not in b or decision(a[eid]) == decision(b[eid]):
            continue
        fa = {(f["rule"], f["line_no"]): f for f in ((a[eid].get("gate") or {}).get("eligibility") or {}).get("findings", [])}
        fb = {(f["rule"], f["line_no"]): f for f in ((b[eid].get("gate") or {}).get("eligibility") or {}).get("findings", [])}
        why = [{"rule": k[0], "line": k[1], "a": (fa.get(k) or {}).get("verdict"), "b": (fb.get(k) or {}).get("verdict"),
                "quote": (fa.get(k) or fb.get(k))["quote"][:90]} for k in {*fa, *fb}
               if (fa.get(k) or {}).get("verdict") != (fb.get(k) or {}).get("verdict")]
        out.append({"event_id": eid, "notice_id": a[eid].get("notice_id"), "a": decision(a[eid]), "b": decision(b[eid]),
                    "a_reason": a[eid].get("reason"), "b_reason": b[eid].get("reason"), "why": why})
    return out


def _print_score(title: str, s: dict, recs: dict[str, dict] | None = None) -> None:
    cols = list(next(iter(s["matrix"].values())))
    print(f"{title}: {s['correct']}/{s['total']} = {s['accuracy']:.0%}")
    print("  label\\pred " + " ".join(f"{c:>8}" for c in cols))
    for lab, row in s["matrix"].items():
        print(f"  {lab:<10} " + " ".join(f"{row[c]:>8}" for c in cols))
    for m in s["mismatches"]:
        why = ""
        if recs and m["event_id"] in recs:
            r = recs[m["event_id"]]
            why = (r.get("reason") or r.get("error") or "")[:160]
        print(f"  mismatch {m['event_id']}: label={m['label']} pred={m['pred']} {why}")


def _fixtures():
    notices = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "data" / "notices").glob("*.json")}
    events = [json.loads(ln) for ln in (ROOT / "events" / "replay.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    labels = json.loads((ROOT / "eval" / "labels.json").read_text(encoding="utf-8"))
    return notices, events, labels


def run_model(model: str, out: Path, labels: dict, extra_env: dict | None = None) -> dict:
    """Live replay of both profiles with `model` (in parallel, auto-approve y), then score. Needs OPENROUTER_API_KEY."""
    env = {**os.environ, "OPP_MODEL": model, **(extra_env or {})}
    procs, rid = {}, uuid.uuid4().hex[:6]  # fresh run id: a records file left in --out can never be mistaken for this run
    for p in PROFILES:
        d = out / p
        cmd = [sys.executable, "-m", "oppagent.runner", "--profile", str(ROOT / "data" / f"{p}.json"), "--auto-approve", "y",
               "--workdir", str(d / "work"), "--records-dir", str(d), "--run-id", f"{p}-{rid}"]
        log = (d / "stdout.txt")
        d.mkdir(parents=True, exist_ok=True)
        procs[p] = (subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log.open("wb"), stderr=subprocess.STDOUT), d)
    recs = {}
    for p, (proc, d) in procs.items():
        proc.wait()
        f = d / f"{p}-{rid}.jsonl"
        recs[p] = (load_records(f) if f.exists() else {}, proc.returncode)
    rcs = {p: recs[p][1] for p in PROFILES}
    recs = {p: recs[p][0] for p in PROFILES}
    preds = {p: {e: decision(r) for e, r in recs[p].items()} for p in PROFILES}
    res = {"model": model, "profiles": {}}
    for p in PROFILES:
        s = score(preds[p], labels, p)
        i, o = tokens(recs[p])
        errors = sum(1 for r in recs[p].values() if r.get("error")) + sum(1 for e in labels if e not in recs[p])
        res["profiles"][p] = {**s, "errors": errors or int(bool(rcs[p])),  # missing events and a failed runner are errors too
                              "returncode": rcs[p], "input_tokens": i, "output_tokens": o}
    res["flips"] = flips(preds["profile"], preds["profile_b"], labels)
    try:
        pr = pricing(model, fetch_models())
    except Exception as e:  # pricing is reporting only; the scores stand without it
        print(f"pricing lookup failed: {e}", file=sys.stderr)
        pr = None
    res["pricing_usd_per_token"] = pr
    for p in PROFILES:
        x = res["profiles"][p]
        x["cost_usd"] = (x["input_tokens"] * pr[0] + x["output_tokens"] * pr[1]) if pr else None
    (out / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def _print_run(res: dict) -> None:
    print(f"model {res['model']}  pricing(in,out USD/token)={res['pricing_usd_per_token']} (OpenRouter /api/v1/models)")
    for p, x in res["profiles"].items():
        cost = f"${x['cost_usd']:.4f}" if x["cost_usd"] is not None else "n/a"
        print(f"  {p:<10} acc {x['correct']}/{x['total']} ({x['accuracy']:.0%})  errors {x['errors']}  "
              f"tokens in {x['input_tokens']} out {x['output_tokens']}  cost {cost}")
        for m in x["mismatches"]:
            print(f"     mismatch {m['event_id']}: label={m['label']} pred={m['pred']}")
    f = res["flips"]
    print(f"  flips reproduced {f['reproduced']}/{f['labelled']}  ({', '.join(f['ok'])})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--records")
    ap.add_argument("--labels", default=str(ROOT / "eval" / "labels.json"))
    ap.add_argument("--profile", help="label key: profile | profile_b (default: profile; gate-only: both)")
    ap.add_argument("--gate-only", action="store_true")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"))
    ap.add_argument("--run", action="store_true", help="live replay of both profiles with --model")
    ap.add_argument("--model")
    ap.add_argument("--out", default=str(ROOT / ".scratch" / "compare"))
    a = ap.parse_args(argv)
    labels = json.loads(Path(a.labels).read_text(encoding="utf-8"))

    if a.diff:
        ra, rb = load_records(a.diff[0]), load_records(a.diff[1])
        rows = diff(ra, rb)
        print(f"{len(rows)} events differ between {a.diff[0]} and {a.diff[1]}")
        for r in rows:
            print(f"  {r['event_id']} {r['notice_id']}: {r['a']} -> {r['b']}")
            for w in r["why"]:
                print(f"     {w['rule']} L{w['line']}: {w['a']} -> {w['b']}  \"{w['quote']}\"")
        return 0
    if a.gate_only:
        notices, events, labels = _fixtures()
        today = date.fromisoformat(events[0]["arrived_at"][:10])
        bad = 0
        for key in ([a.profile] if a.profile else PROFILES):
            prof = json.loads((ROOT / "data" / f"{key}.json").read_text(encoding="utf-8"))
            hist = history_mod.load(ROOT / "data" / "history_seed.json")
            preds = gate_only(prof, notices, events, hist, today)
            rep = gate_only_report(preds, labels, key)
            ok = rep["silent_gated"] == rep["silent_labels"] and not rep["act_hold_wrongly_gated"]
            bad += not ok
            print(f"gate-only {key}: silent labels gated {rep['silent_gated']}/{rep['silent_labels']}, "
                  f"act/hold wrongly gated {rep['act_hold_wrongly_gated'] or 'none'} -> {'OK' if ok else 'FAIL'}")
        return 1 if bad else 0
    if a.run:
        from oppagent.agent import DEFAULT_MODEL, _load_env
        _load_env()
        model = a.model or os.getenv("OPP_MODEL") or DEFAULT_MODEL["openrouter"]
        res = run_model(model, Path(a.out) / model.replace("/", "_"), labels)
        _print_run(res)
        return 1 if any(x["errors"] for x in res["profiles"].values()) else 0
    if not a.records:
        ap.error("one of --records, --gate-only, --diff, --run is required")
    recs, key = load_records(a.records), a.profile or "profile"
    _print_score(f"{a.records} [{key}]", score({e: decision(r) for e, r in recs.items()}, labels, key), recs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
