# -*- coding: utf-8 -*-
"""Deterministic eligibility checks against a user profile with line-level evidence."""
from __future__ import annotations

from datetime import date
import re

from oppagent.vendor import rules

_LINE_PREFIX_RE = re.compile(r"^L(\d+):\s*(.*)$")

# Age patterns
_AGE_RANGE_RE = re.compile(
    r"(?:만\s*)?(\d{1,2})\s*세\s*이상\s*(?:[~\-～]\s*)?(?:만\s*)?(\d{1,2})\s*세(?:\s*(이하|미만|까지))?"
    r"|(?:만\s*)?(\d{1,2})\s*세?\s*[~\-～]\s*(?:만\s*)?(\d{1,2})\s*세(?:\s*(이상|이하|미만|까지))?"
)
_AGE_MIN_RE = re.compile(r"(?:만\s*)?(\d{1,2})\s*세\s*이상")
_AGE_MAX_INC_RE = re.compile(r"(?:만\s*)?(\d{1,2})\s*세\s*(?:이하|까지)")
_AGE_MAX_EXC_RE = re.compile(r"(?:만\s*)?(\d{1,2})\s*세\s*미만")
_BIRTH_RANGE_RE = re.compile(r"((?:19|20)\d{2})\s*[~\-～]\s*((?:19|20)\d{2})\s*년\s*생")
_BIRTH_AFTER_RE = re.compile(r"((?:19|20)\d{2})\s*년(?:\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?)?\s*이후\s*출생")
_BIRTH_BEFORE_RE = re.compile(r"((?:19|20)\d{2})\s*년(?:\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?)?\s*이전\s*출생")

# Region mapping (canonical short name)
_SIDO_CANON: dict[str, str] = {
    "서울": "서울", "서울시": "서울", "서울특별시": "서울",
    "부산": "부산", "부산시": "부산", "부산광역시": "부산",
    "대구": "대구", "대구시": "대구", "대구광역시": "대구",
    "인천": "인천", "인천시": "인천", "인천광역시": "인천",
    "광주": "광주", "광주시": "광주", "광주광역시": "광주",
    "대전": "대전", "대전시": "대전", "대전광역시": "대전",
    "울산": "울산", "울산시": "울산", "울산광역시": "울산",
    "세종": "세종", "세종시": "세종", "세종특별자치시": "세종",
    "경기": "경기", "경기도": "경기",
    "강원": "강원", "강원도": "강원", "강원특별자치도": "강원",
    "충북": "충북", "충청북도": "충북",
    "충남": "충남", "충청남도": "충남",
    "전북": "전북", "전라북도": "전북", "전북특별자치도": "전북",
    "전남": "전남", "전라남도": "전남",
    "경북": "경북", "경상북도": "경북",
    "경남": "경남", "경상남도": "경남",
    "제주": "제주", "제주도": "제주", "제주특별자치도": "제주",
    "수도권": "수도권",
}
_SIDO_ALT = "|".join(sorted(_SIDO_CANON.keys(), key=len, reverse=True))
_SOJAE_SEP = r"(?:\s*(?:[·•ㆍ,/]|및|또는|혹은|와|과)\s*)"
_SOJAE_RE = re.compile(
    rf"(?P<locs>(?:{_SIDO_ALT})(?:{_SOJAE_SEP}(?:{_SIDO_ALT}))*)\s*소재"
)
# Structured source field "지역 부산광역시" (colon-less) is a hard region; "지역: ..." (colon) is free text -> unclear.
_REGION_LABEL_RE = re.compile(
    rf"^(?:[•▶■○◆□\-*]\s*)?지역(?P<colon>\s*[:：])?\s*(?P<loc>{_SIDO_ALT})(?!\s*(?:코엑스|킨텍스|벡스코|컨벤션|전시장|강당|홀))"
)
_REGION_CITIZEN_RE = re.compile(
    rf"(?P<locs>(?:{_SIDO_ALT})(?:{_SOJAE_SEP}(?:{_SIDO_ALT}))*)(?:시민|도민|\s*(?:내\s*)?거주)"
)

