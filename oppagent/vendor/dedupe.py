# -*- coding: utf-8 -*-
"""Cross-source de-duplication: the same contest listed on several sites collapses to one row.

Thresholds (T_HIGH, T_MID) are a first pass, not tuned on a large sample. They lean toward merging less:
a wrong merge silently hides a different contest, a missed merge only shows the same one twice.
"""
from __future__ import annotations

import datetime
import difflib
import re
from collections import Counter

T_HIGH = 0.90
T_MID = 0.75
ORGAN_RATIO = 0.9
END_GAP_DAYS = 7  # 두 마감이 이보다 벌어지면 다른 공모전(사이트마다 하루 이틀 어긋나는 건 실물에서 봤다)
MIN_SUBSTR = 8

_LEAD_GROUP = re.compile(r"^\s*(?:\[[^\]]*\]|\([^)]*\)|【[^】]*】)\s*")
_ROUND = re.compile(r"제\s*(\d+)\s*회")
#: 회차 가드용: 제N회 말고 'N기'(기업·기관 은 아님)·'시즌N' 도 회차다
_ROUND_ANY = re.compile(r"제\s*(\d+)\s*회|(?<!\d)(\d+)\s*기(?![가-힣])|시즌\s*(\d+)")
#: 반기·N차·N월도 회차다 — 같은 제목의 상반기/하반기·1차/2차·11월/12월 모집을 하나로 합치지 않는다. (종류, 값) 쌍으로 종류별로 비교한다
_ROUND_X = re.compile(r"(?<!\d)(\d{1,2})\s*차(?!원)|(?<!\d)(\d{1,2})\s*월|(상반기|하반기)")
_YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)(?:\s*년(?:도)?)?")  # '2026년'·'2026년도' 의 년·도까지 뗀다(남으면 '년공공데이터' 가 돼 짧은 제목끼리 ratio 가 부풀어 합쳐진다)
_YEAR_TOK = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_SUFFIX = re.compile(r"공모전|경진대회|대회|공모")
_NONWORD = re.compile(r"[\W_]+")
_ORGAN_NOISE = re.compile(r"주식회사|㈜|재단법인|사단법인")
_PAREN = re.compile(r"\(.*?\)")


def norm_title(t: str) -> str:
    t = (t or "").lower()
    plain = _NONWORD.sub("", t)
    s = t
    while True:  # 앞쪽 [기관]·(주) 묶음을 모두 뗀다
        n = _LEAD_GROUP.sub("", s, count=1)
        if n == s:
            break
        s = n
    s = _SUFFIX.sub("", _YEAR.sub("", _ROUND.sub("", s)))
    s = _NONWORD.sub("", s)
    return s if len(s) >= 4 else plain  # 너무 짧아지면 서로 다른 공모전이 한 토막으로 뭉친다


def lead_text(t: str) -> str:
    """제목 앞의 [기관]·(주)·【】 묶음 글자만 모은 것. 주최 칸이 비었을 때 '누가 낸 공고인가' 의 대용이다."""
    s, out = (t or "").lower(), []
    while True:
        m = _LEAD_GROUP.match(s)
        if not m:
            break
        out.append(m.group(0))
        s = s[m.end():]
    return norm_organ(" ".join(out))


def norm_organ(o: str) -> str:
    o = (o or "").lower().split(",")[0]
    return _NONWORD.sub("", _ORGAN_NOISE.sub("", _PAREN.sub("", o)))


def key(row: dict) -> dict:
    """비교용 키. rd(회차)·yr(연도)는 plan 에 없는 가드 — 다른 회차·다른 해를 같은 것으로 합치지 않는다."""
    title = row.get("title") or ""
    rx = frozenset((("차", m[0]) if m[0] else ("월", m[1]) if m[1] else ("반", m[2])) for m in _ROUND_X.findall(title))
    return {"nt": norm_title(title), "no": norm_organ(row.get("organ") or ""), "end": row.get("end") or "",
            "br": lead_text(title), "rx": rx,
            "rd": frozenset(g for m in _ROUND_ANY.findall(title) for g in m if g), "yr": frozenset(_YEAR_TOK.findall(title))}


def _organ_match(a: str, b: str) -> bool:
    if len(a) < 2 or len(b) < 2:
        return False
    return a in b or b in a or difflib.SequenceMatcher(None, a, b).ratio() >= ORGAN_RATIO


def _ratio(a: dict, b: dict) -> float:
    sm = difflib.SequenceMatcher(None, a["nt"], b["nt"])
    if sm.real_quick_ratio() < T_MID or sm.quick_ratio() < T_MID:
        return sm.quick_ratio()  # 상한이 문턱 아래면 ratio() 를 안 돈다
    return sm.ratio()


def _end_gap(a: str, b: str) -> int | None:
    try:
        return abs((datetime.date.fromisoformat(a) - datetime.date.fromisoformat(b)).days)
    except ValueError:  # 빈 값·형식 밖
        return None


def _kind_clash(ra, rb) -> bool:
    """(종류, 값) 쌍 집합 둘이 같은 종류에서 값이 하나도 안 겹치면 True."""
    for kind in {k for k, _ in ra} & {k for k, _ in rb}:
        if {v for k, v in ra if k == kind}.isdisjoint({v for k, v in rb if k == kind}):
            return True
    return False


