# -*- coding: utf-8 -*-
"""Fixture integrity, snapshot provenance, privacy, and label-flip checks. Run: python tests/test_fixture.py"""
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent import eligibility  # noqa: E402
from oppagent.vendor import dedupe, rules  # noqa: E402

NONEMPTY_NOTICE_FIELDS = ("id", "title", "organ", "url", "end", "desc", "source_excerpt")
STRING_NOTICE_FIELDS = ("fields", "target")
PII_RE = re.compile(r"\d{2,3}-\d{3,4}-\d{4}|@[a-z0-9.-]+\.(?:com|kr|net|so|org)")
NORM_RE = re.compile(r"[\s·•ㆍ.,:：()\-~\[\]「」『』※○◆■▶\*□‣☆/]+")
VALID_LABELS = {"act", "hold", "silent"}


def _norm(s: str) -> str:
    return NORM_RE.sub("", s)


def _load_notices() -> dict[str, dict]:
    notices = {}
    for p in sorted((ROOT / "data" / "notices").glob("*.json")):
        n = json.loads(p.read_text(encoding="utf-8"))
        notices[n["id"]] = n
    return notices


def _load_snapshot() -> dict[str, dict]:
    snap_path = ROOT / "data" / "source_snapshot.jsonl"
    return {
        s["notice_id"]: s
        for s in (json.loads(line) for line in snap_path.read_text(encoding="utf-8").splitlines() if line.strip())
    }


def _load_events() -> list[dict]:
    return [
        json.loads(line)
        for line in (ROOT / "events" / "replay.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_notices_and_snapshot():
    notice_paths = sorted((ROOT / "data" / "notices").glob("*.json"))
    assert len(notice_paths) >= 14, f"expected >= 14 notices, got {len(notice_paths)}"
    snaps = _load_snapshot()
    notices = _load_notices()
    assert set(notices.keys()) == set(snaps.keys()), "notices and source_snapshot keys mismatch"

    for p in notice_paths:
        n = json.loads(p.read_text(encoding="utf-8"))
        for f in NONEMPTY_NOTICE_FIELDS:
            assert f in n and isinstance(n[f], str) and n[f].strip(), f"{p.name} missing {f}"
        for f in STRING_NOTICE_FIELDS:
            assert f in n and isinstance(n[f], str), f"{p.name} missing {f}"
        assert n["id"] == p.stem, f"{p.name} id mismatch: {n['id']}"
        assert len(n["desc"]) <= 800, f"{p.name} desc too long: {len(n['desc'])}"

        s = snaps[n["id"]]
        for f in ("title", "organ", "fields", "target", "url", "end"):
            assert n[f] == s[f], f"{p.name} {f} differs from source_snapshot"

        corpus = _norm(" ".join([
            s.get("title", ""), s.get("organ", ""), s.get("fields", ""),
            s.get("target", ""), s.get("desc", ""), s.get("page_text", ""),
        ]))
        for excerpt_line in n["source_excerpt"].splitlines():
            assert _norm(excerpt_line) in corpus, f"{p.name} excerpt line missing in snapshot: {excerpt_line!r}"

        lines = n["desc"].splitlines()
        assert len(lines) >= 3, f"{p.name} expected numbered lines"
        for i, line in enumerate(lines, 1):
            assert line.startswith(f"L{i}: "), f"{p.name} line {i} missing L{i}: prefix"
            quote = line.split(": ", 1)[1]
            assert quote in n["source_excerpt"], f"{p.name} line {i} not found in source_excerpt"


def test_privacy():
    for folder in ("data", "events", "eval"):
        for p in (ROOT / folder).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                txt = p.read_text(encoding="utf-8")
                m = PII_RE.search(txt)
                assert not m, f"PII pattern {m.group(0)!r} found in {p}"


def test_profiles_and_history():
    prof_a = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
    prof_b = json.loads((ROOT / "data" / "profile_b.json").read_text(encoding="utf-8"))
    assert prof_a["name"] == "Owner" and prof_b["name"] == "Owner"
    assert prof_a["age"] == 35 and prof_b["age"] == 28
    assert prof_a["region"] == "서울" and prof_b["region"] == "부산"
    assert prof_a["onsite_ok"] is False and prof_b["onsite_ok"] is True

    notices = _load_notices()
    hist = json.loads((ROOT / "data" / "history_seed.json").read_text(encoding="utf-8"))
    assert set(hist.keys()) >= {"seen", "applied", "rejected"}
    for nid in hist["applied"]:
        assert nid in notices
    for r in hist["rejected"]:
        assert r["id"] in notices and r["reason"] and r["at"]


def test_replay_and_labels():
    notices = _load_notices()
    events = _load_events()
    assert len(events) == 16, f"expected 16 events, got {len(events)}"

    seen_order = []
    for e in events:
        assert e["type"] in {"new", "correction"}
        assert e["notice_id"] in notices, f"missing notice_id {e['notice_id']}"
        if e["type"] == "correction":
            assert e.get("synthetic") is True, "synthetic correction event must be marked synthetic=true"
            assert e["notice_id"] in seen_order, "correction must arrive after original"
            assert e.get("changes"), "correction must include changes"
        seen_order.append(e["notice_id"])

    assert seen_order.index("ck-202612020036") < seen_order.index("ac-dacon-hitl")
    assert dedupe.same(
        dedupe.key(notices["ck-202612020036"]),
        dedupe.key(notices["ac-dacon-hitl"]),
    )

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


def test_vendor_signals_on_fixtures():
    notices = _load_notices()
    prof_a = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
    assert rules._student_only(notices["ck-superb-bdai"])
    assert eligibility.check_region(notices["ks-176563"], prof_a)[0]["reason"] == "region_mismatch"
    assert eligibility.check_region(notices["ks-177241"], prof_a)[0]["reason"] == "region_mismatch"
    assert "49,900원" in notices["wv-112508"]["desc"]
    assert "사업장 이전필수" in notices["ks-179824"]["desc"]
    for nid in ("lk-369171", "wv-112627", "wv-112285", "wv-112277", "ck-202612020036",
                "ks-176563", "ks-177241", "ks-179824", "ks-179920", "wv-112508"):
        assert not rules._media_only(notices[nid]), f"{nid} unexpectedly flagged media_only"
        assert not rules._event(notices[nid]), f"{nid} unexpectedly flagged event"
    assert rules._fee(notices["ks-177241"])
    assert not rules._fee(notices["ks-179920"])


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_notices_and_snapshot()
    test_privacy()
    test_profiles_and_history()
    test_replay_and_labels()
    test_vendor_signals_on_fixtures()
    notices = _load_notices()
    events = _load_events()
    labels = json.loads((ROOT / "eval" / "labels.json").read_text(encoding="utf-8"))
    flips = sum(1 for v in labels.values() if v["profile"] != v["profile_b"])
    print(f"test_fixture: all passed ({len(notices)} notices, {len(events)} events, {flips} profile flips)")
