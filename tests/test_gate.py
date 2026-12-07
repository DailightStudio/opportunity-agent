# -*- coding: utf-8 -*-
"""Unit and full-replay tests for oppagent.history and oppagent.gate. Run: python tests/test_gate.py"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent import gate, history as history_mod  # noqa: E402

TODAY = date(2026, 12, 7)


def _load_fixtures():
    prof_a = json.loads((ROOT / "data" / "profile.json").read_text(encoding="utf-8"))
    prof_b = json.loads((ROOT / "data" / "profile_b.json").read_text(encoding="utf-8"))
    hist_seed = history_mod.load(ROOT / "data" / "history_seed.json")
    notices = {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((ROOT / "data" / "notices").glob("*.json"))
    }
    events = [
        json.loads(line)
        for line in (ROOT / "events" / "replay.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    labels = json.loads((ROOT / "eval" / "labels.json").read_text(encoding="utf-8"))
    return prof_a, prof_b, hist_seed, notices, events, labels


def test_history_atomic_save_and_lookup():
    _, _, _, notices, _, _ = _load_fixtures()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "history.json"
        h = history_mod.load(p)
        history_mod.mark_seen(h, notices["ck-202612020036"])
        h["applied"].append("ck-202611270025")
        h["rejected"].append({"id": "wv-112696", "reason": "도메인 부적합", "at": "2026-12-05"})
        history_mod.save(p, h)
        assert not (Path(td) / "history.json.tmp").exists()

        reloaded = history_mod.load(p)
        dup = history_mod.lookup(reloaded, notices["ac-dacon-hitl"])
        assert dup["duplicate_of"] == "ck-202612020036"
        assert history_mod.lookup(reloaded, notices["ck-202611270025"])["applied"] is True
        assert history_mod.lookup(reloaded, notices["wv-112696"])["rejected"] == "도메인 부적합"


def test_gate_matches_all_fixture_labels():
    prof_a, prof_b, hist_seed, notices, events, labels = _load_fixtures()

    for prof_key, prof in (("profile", prof_a), ("profile_b", prof_b)):
        hist = json.loads(json.dumps(hist_seed))
        for ev in events:
            nid = ev["notice_id"]
            res = gate.decide(ev, notices[nid], prof, hist, TODAY, notices_by_id=notices)
            expected_label = labels[ev["event_id"]][prof_key]
            if expected_label == "silent":
                assert res["verdict"] == "silent", (
                    f"{prof_key} {ev['event_id']} ({nid}) expected silent, got {res}"
                )
            else:
                assert res["verdict"] == "escalate", (
                    f"{prof_key} {ev['event_id']} ({nid}) expected escalate for {expected_label}, got {res}"
                )
            history_mod.mark_seen(hist, notices[nid])


def test_age_flip_gate_behavior():
    prof_a, _, hist_seed, _, _, _ = _load_fixtures()
    age_capped = {
        "id": "age-cap-test",
        "title": "청년 AI 개발자 챌린지",
        "organ": "테스트재단",
        "fields": "AI/SW",
        "target": "만 19세~34세",
        "end": "2026-12-30",
        "desc": "L1: 대상 만 19세 이상 34세 이하\nL2: AI 서비스 개발 공모전",
    }
    ev = {"event_id": "evt-age", "arrived_at": "2026-12-07T09:00:00+09:00", "type": "new", "notice_id": "age-cap-test"}

    res_35 = gate.decide(ev, age_capped, prof_a, hist_seed, TODAY)
    assert res_35["verdict"] == "silent" and res_35["reason"] == "age_mismatch"

    prof_28 = dict(prof_a, age=28)
    res_28 = gate.decide(ev, age_capped, prof_28, hist_seed, TODAY)
    assert res_28["verdict"] == "escalate"


def test_gate_edge_cases():
    prof_a, _, hist_seed, notices, _, _ = _load_fixtures()

    # Expired (< today + 3)
    soon = dict(notices["lk-369171"], end="2026-12-09")
    res_soon = gate.decide({"type": "new", "notice_id": soon["id"]}, soon, prof_a, hist_seed, TODAY)
    assert res_soon["verdict"] == "silent" and res_soon["reason"] == "expired_or_too_soon"

    # Off-topic media without profile topic keywords
    media = {
        "id": "photo-only",
        "title": "전국 풍경 사진 공모전",
        "organ": "사진협회",
        "fields": "사진",
        "target": "누구나",
        "end": "2026-12-30",
        "desc": "L1: 아름다운 풍경 사진 출품",
    }
    res_media = gate.decide({"type": "new", "notice_id": media["id"]}, media, prof_a, hist_seed, TODAY)
    assert res_media["verdict"] == "silent" and res_media["reason"] == "off_topic"

    # Correction without decision-relevant changes -> silent "correction without impact"
    corr_noop = {"type": "correction", "notice_id": "wv-112285", "changes": {"note": "오타 수정"}}
    res_noop = gate.decide(corr_noop, notices["wv-112285"], prof_a, hist_seed, TODAY)
    assert res_noop["verdict"] == "silent" and res_noop["reason"] == "correction without impact"


def test_material_correction_on_applied_notice_escalates():
    prof_a, _, hist_seed, notices, _, _ = _load_fixtures()
    hist = history_mod.load(ROOT / "data" / "history_seed.json")
    hist["applied"].append("wv-112285")  # evt-03 was submitted before the correction arrives
    n = notices["wv-112285"]
    mat = {"type": "correction", "notice_id": n["id"], "changes": {"end": "2026-12-28"}}
    res = gate.decide(mat, n, prof_a, hist, TODAY)
    assert res["verdict"] == "escalate", res
    # a correction that changes nothing material stays silent
    for ch, why in (({"note": "오타 수정"}, "correction without impact"), ({"title": n["title"] + " (정정)"}, "already_applied")):
        res = gate.decide({"type": "correction", "notice_id": n["id"], "changes": ch}, n, prof_a, hist, TODAY)
        assert res["verdict"] == "silent" and res["reason"] == why, res
    # a plain new event for an applied notice is still silent
    assert gate.decide({"type": "new", "notice_id": n["id"]}, n, prof_a, hist, TODAY)["reason"] == "already_applied"


if __name__ == "__main__":
    test_history_atomic_save_and_lookup()
    test_gate_matches_all_fixture_labels()
    test_age_flip_gate_behavior()
    test_gate_edge_cases()
    test_material_correction_on_applied_notice_escalates()
    print("test_gate: all passed")
