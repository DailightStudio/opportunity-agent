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


if __name__ == "__main__":
    test_age_patterns_and_profile_flip()
    test_age_unclear_youth_without_numbers()
    test_region_checks()
    test_student_onsite_and_fee_checks()
    print("test_eligibility: all passed")