# Only lines with these labels (or the notice `target`) may produce an ineligible verdict.
_ELIG_LABEL_RE = re.compile(
    r"^(?:[•▶■○◆□\-*]\s*)?(?:"
    r"(?:참가|지원|응모|신청)\s*자격(?:\s*(?:요건|기준))?"
    r"|자격(?:\s*(?:요건|기준))?"
    r"|(?:참가|지원|응모|신청)\s*대상"
    r"|대상\s*연령"
    r"|대상(?!\s*[:：]?\s*(?:\(|(?:\d+\s*(?:팀|명|인|작|점|건|개|원|만\s*원))|상금|훈격|수상))"
    r")\s*(?:[:：]|(?=\s|$))"
)
# "청년부: 만 19~39세" style track lines count as eligibility lines for age only.
_TRACK_LABEL_RE = re.compile(r"^(?:[•▶■○◆□\-*]\s*)?[^\n:：/]{1,20}?(?:부|부문|리그|트랙)\s*[:：]")
_TRACK_ANY_RE = re.compile(r"(?:부|부문|리그|트랙)(?=\s|[:：(])")
# 소재 line with an escape hatch (또는 일반인/전국/개인) or an exclusion is not a hard requirement.
_REGION_HEDGE_RE = re.compile(r"(?:또는|혹은|및|이나|거나)\s*[^,;]*?(?:일반인|누구나|전국|개인)|제외")
_BONUS_PAREN_RE = re.compile(r"\([^)]*(?:가점|우대|우선\s*(?:선발|지원|혜택))(?!\s*없음)[^)]*\)")
_BONUS_CLAUSE_RE = re.compile(r"(?:가점|우대|우선\s*(?:선발|지원|혜택))(?!\s*없음)")

# Onsite: only signals on lines about 본선/발표/참석/행사/심사 count; never ineligible.
_ONSITE_RE = re.compile(r"오프라인|현장|(?<!비)대면|본선[^\n.]*?(?:참석|진행)")
_ONSITE_CTX_RE = re.compile(r"본선|발표|참석|행사|심사|면접|평가")
_ONSITE_OPTIONAL_RE = re.compile(r"선택|자율|희망자|불참")
_ONSITE_NEG_RE = re.compile(r"본선\s*(?:발표\s*)?없이")
_PRELIM_ONLINE_RE = re.compile(r"온라인\s*(?:예선|개발|심사|접수|진행)|서면\s*(?:심사|평가)")
_PRESENTATION_RE = re.compile(r"(?:2차|최종)\s*발표\s*(?:평가|심사)")

# Fee patterns beyond vendor rules.FEE (rent/maintenance/usage/self-pay fees)
_EXTRA_FEE_RE = re.compile(
    r"(?:입주\s*비용|임대료|일반\s*관리비|관리비|사용료|참가비|등록비|수강료|숙박비|식비|재료비|교재비|보증금|예치금)\s*[:：]?\s*[^\n]*?\d[\d,]*(?:\s*만)?\s*원"
    r"|월\s*\d[\d,]*\s*만?\s*원\s*/\s*인당"
)
_SELF_PAY_FEE_RE = re.compile(
    r"\d[\d,]*(?:\s*만)?\s*원[^\n/]{0,25}(?:본인|개인|참가자|팀)\s*부담"
    r"|(?:본인|개인|참가자|팀)\s*부담[^\n/]{0,25}\d[\d,]*(?:\s*만)?\s*원"
    r"|\d[\d,]*(?:\s*만)?\s*원[^\n/]{0,15}자부담"
)
# Refund only on a condition (완주 시 환급) is still a fee up front.
_CONDITIONAL_REFUND_RE = re.compile(r"(?:완주|수상|수료|이수|합격|참여|참가|출석|제출|통과|기준)[^\n]{0,10}시\s*환급")
_AMOUNT_RE = re.compile(r"\d[\d,]*(?:\s*만)?\s*원")
_FEE_FREE_WORDS_RE = re.compile(r"무료|없음|지원|면제")
_FEE_SEG_SPLIT_RE = re.compile(r"\s+/\s+|[;|]")


