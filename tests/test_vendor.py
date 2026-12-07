# -*- coding: utf-8 -*-
"""Regression asserts for the vendored dedupe + rules modules. Run: python tests/test_vendor.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from oppagent.vendor import dedupe, rules  # noqa: E402


def mk(title, organ="", end="", **kw):
    return dict(title=title, organ=organ, end=end, **kw)


def same(a, b):
    return dedupe.same(dedupe.key(a), dedupe.key(b))


def row(title="공모전", **kw):
    return {"title": title, "target": "", "desc": "", "fields": "", **kw}


def test_dedupe_same():
    A = "[한국수자원공사] 2026 제5회 대국민 K-water AI 경진대회"
    B = "2026 제5회 대국민 K-water AI 경진대회"
    assert dedupe.norm_title(B) == "대국민kwaterai"
    assert same(mk(A), mk(B))                                            # [organ] prefix
    assert same(mk("AI 아이디어 공모전"), mk("AI아이디어공모전"))             # spacing
    assert same(mk("스마트 시티 아이디어 공모전!"), mk("스마트시티 아이디어 공모전"))  # punctuation
    assert same(mk("제2회 서울 데이터 활용 경진대회"), mk("서울 데이터 활용 공모전"))  # suffix word
    long_, short = "매경 AI 광고 공모전 대한민국 AI 광고대상", "대한민국 AI 광고대상"
    assert same(mk(long_, organ="매경미디어"), mk(short, organ="매경미디어그룹"))   # substring needs organ/end support
    assert not same(mk(long_, organ="매경미디어"), mk(short, organ="다른기관"))


def test_dedupe_different():
    assert not same(mk("제4회 K-water AI 경진대회"), mk("제5회 K-water AI 경진대회", organ="수자원공사"))  # other round
    assert not same(mk("2025 K-water AI 경진대회", end="2025-11-30"), mk("2026 K-water AI 경진대회", end="2025-11-30"))  # other year
    assert not same(mk("2026 상반기 청년 창업 아이디어 공모", end="2026-12-20"), mk("2026 하반기 청년 창업 아이디어 공모", end="2026-12-20"))
    assert not same(mk("청년 창업 아이디어 공모 1차 모집", end="2026-12-20"), mk("청년 창업 아이디어 공모 2차 모집", end="2026-12-20"))
    assert not same(mk("AI 공모전"), mk("AI 경진대회 2026"))                 # short titles are not merged
    assert not same(mk(""), mk(""))                                       # empty titles are not merged
    assert same(mk("숏만연구소X칼로데이터 AI 제품광고 공모전", organ="숏만연구소", end="2026-12-15"),
                mk("숏만연구소X칼로데이터 AI 제품광고 공모전(크레딧 무료 지급)", organ="숏만연구소", end="2026-12-14"))  # 1-day end drift


def test_dedupe_merge_run():
    A = "[한국수자원공사] 2026 제5회 대국민 K-water AI 경진대회"
    B = "2026 제5회 대국민 K-water AI 경진대회"
    rows = [dict(mk(A, organ="한국수자원공사"), src="wevity", ix=10, target="일반인"),
            dict(mk("전혀 다른 공모전 이름입니다"), src="wevity", ix=11),
            dict(mk(B, organ="한국수자원공사", end="2026-12-01"), src="linkareer", ix="lk:5", target="")]
    kept, dups = dedupe.merge_run(rows)
    assert [r["ix"] for r in kept] == [10, 11] and [r["ix"] for r in dups] == ["lk:5"]
    assert kept[0]["srcs"] == ["wevity", "linkareer"] and kept[0]["end"] == "2026-12-01" and kept[0]["target"] == "일반인"


def test_rules():
    assert rules.MIN_DDAY == 3
    assert rules._student_only(row(target="대학생"))
    assert rules._student_only(row("전국 대학생 캠퍼스 아이디어톤"))
    assert not rules._student_only(row(target="대학생, 직장인/일반인"))
    assert not rules._student_only(row(target="만 19~39세 청년 (대학생·휴학생 포함)"))
    assert not rules._student_only(row("기타 연주 대학생 대회", target="대학생, 기타")) and rules._student_only(row("기타 연주 대학생 대회"))

    assert rules._region_only(row("2026 강릉시민 아이디어 공모전"))
    assert rules._region_only(row(target="서울시 거주 청년"))
    assert not rules._region_only(row("2026 전 국민 AI 공모전 'AI불씨'"))
    assert not rules._region_only(row("강릉시민 공모전", target="전국 누구나"))
    assert not rules._region_only(row(target="국내외 거주자"))
    assert not rules._region_only(row("민주시민 교육 공모전"))

    assert rules._media_only(row("2026 회기랑길 숏폼 어워즈", fields="사진•영상"))
    assert rules._media_only(row("웹툰 공모전", fields="디자인/캐릭터/웹툰"))     # '웹' in 웹툰 is not KEEP
    assert not rules._media_only(row("2026 AI 영상 공모전", fields="사진•영상"))  # KEEP releases it
    assert not rules._media_only(row(fields="글로벌"))
    assert rules._event(row("종근당 깨노니 가요제")) and not rules._event(row("AI 서포터즈 3기"))

    assert rules._fee(row(price=30000)) and not rules._fee(row(price=0))
    assert rules._fee(row(desc="참가비: 30,000원 입금"))
    assert not rules._fee(row(desc="참가비 무료"))
    assert not rules._fee(row(desc="참가비 30만원 지원"))                      # refund, not a charge
    assert not rules._fee(row(desc="- 기업부 : 법인사업자 참가비 20만원"))        # track-limited fee
    assert rules._fee(row(desc="- 일반부 : 참가비 1만원 - 기업부 : 참가비 20만원"))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    test_dedupe_same()
    test_dedupe_different()
    test_dedupe_merge_run()
    test_rules()
    print("test_vendor: all passed")
