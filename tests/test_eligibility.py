# -*- coding: utf-8 -*-
"""Unit and fixture tests for oppagent.eligibility. Run: python tests/test_eligibility.py"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent import eligibility  # noqa: E402

TODAY = date(2026, 12, 7)


def _load_profile(name: str) -> dict:
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf-8"))


def _load_notice(nid: str) -> dict:
    return json.loads((ROOT / "data" / "notices" / f"{nid}.json").read_text(encoding="utf-8"))


def test_age_patterns_and_profile_flip():
    prof_a = _load_profile("profile")     # age 35
    prof_b = _load_profile("profile_b")   # age 28

    cases = [
        ("만 19~34세 청년 창업", "L1: 만 19~34세 청년 창업"),
        ("19세 이상 34세 이하", "L1: 19세 이상 34세 이하"),
        ("만 34세 이하 지원", "L1: 만 34세 이하 지원"),
        ("만 35세 미만 지원", "L1: 만 35세 미만 지원"),
        ("1992년 이후 출생자", "L1: 1992년 이후 출생자"),
    ]
    for title, desc in cases:
        notice = {"id": "age-cap", "title": title, "target": "", "desc": desc}
        res_a = eligibility.check(notice, prof_a, today=TODAY)
        res_b = eligibility.check(notice, prof_b, today=TODAY)
        assert res_a["status"] == "ineligible", f"expected ineligible for age 35 on {desc}"
        assert res_a["findings"][0]["line_no"] == 1
        assert res_a["findings"][0]["quote"] == desc[4:]
        assert res_a["findings"][0]["reason"] == "age_mismatch"
        assert res_b["status"] == "eligible", f"expected eligible for age 28 on {desc}"


def test_age_unclear_youth_without_numbers():
    prof_a = _load_profile("profile")
    prof_b = _load_profile("profile_b")
    n = _load_notice("ck-202612030016-noage")
    for prof in (prof_a, prof_b):
        res = eligibility.check(n, prof, today=TODAY)
        assert res["status"] == "unclear"
        assert any(f["rule"] == "age" and f["reason"] == "age_unclear" and f["line_no"] == 3 for f in res["findings"])
        f = next(f for f in res["findings"] if f["rule"] == "age")
        assert f["quote"] == "• 응모 자격 : 청년 (지역 제한 없음)"


def test_region_checks():
    prof_a = _load_profile("profile")     # 서울
    prof_b = _load_profile("profile_b")   # 부산

    for nid in ("ks-176563", "ks-177241"):
        n = _load_notice(nid)
        res_a = eligibility.check(n, prof_a, today=TODAY)
        assert res_a["status"] == "ineligible"
        reg = [f for f in res_a["findings"] if f["rule"] == "region"]
        assert reg and reg[0]["reason"] == "region_mismatch"
        assert reg[0]["line_no"] >= 1 and reg[0]["quote"] in n["desc"]

        res_b = eligibility.check(n, prof_b, today=TODAY)
        assert not [f for f in res_b["findings"] if f["rule"] == "region"]

    # National notice with venue address in Seoul/Anyang must not falsely trigger region mismatch
    for nid in ("ks-179824", "ks-179920"):
        n = _load_notice(nid)
        assert not eligibility.check_region(n, prof_a)
        assert not eligibility.check_region(n, prof_b)


def test_student_onsite_and_fee_checks():
    prof_a = _load_profile("profile")
    prof_b = _load_profile("profile_b")

    # Student-only
    n_stu = _load_notice("ck-superb-bdai")
    res_stu = eligibility.check(n_stu, prof_a, today=TODAY)
    assert res_stu["status"] == "ineligible"
    assert any(f["rule"] == "student" and f["verdict"] == "ineligible" for f in res_stu["findings"])

    # Standalone onsite -> ineligible when onsite_ok=False, eligible when onsite_ok=True
    n_onsite = {"id": "onsite-only", "title": "오프라인 해커톤", "target": "누구나", "desc": "L1: 전 일정 오프라인 현장 참석 필수"}
    assert eligibility.check(n_onsite, prof_a, today=TODAY)["status"] == "ineligible"
    assert eligibility.check(n_onsite, prof_b, today=TODAY)["status"] == "eligible"

    # Preliminary online + offline final -> unclear for onsite_ok=False
    n_hybrid = {"id": "hybrid", "title": "AI 해커톤", "target": "누구나", "desc": "L1: 온라인 예선 후 본선 오프라인 진행"}
    res_hyb = eligibility.check(n_hybrid, prof_a, today=TODAY)
    assert res_hyb["status"] == "unclear"
    assert res_hyb["findings"][0]["rule"] == "onsite" and res_hyb["findings"][0]["line_no"] == 1

    # lk-369171 ("별도 본선 발표 없이") must be eligible
    assert eligibility.check(_load_notice("lk-369171"), prof_a, today=TODAY)["status"] == "eligible"

    # ks-177241 fee unclear for profile_b
    res_177241_b = eligibility.check(_load_notice("ks-177241"), prof_b, today=TODAY)
    assert res_177241_b["status"] == "unclear"
    assert any(f["rule"] == "fee" and f["line_no"] == 7 for f in res_177241_b["findings"])

    # ks-179824 fee unclear for both profiles (and onsite unclear for A, not ineligible)
    for prof in (prof_a, prof_b):
        res_179824 = eligibility.check(_load_notice("ks-179824"), prof, today=TODAY)
        assert res_179824["status"] == "unclear"
        assert any(f["rule"] == "fee" and f["line_no"] == 7 for f in res_179824["findings"])

    # wv-112508 fee unclear, NOT age_mismatch
    for prof in (prof_a, prof_b):
        res_112508 = eligibility.check(_load_notice("wv-112508"), prof, today=TODAY)
        assert res_112508["status"] == "unclear"
        assert [f["rule"] for f in res_112508["findings"]] == ["fee"]
        assert res_112508["findings"][0]["line_no"] == 5


def test_review_f1_to_f6_repros():
    prof_a = _load_profile("profile")     # age 35, 서울, onsite_ok=False
    prof_b = _load_profile("profile_b")   # age 28, 부산, onsite_ok=True

    # F1: national notice + bonus points for Seoul companies must remain eligible for Busan
    n_f1 = {
        "id": "f1", "title": "AI 공모전", "target": "",
        "desc": "L1: 전국 누구나 참가 가능\nL2: 서울 소재 기업은 가점 부여",
    }
    assert eligibility.check(n_f1, prof_b, today=TODAY)["status"] == "eligible"

    # F2: multi-region lists before 소재 (· and ,)
    for sep in ("·", ", "):
        n_f2 = {
            "id": "f2", "title": "동남권 지원사업", "target": "",
            "desc": f"L1: 참가자격: 부산{sep}울산{sep}경남 소재 기업",
        }
        assert eligibility.check(n_f2, prof_b, today=TODAY)["status"] == "eligible"
        assert eligibility.check(n_f2, prof_a, today=TODAY)["status"] == "ineligible"

    # F3: event venue "행사 지역: 서울 코엑스" and venue address without 전국
    n_f3 = {
        "id": "f3", "title": "AI 컨퍼런스", "target": "",
        "desc": "L1: 행사 지역: 서울 코엑스\nL2: 참가자격: 대학생 및 일반",
    }
    assert eligibility.check(n_f3, prof_b, today=TODAY)["status"] == "eligible"
    n_f3_addr = {
        "id": "f3-addr", "title": "창업 지원", "target": "",
        "desc": "L1: 주 소 지: 서울특별시 송파구 중대로 135\nL2: 참가자격: AI 개발자",
    }
    assert eligibility.check(n_f3_addr, prof_b, today=TODAY)["status"] == "eligible"

    # F4: 구/군 preceded by 시도 maps to 시도; 구/군 without 시도 returns unclear
    n_f4 = {
        "id": "f4", "title": "청년 지원", "target": "",
        "desc": "L1: 서울시 강남구 거주 청년 (만 19~39세)",
    }
    assert eligibility.check(n_f4, prof_a, today=TODAY)["status"] == "eligible"
    assert eligibility.check(n_f4, prof_b, today=TODAY)["status"] == "ineligible"

    n_f4_unclear = {
        "id": "f4-unclear", "title": "청년 지원", "target": "",
        "desc": "L1: 강남구 거주 청년 (만 19~39세)",
    }
    res_f4_u = eligibility.check(n_f4_unclear, prof_a, today=TODAY)
    assert res_f4_u["status"] == "unclear"
    assert res_f4_u["findings"][0]["reason"] == "region_unclear"

    # F5: age bounds on separate lines are AND-ed (age 45 fails)
    n_f5 = {
        "id": "f5", "title": "청년 챌린지", "target": "",
        "desc": "L1: 만 19세 이상\nL2: 만 39세 이하",
    }
    prof_45 = dict(prof_a, age=45)
    res_f5 = eligibility.check(n_f5, prof_45, today=TODAY)
    assert res_f5["status"] == "ineligible"
    assert res_f5["findings"][0]["reason"] == "age_mismatch"
    assert eligibility.check(n_f5, prof_a, today=TODAY)["status"] == "eligible"

    # F6: non-eligibility age mentions (guardian consent, award category) must not fail age 35
    n_f6_guardian = {
        "id": "f6-g", "title": "AI 공모전", "target": "",
        "desc": "L1: 참가자격: 제한없음\nL2: 만 14세 미만은 보호자 동의 필요",
    }
    assert eligibility.check(n_f6_guardian, prof_a, today=TODAY)["status"] == "eligible"

    n_f6_award = {
        "id": "f6-a", "title": "AI 공모전", "target": "",
        "desc": "L1: 참가자격: 누구나\nL2: 대상 1팀 500만원, 20세 이하 부문 특별상",
    }
    assert eligibility.check(n_f6_award, prof_a, today=TODAY)["status"] == "eligible"


if __name__ == "__main__":
    test_age_patterns_and_profile_flip()
    test_age_unclear_youth_without_numbers()
    test_region_checks()
    test_student_onsite_and_fee_checks()
    test_review_f1_to_f6_repros()
    print("test_eligibility: all passed")