def _bound_ok(a: dict, b: dict) -> bool:
    """SequenceMatcher.quick_ratio 와 같은 상한(글자 다중집합 겹침)이 T_MID 아래면 False — 비싼 비교를 안 돈다.
    먼저 공통 글자 집합 크기 × 최대 반복 수로 더 싼 상한을 재고, 통과한 것만 정확한 겹침을 센다. 글자 집합·횟수는 키에 캐시한다."""
    for k in (a, b):
        if "_cc" not in k:
            k["_cc"] = Counter(k["nt"])
            k["_cs"] = frozenset(k["_cc"])
            k["_cm"] = max(k["_cc"].values(), default=0)
    need = T_MID * (len(a["nt"]) + len(b["nt"])) / 2
    if len(a["_cs"] & b["_cs"]) * min(a["_cm"], b["_cm"]) < need:
        return False
    ca, cb = a["_cc"], b["_cc"]
    if len(ca) > len(cb):
        ca, cb = cb, ca
    return sum(min(n, cb.get(c, 0)) for c, n in ca.items()) >= need


def same(a: dict, b: dict) -> bool:
    """a, b 는 key() 결과(nt·no·end 필수, rd·yr·rx·br 선택)."""
    ra, rb = a.get("rd") or (), b.get("rd") or ()
    if ra and rb and set(ra).isdisjoint(rb):
        return False
    ya, yb = a.get("yr") or (), b.get("yr") or ()
    if ya and yb and set(ya).isdisjoint(yb):
        return False
    if _kind_clash(a.get("rx") or (), b.get("rx") or ()):
        return False
    if not a["nt"] or not b["nt"]:
        return False
    short, long_ = sorted((a["nt"], b["nt"]), key=len)
    sub = len(short) >= MIN_SUBSTR and short in long_
    if a["nt"] != b["nt"] and not sub and (2 * len(short) / (len(short) + len(long_)) < T_MID or not _bound_ok(a, b)):
        return False  # 길이·글자 겹침만으로 ratio 상한이 문턱 아래 — 비싼 비교(주최·ratio)를 안 돈다
    gap = _end_gap(a["end"], b["end"])
    if gap is not None and gap > END_GAP_DAYS:
        return False  # 제목이 같아도 마감이 한참 다르면 다른 회·다른 달 모집이다(월별 컨설팅 등)
    if a["nt"] == b["nt"]:
        if len(a["nt"]) >= MIN_SUBSTR:
            return True
        # 앞 [기관] 을 뗀 나머지가 짧으면('공공데이터 활용', '참가자 모집') 제목이 아니라 기관이 정체성이다.
        # 기관이 둘 다 알려져 있고 서로 다르면 마감이 같다는 증거가 따로 있어야 한다(한쪽이 모르면 예전처럼 합친다)
        ia, ib = a.get("no") or a.get("br") or "", b.get("no") or b.get("br") or ""
        if ia and ib and not _organ_match(ia, ib):
            return bool(a["end"]) and a["end"] == b["end"]
        return True
    organ = _organ_match(a["no"], b["no"])
    # 주최가 둘 다 있는데 서로 다르면 마감이 같다는 것만으로는 못 받친다(오디션처럼 틀이 같은 공고가 날짜만 같다)
    same_end = bool(a["end"]) and a["end"] == b["end"] and (organ or not (a["no"] and b["no"]))
    if sub and (organ or same_end):
        return True
    if len(short) < MIN_SUBSTR:
        # 짧은 제목은 ratio 가 높아도 기관이 정체성이다(제목이 같을 때와 같은 가드): 기관이 둘 다 알려져 있고 다르면 마감이 같아야 한다
        ia, ib = a.get("no") or a.get("br") or "", b.get("no") or b.get("br") or ""
        if ia and ib and not _organ_match(ia, ib):
            return bool(a["end"]) and a["end"] == b["end"] and _ratio(a, b) >= T_HIGH
    ratio = _ratio(a, b)
    if ratio >= T_HIGH:
        return True
    return ratio >= T_MID and (organ or same_end)


def pair_ratio(a: dict, b: dict) -> float:
    return round(difflib.SequenceMatcher(None, a["nt"], b["nt"]).ratio(), 3)


_FILL = ("home", "target", "period", "end", "prize", "prize1")


def merge_run(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """출처 우선순위 순으로 들어온 행에서 앞선 행을 남기고 뒤의 중복을 뺀다.

    이긴 행: `srcs` 에 진 행의 출처를 더하고 빈 칸(home·target·period·end·prize)을 진 행 것으로 채운다.
    진 행: `dup_of`(이긴 행 ix)·`dup_ratio` 를 단다.
    """
    kept: list[dict] = []
    keys: list[dict] = []
    dups: list[dict] = []
    for r in rows:
        k = key(r)
        hit = next((i for i, kk in enumerate(keys) if same(kk, k)), None)
        if hit is None:
            r.setdefault("srcs", [r.get("src")] if r.get("src") else [])
            kept.append(r)
            keys.append(k)
            continue
        w = kept[hit]
        if r.get("src") and r["src"] not in w["srcs"]:
            w["srcs"].append(r["src"])
        for f in _FILL:
            if not w.get(f) and r.get(f):
                w[f] = r[f]
        if not keys[hit]["end"] and w.get("end"):
            keys[hit]["end"] = w["end"]
        r["dup_of"] = w.get("ix")
        r["dup_ratio"] = pair_ratio(keys[hit], k)
        dups.append(r)
    return kept, dups
