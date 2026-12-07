# -*- coding: utf-8 -*-
"""Fixture integrity, privacy, and label-flip checks. Run: python tests/test_fixture.py"""
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from oppagent.vendor import dedupe, rules  # noqa: E402

REQUIRED_NOTICE_FIELDS = ("id", "title", "organ", "url", "end", "target", "desc", "source_excerpt")
PII_RE = re.compile(r"\d{2,3}-\d{3,4}-\d{4}|@[a-z0-9.-]+\.(?:com|kr|net|so|org)")
VALID_LABELS = {"act", "hold", "silent"}

notices = {}
notice_paths = sorted((ROOT / "data" / "notices").glob("*.json"))
assert len(notice_paths) >= 14, f"expected >= 14 notices, got {len(notice_paths)}"

for p in notice_paths:
    n = json.loads(p.read_text(encoding="utf-8"))
    for f in REQUIRED_NOTICE_FIELDS:
        assert f in n and isinstance(n[f], str) and n[f].strip(), f"{p.name} missing {f}"
    assert n["id"] == p.stem, f"{p.name} id mismatch: {n['id']}"
    assert len(n["desc"]) <= 800, f"{p.name} desc too long: {len(n['desc'])}"
    lines = n["desc"].splitlines()
    assert len(lines) >= 3, f"{p.name} expected numbered lines"
    for i, line in enumerate(lines, 1):
        assert line.startswith(f"L{i}: "), f"{p.name} line {i} missing L{i}: prefix"
        quote = line.split(": ", 1)[1]
        assert quote in n["source_excerpt"], f"{p.name} line {i} not found in source_excerpt"
    notices[n["id"]] = n

# Privacy checks across data/, events/, eval/
for folder in ("data", "events", "eval"):
    for p in (ROOT / folder).rglob("*"):
        if p.is_file():
            txt = p.read_text(encoding="utf-8")
            m = PII_RE.search(txt)
            assert not m, f"PII pattern {m.group(0)!r} found in {p}"

# Profile checks
prof_a = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
prof_b = json.loads((ROOT / "data" / "profile_b.json").read_text(encoding="utf-8"))
assert prof_a["name"] == "Owner" and prof_b["name"] == "Owner"
assert prof_a["age"] == 35 and prof_b["age"] == 28
assert prof_a["region"] == "서울" and prof_b["region"] == "부산"
assert prof_a["onsite_ok"] is False and prof_b["onsite_ok"] is True

# History seed checks
hist = json.loads((ROOT / "data" / "history_seed.json").read_text(encoding="utf-8"))
assert set(hist.keys()) >= {"seen", "applied", "rejected"}
for nid in hist["applied"]:
    assert nid in notices
for r in hist["rejected"]:
    assert r["id"] in notices and r["reason"] and r["at"]

# Replay event stream checks
events = [
    json.loads(line)
    for line in (ROOT / "events" / "replay.jsonl").read_text(encoding="utf-8").splitlines()
    if line.strip()
]
assert len(events) == 15, f"expected 15 events, got {len(events)}"

seen_order = []
for e in events:
    assert e["type"] in {"new", "correction"}
    assert e["notice_id"] in notices, f"missing notice_id {e['notice_id']}"
    if e["type"] == "correction":
        assert e.get("synthetic") is True, "synthetic correction event must be marked synthetic=true"
        assert e["notice_id"] in seen_order, "correction must arrive after original"
        assert e.get("changes"), "correction must include changes"
    seen_order.append(e["notice_id"])

# Duplicate arrives after its original and matches vendored dedupe
assert seen_order.index("ck-202612020036") < seen_order.index("ac-dacon-hitl")
assert dedupe.same(
    dedupe.key(notices["ck-202612020036"]),
    dedupe.key(notices["ac-dacon-hitl"]),
)

# Vendored rules sanity on key fixture notices
assert rules._student_only(notices["ck-superb-bdai"])
assert rules._region_only(notices["ks-176563"])
assert rules._fee(notices["wv-112508"])
assert not rules._media_only(notices["wv-112508"])
assert not rules._student_only(notices["lk-367508"])
assert not rules._media_only(notices["lk-367508"])
assert not rules._region_only(notices["lk-367508"])
assert not rules._fee(notices["lk-367508"])
assert not rules._fee(notices["ks-179920"])
assert not rules._region_only(notices["ks-179920"])

# Eval labels checks
labels = json.loads((ROOT / "eval" / "labels.json").read_text(encoding="utf-8"))
event_ids = [e["event_id"] for e in events]
assert set(labels.keys()) == set(event_ids), "labels keys mismatch replay event_ids"
flips = 0
for eid in event_ids:
    entry = labels[eid]
    assert entry["profile"] in VALID_LABELS and entry["profile_b"] in VALID_LABELS
    if entry["profile"] != entry["profile_b"]:
        flips += 1
assert flips >= 3, f"expected >= 3 flips between profiles, got {flips}"

by_eid = {e["event_id"]: e for e in events}
for eid, entry in labels.items():
    ev = by_eid[eid]
    if ev["type"] == "new" and "act" in (entry["profile"], entry["profile_b"]):
        arrived = date.fromisoformat(ev["arrived_at"][:10])
        end_dt = date.fromisoformat(notices[ev["notice_id"]]["end"])
        assert (end_dt - arrived).days >= 7, f"{eid} ({ev['notice_id']}) deadline < 7 days away"

print(f"test_fixture: all passed ({len(notices)} notices, {len(events)} events, {flips} profile flips)")
