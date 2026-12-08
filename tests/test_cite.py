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


# --- numbers must come from the cited lines; computed lines use [알림일]; the runtime and the CLI share this check ---
WV = "wv-112285"


def _wv():
    return json.loads((ROOT / "data" / "notices" / f"{WV}.json").read_text(encoding="utf-8"))


def test_invented_figures_are_citation_violations():
    # root cause: validate() only compared line numbers and quotes, so "80% 단축" tagged [L2] passed (L2 has no such figure)
    lines, ev = cite.notice_lines(_wv()), [{"line": 2, "quote": "3분 이내 영상"}, {"line": 6, "quote": "온라인으로 접수"}]
    for bad in ("- **회의록 자동화**: AI STT + 요약 모델로 회의 기록 시간을 80% 단축 [L2]",
                "- **성과**: 월 매출 30% 증가, 업무 시간 40% 절감 [L2]",
                "- **챗봇 도입**: 고객 문의에 실시간 응답하여 응대 시간 90% 감소 [L2]",
                "- **웹앱 개발 보조**: AI 코드 생성/리뷰로 개발 속도 2배 향상 [L2]"):
        probs = cite.validate(bad, lines, ev)
        assert any("not in cited line" in p for p in probs), (bad, probs)
    assert cite.validate("3분 이내 영상에 위 내용을 담고, 접수 양식에 상세 기재 예정입니다. [L2][L6]", lines, ev) == []
    assert cite.validate("- [ ] 기간: 2026-11-23(월) 09:00 ~ 2026-12-20(일) 24:00 [L5]", lines, [{"line": 5, "quote": "12월 20일(일) 24:00"}]) == []


def test_number_match_ignores_commas_spaces_and_checks_units():
    ev = [{"line": 9, "quote": "참가비 10000"}]
    assert cite.validate("참가비 10,000 원 [L9]", {9: "참가비 10000원"}, ev) == []
    assert cite.validate("상금 100만 원 [L9]", {9: "상금 100만원"}, [{"line": 9, "quote": "상금 100만원"}]) == []
    assert cite.validate("정원 80명 [L9]", {9: "참가비 80%"}, [{"line": 9, "quote": "참가비 80%"}]), "same digits with another unit are not the same figure"
    assert cite.validate("8명 [L9]", {9: "참가비 180명"}, [{"line": 9, "quote": "참가비 180명"}]), "a number inside a longer number is not a match"
    assert cite.validate("1. 접수 [L9]", {9: "접수"}, [{"line": 9, "quote": "접수"}]) == []  # list marker is not a figure
    dotted = {3: "일시: 2026.12.07(월) 20:00 ~ 12.21(월) 20:00 제출 마감"}  # live run: "12월 21일 20시" was rejected against "12.21" read as a decimal
    ev3 = [{"line": 3, "quote": "제출 마감"}]
    assert cite.validate("제출 마감은 12월 21일 20시입니다. [L3]", dotted, ev3) == []
    assert cite.validate("제출 마감은 12월 22일 20시입니다. [L3]", dotted, ev3), "a day that is not in the line is still a violation"
    ymd = {4: "접수: ~2026.12.20 (game.saaskr.com 에 게임을 공개하면 자동 후보, 참가비 없음)"}  # 3-part date: the day was lost to the decimal rule
    assert cite.validate("접수 마감은 2026년 12월 20일입니다. [L4]", ymd, [{"line": 4, "quote": "접수: ~2026.12.20"}]) == []
    assert cite.validate("접수 마감은 2026년 12월 21일입니다. [L4]", ymd, [{"line": 4, "quote": "접수: ~2026.12.20"}])


def test_uncited_first_line_of_a_paragraph_is_flagged():
    draft = "1인 개발자로서 AI를 도입한 사례를 제출합니다.  \n회의록 정리 자동화와 챗봇을 다룹니다. [L2]\n"
    probs = cite.validate(draft, cite.notice_lines(_wv()), [{"line": 2, "quote": "3분 이내 영상"}])
    assert len(probs) == 1 and probs[0].startswith("uncited line: '1인 개발자로서")


def test_reminder_tag_marks_a_computed_line_and_must_carry_the_date():
    notice = _wv()
    line = "- [ ] **알림일**: 2026-12-17 (목) — 마감 3일 전 [알림일]"
    assert cite.remind_date(notice) == "2026-12-17" and cite.remind_date({}) is None
    assert cite.validate(line, cite.notice_lines(notice), [], "2026-12-17") == []
    assert cite.validate(line.replace("12-17", "12-18"), cite.notice_lines(notice), [], "2026-12-17"), "wrong date"
    assert cite.validate(line, cite.notice_lines(notice), [], None), "no deadline, nothing to remind"


def test_check_files_reports_missing_and_prefixes_the_file(tmp_path):
    (tmp_path / "draft.md").write_text("# t\n지어낸 80% [L2]\n", encoding="utf-8")
    probs = cite.check_files(tmp_path, _wv())
    assert any(p.startswith("draft.md: number 80%") for p in probs) and "checklist.md: missing" in probs


def test_committed_records_have_no_violations():
    # the doc says cite.py reports zero violations over records/*-files; this runs the same CLI
    assert cite.main([str(ROOT / "records")]) == 0
