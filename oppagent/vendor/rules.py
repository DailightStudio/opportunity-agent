# -*- coding: utf-8 -*-
"""Deterministic eligibility signals for contest notices: regexes and per-row predicates.

The patterns are a first pass tuned on real Korean notice titles. Each predicate takes a notice row
(dict with title/target/desc/fields/price) and returns True when the rule fires. Keyword hits in KEEP
(AI, data, app, game, startup...) switch off media_only/event; student/region/fee are never overridden.
"""
from __future__ import annotations

import re

MIN_DDAY = 3  # a notice closing sooner than this many days out is not worth preparing

STUDENT = re.compile(r"대학생|대학원생|청소년|중학생|고등학생|초등|어린이|유아|학생")
STUDENT_TITLE = re.compile(r"대학생|청소년|고교생|중·?고등?학생|초등학생|어린이")  # '캠퍼스' 단독은 장소 이름이라 뺐다(서울 AI 캠퍼스 해커톤)
#: 청년·포함·우대: '만 19~39세 청년 (대학생·휴학생 포함)'·'팀 또는 1인 (학생 팀 우대)' 는 학생만 받는 게 아니다
OPEN = re.compile(r"일반|누구나|제한\s*없음|직장인|성인|기업|스타트업|창업|개인|국민|청년|포함|우대")
#: 대상 칸에서만: '대학생, 기타'(wevity)의 기타는 학생 말고도 받는다는 뜻이다. 제목의 '기타'는 악기라 OPEN 에 안 넣는다
OPEN_TARGET = re.compile(OPEN.pattern + "|기타")
_PLACE = "서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|충청|전라|경상"
#: 시민·도민은 지명에 붙은 것만('강릉시민'·'경기도민'). 맨 '시민'은 디지털 시민역량·세계시민처럼 주제어라 안 건다.
#: 거주자는 '국내·대한민국 거주자'면 전국이다. '<지명> 거주'도 지역 한정이다
REGION = re.compile(
    rf"(?:{_PLACE})(?:특별시|광역시|특별자치시|특별자치도|도|시)?(?:시민|도민)"
    r"|[가-힣]{2,4}(?<!세계)(?<!지구)(?<!글로벌)(?<!디지털)(?<!미래)(?<!우리)(?<!민주)(?<!일반)(?:시민|군민|구민|도민)"
    rf"|(?:{_PLACE}|수도권|[가-힣]{{2,4}}[시군구])\s*(?:내\s*)?거주"
    r"|(?<![가-힣])관내|(?<!국내)(?<!국내외)(?<!국내 )(?<!국내외 )(?<!대한민국)(?<!대한민국 )(?<!한국)(?<!한국 )거주자|소재\s*(?:기업|대학|학교)")
#: 대상 칸에 이게 있으면 지역 한정이 아니다('대학생, 직장인/일반인')
OPEN_REGION = re.compile(r"일반인|일반\s*시민|직장인|누구나|제한\s*없음|전\s*국민")
NATIONAL = re.compile(r"전국|누구나|제한\s*없음|전\s*국민")
#: AI·SW·IT 는 영문 글자에 붙은 건(TRAIN·wait) 아니고, 웹은 웹툰이 아니다
KEEP = re.compile(
    r"(?<![A-Za-z])(?:AI|SW|IT)(?![A-Za-z])|인공지능|데이터|앱|어플|웹(?!툰)|서비스|소프트웨어|게임|해커톤|창업|아이디어"
    r"|개발|코딩|플랫폼|활용", re.I)
MEDIA_WORDS = ("사진", "영상", "UCC", "숏폼", "영화", "글", "문학", "수기", "시나리오", "디자인", "캐릭터", "웹툰", "만화",
               "네이밍", "슬로건", "미술", "음악", "예체능", "댄스", "공예", "광고", "마케팅", "요리", "뷰티", "스포츠",
               "순수미술", "그림(?!자)", "패션", "전시", "페스티벌", "체험수기")