def _iter_sources_with_kind(notice: dict) -> list[tuple[int, str, str]]:
    """Return (line_no, text, kind) tuples from desc first, then target and title."""
    sources: list[tuple[int, str, str]] = []
    for idx, raw in enumerate((notice.get("desc") or "").splitlines(), 1):
        m = _LINE_PREFIX_RE.match(raw)
        if m:
            sources.append((int(m.group(1)), m.group(2), "desc"))
        elif raw.strip():
            sources.append((idx, raw, "desc"))
    if notice.get("target"):
        sources.append((0, notice["target"], "target"))
    if notice.get("title"):
        sources.append((0, notice["title"], "title"))
    return sources


def _iter_sources(notice: dict) -> list[tuple[int, str]]:
    """Return (line_no, text) pairs from desc first, then target and title."""
    return [(ln, txt) for ln, txt, _ in _iter_sources_with_kind(notice)]


def _norm_region(token: str) -> str:
    t = (token or "").strip()
    if t in _SIDO_CANON:
        return _SIDO_CANON[t]
    for k, v in _SIDO_CANON.items():
        if t.startswith(k):
            return v
    return t


def _region_matches(required_token: str, profile_region: str) -> bool:
    req = _norm_region(required_token)
    prof = _norm_region(profile_region)
    if req == "수도권":
        return prof in {"서울", "인천", "경기"}
    return req == prof


def _is_elig_line(text: str, kind: str, tracks: bool = False) -> bool:
    if kind == "target":
        return True
    return kind == "desc" and bool(_ELIG_LABEL_RE.match(text) or (tracks and _TRACK_LABEL_RE.match(text)))


def _strip_bonus(text: str) -> str:
    """Drop bonus/우대 parentheses and comma clauses; keep the rest of the line."""
    text = _BONUS_PAREN_RE.sub("", text)
    if _BONUS_CLAUSE_RE.search(text):
        text = ", ".join(seg for seg in re.split(r"[;,]", text) if not _BONUS_CLAUSE_RE.search(seg))
    return text


def check_region(notice: dict, profile: dict) -> list[dict]:
    """Check region restrictions across title, target, and desc against profile.region."""
    if rules.OPEN_REGION.search(notice.get("target") or ""):
        return []
    sources = [(ln, txt, kind, _is_elig_line(txt, kind)) for ln, txt, kind in _iter_sources_with_kind(notice)]
    full_text = f"{notice.get('title') or ''} {notice.get('target') or ''} {notice.get('desc') or ''}"
    has_elig_sojae = any(elig and _SOJAE_RE.search(_strip_bonus(text)) for _, text, _, elig in sources)
    if rules.NATIONAL.search(full_text) and not has_elig_sojae:
        return []

    prof_region = (profile.get("region") or "").strip()
    matched_tokens: list[tuple[int, str, str]] = []  # (line_no, quote, region_token)
    unclear_hits: list[tuple[int, str]] = []

    for line_no, text, kind, elig in sources:
        if kind == "desc":
            for m in _REGION_LABEL_RE.finditer(text):
                if m.group("colon"):
                    unclear_hits.append((line_no, text))
                else:
                    matched_tokens.append((line_no, text, m.group("loc")))
        if not elig:
            continue
        ctext = _strip_bonus(text)
        if _REGION_HEDGE_RE.search(ctext) and (_SOJAE_RE.search(ctext) or _REGION_CITIZEN_RE.search(ctext)):
            unclear_hits.append((line_no, text))
            continue
        for m in _SOJAE_RE.finditer(ctext):
            for loc in re.findall(_SIDO_ALT, m.group("locs")):
                matched_tokens.append((line_no, text, loc))
        for m in _REGION_CITIZEN_RE.finditer(ctext):
            for loc in re.findall(_SIDO_ALT, m.group("locs")):
                matched_tokens.append((line_no, text, loc))
        for m in rules.REGION.finditer(ctext):
            tok = m.group(0)
            if "소재" in tok:
                continue
            canon = _norm_region(tok)
            if canon in _SIDO_CANON.values():
                matched_tokens.append((line_no, text, tok))
            else:
                earlier = re.findall(_SIDO_ALT, ctext[:m.start()])
                if earlier:
                    matched_tokens.append((line_no, text, earlier[-1]))
                else:
                    unclear_hits.append((line_no, text))

    if matched_tokens:
        if any(_region_matches(tok, prof_region) for _, _, tok in matched_tokens):
            return []
        line_no, quote, _ = matched_tokens[0]
        return [{
            "rule": "region",
            "line_no": line_no,
            "quote": quote,
            "verdict": "ineligible",
            "reason": "region_mismatch",
        }]

    if unclear_hits:
        line_no, quote = unclear_hits[0]
        return [{
            "rule": "region",
            "line_no": line_no,
            "quote": quote,
            "verdict": "unclear",
            "reason": "region_unclear",
        }]
    return []


