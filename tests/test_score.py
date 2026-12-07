# -*- coding: utf-8 -*-
"""Offline tests for eval/score.py: scoring, flips, pricing, diff, gate-only (no key, no network)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]

import score  # noqa: E402

LABELS = {"e1": {"profile": "act", "profile_b": "act"}, "e2": {"profile": "silent", "profile_b": "act"},
          "e3": {"profile": "hold", "profile_b": "hold"}}


def test_decision_and_score_matrix():
    assert [score.decision({"final_action": f}) for f in ("act_submitted", "act_rejected", "hold", "silent", "error")] == \
        ["act", "act", "hold", "silent", "error"]
    s = score.score({"e1": "act", "e2": "silent", "e3": "error"}, LABELS, "profile")
    assert (s["correct"], s["total"]) == (2, 3) and s["matrix"]["hold"]["error"] == 1
    assert s["mismatches"] == [{"event_id": "e3", "label": "hold", "pred": "error"}]
    assert score.score({"e1": "act"}, LABELS, "profile")["matrix"]["silent"]["missing"] == 1


def test_flips_need_both_sides_right():
    a, b = {"e1": "act", "e2": "silent", "e3": "hold"}, {"e1": "act", "e2": "act", "e3": "hold"}
    assert score.flips(a, b, LABELS)["reproduced"] == 1
    assert score.flips(a, dict(b, e2="silent"), LABELS)["reproduced"] == 0


def test_pricing_and_cost_lookup():
    models = [{"id": "m/x", "pricing": {"prompt": "0.000002", "completion": "0.00001"}}]
    assert score.pricing("m/x", models) == (2e-6, 1e-5) and score.pricing("m/none", models) is None
    assert score.tokens({"a": {"usage": {"input_tokens": 5, "output_tokens": 2}}, "b": {}}) == (5, 2)


def test_diff_names_the_changed_finding():
    f = lambda v: {"gate": {"eligibility": {"findings": [{"rule": "age", "line_no": 1, "quote": "만 19~34세", "verdict": v}]}}}  # noqa: E731
    a = {"e": {"final_action": "silent", "notice_id": "n", **f("ineligible")}}
    b = {"e": {"final_action": "act_submitted", "notice_id": "n", **f("eligible")}}
    d = score.diff(a, b)
    assert len(d) == 1 and d[0]["why"] == [{"rule": "age", "line": 1, "a": "ineligible", "b": "eligible", "quote": "만 19~34세"}]
    assert score.diff(a, a) == []


def test_gate_only_is_100_percent_on_silent_labels_for_both_profiles():
    assert score.main(["--gate-only"]) == 0


def test_cli_scores_a_records_file(capsys=None):
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "r.jsonl"
        p.write_text("\n".join(json.dumps({"event_id": e, "final_action": "silent"}) for e in ("evt-06", "evt-07")), encoding="utf-8")
        assert score.main(["--records", str(p), "--profile", "profile"]) == 0


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("test_score: all passed")
