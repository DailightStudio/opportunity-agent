# -*- coding: utf-8 -*-
"""Offline tests for the citation checker."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent import cite  # noqa: E402

NID = "lk-369171"


def _notice():
    return json.loads((ROOT / "data" / "notices" / f"{NID}.json").read_text(encoding="utf-8"))


def test_cite_validate():
    lines = cite.notice_lines(_notice())
    assert lines[6] == "대상 제한 없음" and "2026 LangChain" in lines[0]
    ev = [{"line": 6, "quote": "대상  제한 없음"}]
    assert cite.validate("# t\n사실 [L6]\n", lines, ev) == []
    assert any("does not exist" in p for p in cite.validate("x [L99]", lines, ev))
    assert any("no evidence" in p for p in cite.validate("x [L3]", lines, ev))
    assert any("uncited" in p for p in cite.validate("인용 없음", lines, ev))
    assert any("not found" in p for p in cite.validate("x [L6]", lines, [{"line": 6, "quote": "없는 문구"}]))


def test_empty_or_tiny_quote_is_rejected():
    lines = cite.notice_lines(_notice())
    for q in ("", "   ", "대", "대상"):
        probs = cite.validate("x [L6]", lines, [{"line": 6, "quote": q}])
        assert any("too short" in p for p in probs), (q, probs)
    assert cite.validate("x [L6]", {6: "무료"}, [{"line": 6, "quote": "무료"}]) == []  # whole short line is fine