def _eval_age_constraints(text: str, age: int, ref_year: int) -> list[bool]:
    """Evaluate all explicit age/birth-year tracks on a line against age."""
    results: list[bool] = []
    consumed_spans: list[tuple[int, int]] = []
    birth_year = ref_year - age

    for m in _AGE_RANGE_RE.finditer(text):
        if m.group(1) is not None:
            lo, hi, op = int(m.group(1)), int(m.group(2)), m.group(3)
        else:
            lo, hi, op = int(m.group(4)), int(m.group(5)), m.group(6)
        ok = (lo <= age < hi) if op == "미만" else (lo <= age <= hi)
        results.append(ok)
        consumed_spans.append(m.span())

    def _overlaps(span: tuple[int, int]) -> bool:
        return any(s <= span[0] and span[1] <= e for s, e in consumed_spans)

    for m in _AGE_MIN_RE.finditer(text):
        if not _overlaps(m.span()):
            results.append(age >= int(m.group(1)))
    for m in _AGE_MAX_INC_RE.finditer(text):
        if not _overlaps(m.span()):
            results.append(age <= int(m.group(1)))
    for m in _AGE_MAX_EXC_RE.finditer(text):
        if not _overlaps(m.span()):
            results.append(age < int(m.group(1)))
    for m in _BIRTH_RANGE_RE.finditer(text):
        y1, y2 = int(m.group(1)), int(m.group(2))
        results.append(min(y1, y2) <= birth_year <= max(y1, y2))
    for m in _BIRTH_AFTER_RE.finditer(text):
        results.append(birth_year >= int(m.group(1)))
    for m in _BIRTH_BEFORE_RE.finditer(text):
        results.append(birth_year <= int(m.group(1)))

    return results


def _check_age(notice: dict, profile: dict, ref_year: int) -> list[dict]:
    age = profile.get("age")
    if age is None:
        return []

    # (line_no, quote, passed, one_sided): one-sided bounds on separate lines are AND-ed,
    # two-sided ranges and 부문-labeled lines are alternative tracks (any may pass).
    hits: list[tuple[int, str, bool, bool]] = []
    for line_no, text, kind in _iter_sources_with_kind(notice):
        if not _is_elig_line(text, kind, tracks=True):
            continue
        ctext = _strip_bonus(text)
        evals = _eval_age_constraints(ctext, int(age), ref_year)
        if evals:
            one_sided = not (_AGE_RANGE_RE.search(ctext) or _BIRTH_RANGE_RE.search(ctext) or _TRACK_ANY_RE.search(ctext))
            hits.append((line_no, text, any(evals), one_sided))

    if hits:
        failing = [h for h in hits if h[3] and not h[2]]
        tracks = [h for h in hits if not h[3]]
        if not failing and tracks and not any(h[2] for h in tracks):
            failing = [tracks[0]]
        if failing:
            return [{
                "rule": "age",
                "line_no": failing[0][0],
                "quote": failing[0][1],
                "verdict": "ineligible",
                "reason": "age_mismatch",
            }]
        return []

    # Age numbers only on non-eligibility lines (e.g. 부문 tables): leave to the agent, not a youth guess.
    if any(_eval_age_constraints(_strip_bonus(t), int(age), ref_year) for _, t in _iter_sources(notice)):
        return []

    # No explicit age numbers anywhere; "청년" in target/desc is ambiguous.
    youth_lines = [(ln, t) for ln, t in _iter_sources(notice) if ln > 0 and "청년" in _strip_bonus(t)]
    if youth_lines:
        elig_kw = re.compile(r"자격|대상|모집|참가|응모|제한")
        best = next((lt for lt in youth_lines if elig_kw.search(lt[1])), youth_lines[0])
        return [{
            "rule": "age",
            "line_no": best[0],
            "quote": best[1],
            "verdict": "unclear",
            "reason": "age_unclear",
        }]
    if "청년" in _strip_bonus(notice.get("target") or ""):
        return [{
            "rule": "age",
            "line_no": 0,
            "quote": notice["target"],
            "verdict": "unclear",
            "reason": "age_unclear",
        }]
    return []