MEDIA_FIELD = re.compile("|".join(MEDIA_WORDS), re.I)  # 칸 하나 전체가 이 말일 때만 쓴다(fullmatch)
#: 칸이 비었을 때 제목에서 찾는 말. 한 글자 '글'은 글로벌·한글에 걸려 뺀다
MEDIA_TITLE = re.compile("|".join(w for w in MEDIA_WORDS if w != "글"), re.I)
FIELD_SPLIT = re.compile(r"[,/·•ㆍ]")
EVENT = re.compile(r"이벤트|경품|추첨|서포터즈|기자단|체험단|홍보대사|모니터링단|가요제")
FEE = re.compile(r"참가비\s*[:：]?\s*(?:(?:팀|1인|인)\s*당\s*|1인\s*)?(?P<n>[\d,]+)\s*(?:원|만\s*원)")
#: 금액 바로 뒤 20자 안에 이 말이 있으면 돈을 받는 게 아니라 주는 쪽이다('참가비 30만원 지원')
FEE_REFUND = re.compile(r"지원|환급|면제")  # '제공' 은 뺐다 — '(중식 제공)' 은 돈을 받는다는 말과 같이 온다
FEE_OPEN_FREE = re.compile(r"일반\s*(?:부|부문)?\s*[:：]?\s*(?:무료|없음)")
FEE_FREE = re.compile(r"참가비\s*[:：]?\s*(?:무료|없음)")
#: 참가비 문장이 이 부문 한정이면 개인 참가자에겐 해당 없다('기업부 … 참가비 20만원 별도')
FEE_TRACK = re.compile(r"기업\s*(?:부|부문|팀)|법인|사업자|프로덕션|제작사|단체부|기관부|학생부|청소년부")
#: 항목 경계: 글머리·줄바꿈·'- '. 참가비 앞에서 이 경계까지만 본다
FEE_SEG = re.compile(r"[■▶●○□•\n]|-\s")


def _student_only(r: dict) -> bool:
    target, title = r.get("target") or "", r.get("title") or ""
    if target.strip():
        return bool(STUDENT.search(target)) and not OPEN_TARGET.search(target)
    return bool(STUDENT_TITLE.search(title)) and not OPEN.search(title)


def _region_only(r: dict) -> bool:
    text = f"{r.get('target') or ''} {r.get('title') or ''}"
    if OPEN_REGION.search(r.get("target") or ""):
        return False
    return bool(REGION.search(text)) and not NATIONAL.search(text)


def _media_only(r: dict) -> bool:
    title, fields = r.get("title") or "", r.get("fields") or ""
    if KEEP.search(f"{title} {fields}"):
        return False
    toks = [t.strip() for t in FIELD_SPLIT.split(fields) if t.strip()]
    toks = [t for t in toks if t != "기타"]  # '기타' 는 뜻이 없다 — 남는 말이 없으면 제목으로 본다
    if toks:
        return all(MEDIA_FIELD.fullmatch(t) for t in toks)
    return bool(MEDIA_TITLE.search(title))


def _event(r: dict) -> bool:
    title = r.get("title") or ""
    return bool(EVENT.search(title)) and not KEEP.search(f"{title} {r.get('fields') or ''}")


def _fee(r: dict) -> bool:
    price = r.get("price")
    if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0:
        return True
    text = f"{r.get('target') or ''} {r.get('desc') or ''}"
    if FEE_FREE.search(text) or FEE_OPEN_FREE.search(text):
        return False
    for m in FEE.finditer(text):
        if not int(m["n"].replace(",", "") or 0):
            continue  # 참가비 0원은 돈이 아니다
        tail = FEE_SEG.split(text[m.end():m.end() + 20])[0]
        if FEE_REFUND.search(tail):
            continue
        seg = FEE_SEG.split(text[:m.end()])[-1] + tail  # 뒤쪽 '(학생부 한정)'도 부문 표시다
        if not FEE_TRACK.search(seg):
            return True  # 부문 한정 아닌 참가비가 하나라도 있으면 개인에게도 돈이 든다
    return False