def _check_student(notice: dict, profile: dict) -> list[dict]:
    if profile.get("student") or not rules._student_only(notice):
        return []
    # An eligibility line that opens the door (일반인/누구나/...) overrides a student-only title/target.
    for line_no, text, kind in _iter_sources_with_kind(notice):
        if kind == "desc" and _is_elig_line(text, kind) and "불가" not in text and (
            rules.OPEN.search(text) or "일반인" in text
        ):
            return [{
                "rule": "student",
                "line_no": line_no,
                "quote": text,
                "verdict": "unclear",
                "reason": "student_unclear",
            }]
    for line_no, text in _iter_sources(notice):
        if rules.STUDENT.search(text) or rules.STUDENT_TITLE.search(text) or "일반인 참여 불가" in text:
            return [{
                "rule": "student",
                "line_no": line_no,
                "quote": text,
                "verdict": "ineligible",
                "reason": "student_only",
            }]
    return [{
        "rule": "student",
        "line_no": 0,
        "quote": notice.get("target") or notice.get("title") or "",
        "verdict": "ineligible",
        "reason": "student_only",
    }]


def _check_onsite(notice: dict, profile: dict) -> list[dict]:
    if profile.get("onsite_ok"):
        return []

    sources = _iter_sources(notice)
    has_prelim = any(_PRELIM_ONLINE_RE.search(text) for _, text in sources)

    for line_no, text in sources:
        cleaned = _ONSITE_NEG_RE.sub("", text)
        if _ONSITE_RE.search(cleaned) and _ONSITE_CTX_RE.search(cleaned) and not _ONSITE_OPTIONAL_RE.search(cleaned):
            return [{
                "rule": "onsite",
                "line_no": line_no,
                "quote": text,
                "verdict": "unclear",
                "reason": "onsite_unclear",
            }]

    if has_prelim:
        for line_no, text in sources:
            if _PRESENTATION_RE.search(text):
                return [{
                    "rule": "onsite",
                    "line_no": line_no,
                    "quote": text,
                    "verdict": "unclear",
                    "reason": "onsite_unclear",
                }]
    return []


def _check_fee(notice: dict) -> list[dict]:
    fee_line: tuple[int, str] | None = None
    for line_no, text in _iter_sources(notice):
        for seg in _FEE_SEG_SPLIT_RE.split(text):
            if rules.FEE_FREE.search(seg) or rules.FEE_OPEN_FREE.search(seg):
                continue
            if _CONDITIONAL_REFUND_RE.search(seg) and _AMOUNT_RE.search(seg):
                fee_line = (line_no, text)
            elif not _FEE_FREE_WORDS_RE.search(seg) and (
                rules.FEE.search(seg) or _EXTRA_FEE_RE.search(seg) or _SELF_PAY_FEE_RE.search(seg)
            ):
                fee_line = (line_no, text)
            if fee_line:
                break
        if fee_line:
            break

    if fee_line or rules._fee(notice):
        line_no, quote = fee_line if fee_line else (0, f"price={notice.get('price')}")
        return [{
            "rule": "fee",
            "line_no": line_no,
            "quote": quote,
            "verdict": "unclear",
            "reason": "fee",
        }]
    return []


def check(notice: dict, profile: dict, today: date | None = None) -> dict:
    """Evaluate notice eligibility against profile and return status + findings."""
    ref_year = (today or date.today()).year
    findings: list[dict] = []
    findings.extend(_check_age(notice, profile, ref_year))
    findings.extend(check_region(notice, profile))
    findings.extend(_check_student(notice, profile))
    findings.extend(_check_onsite(notice, profile))
    findings.extend(_check_fee(notice))

    if any(f["verdict"] == "ineligible" for f in findings):
        status = "ineligible"
    elif any(f["verdict"] == "unclear" for f in findings):
        status = "unclear"
    else:
        status = "eligible"

    return {"status": status, "findings": findings}
