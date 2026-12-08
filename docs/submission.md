# 기회 탐색 비서 (Opportunity Finder) 제출 문서

2026 LangChain Personal Agent Hackathon (AIFactory 9326) · 작성자 jaylabs  
저장소 https://github.com/DailightStudio/opportunity-agent · 기준 커밋 `abff711` · 작성일 2026-12-08

이 문서의 숫자와 인용은 모두 저장소 안의 파일(`records/`, `eval/results/`, `data/`, `oppagent/`)과 `python eval/score.py` 출력에서 가져왔습니다. 프로필의 인물("Owner")은 가상입니다.

## 1. 사용자와 문제

사용자는 서울에 사는 1인 개발자(개인사업자) 한 명입니다. 관심 주제는 AI·앱·게임이고 현장 행사에는 참석하기 어렵습니다(`data/profile.json`). 이 사람은 공모전·지원사업 공고를 하루에도 수십 건 만납니다. 건수는 저자가 쓰는 스캐너에서 본 인상이며, 이 저장소에는 집계가 없습니다.

공고를 하나씩 읽을 때 반복해서 걸리는 함정은 네 가지입니다. 아래 사례는 모두 replay 이벤트에 들어 있습니다.

| 함정 | 실제 사례 (이벤트) | 에이전트의 처리 |
|---|---|---|
| 같은 공모전이 사이트마다 다른 제목으로 올라옴 | 콘테스트코리아 "[데이콘] 월간 해커톤: HUMAN IN THE LOOP"(evt-05)와 올콘 "데이콘 월간 해커톤: HUMAN IN THE LOOP"(evt-06) | evt-06 은 `duplicate_of:ck-202612020036` 으로 조용히 넘김 |
| 이미 지원했거나 거절한 공고가 다시 옴 | 이미 지원한 "비 마이 에이전트 공모전"(evt-07), 전에 거절한 "CUBE 2027 AI 신약 설계 공모전"(evt-08) | `already_applied`, `rejected_before` 로 조용히 넘김 |
| 자격 함정이 본문 속에 숨어 있음 | 대학생·대학원생 전용(evt-09), 부산 소재 기업 전용(evt-10·11), 제목에 "청년"만 있고 나이 숫자가 없음(evt-16) | 확실한 미달은 silent, 애매하면 hold 로 주인에게 질문 |
| 참가비·현장 심사가 뒤늦게 보임 | 참가비가 29,900~99,000원인 광고영상제(evt-14), 현장 입주와 2차 발표평가가 있는 입주 모집(evt-13) | hold, 질문에 금액과 근거 줄을 넣음 |

해결 방식은 두 겹입니다. 결정할 수 있는 것(중복·이력·마감·확실한 자격 미달)은 코드가 LLM 없이 조용히 걸러 냅니다. 읽고 판단해야 하는 것만 Deep Agent 가 받아 **act**(지원 준비와 제출 요청), **hold**(주인에게 질문 하나), **silent**(조용히 넘김) 중 하나로 정합니다. 모든 결정은 이유와 근거 줄(`[L<n>]`)과 함께 JSONL 한 줄로 남습니다.

## 2. 목표·선호·이력 모델

**프로필** (`data/profile.json`)은 에이전트가 읽는 사용자 모델입니다. 프로필 B(`data/profile_b.json`)는 나이·지역·현장 가능 여부만 바꾼 대조군입니다.

| 필드 | 프로필 A | 프로필 B | 코드가 규칙에 쓰는가 |
|---|---|---|---|
| age | 35 | 28 | 예 (나이 판정) |
| region | 서울 | 부산 | 예 (지역 판정) |
| student | false | false | 예 (학생 전용 판정) |
| onsite_ok | false | true | 예 (현장 심사 판정) |
| topics | AI, 앱, 게임, app, game | 같음 | 예 (게이트의 주제 필터) |
| has_business, role, name | true, 1인 개발자(개인사업자), Owner | 같음 | 아니오 (에이전트가 읽기만 함) |

**이력** (`history.json`)은 `seen`, `applied`, `rejected[{id, reason, at}]`, `pending_hold`, `seen_meta`(중복 비교용 제목·주최·마감)로 이루어집니다. 시작 상태는 `data/history_seed.json` 이고 두 건이 들어 있습니다. `ck-202611270025` 는 보았고 지원했으며, `wv-112696` 은 보았고 "바이오 신약 도메인 부적합"(2026-12-05)으로 거절했습니다.

이력은 에이전트가 읽는 폴더 밖에 있고, 에이전트는 `lookup_history` 도구로만 접근합니다. 쓰는 쪽은 runner 한 곳입니다. 지원이 나가면 `applied`, 주인이 거절하면 `rejected`(사유 포함), hold 면 `pending_hold` 에 한 줄을 더합니다. 장기 메모리 스토어는 쓰지 않았고 파일 하나가 전부입니다.

## 3. 이벤트 입력과 replay 설계

입력은 `events/replay.jsonl` 의 고정된 이벤트 16건입니다. 한 줄의 모양은 `{event_id, arrived_at, type: new|correction, notice_id, [changes], [synthetic]}` 입니다. 공고 본문은 `data/notices/<id>.json` 에 있고, 본문 줄마다 `L<n>:` 번호가 붙어 있습니다(L0 은 제목과 대상). 인용은 이 번호를 씁니다.

| 구성 | 건수 | 비고 |
|---|---|---|
| 공고 | 15 | 공개 페이지 발췌 14건 + 합성 1건(`ck-202612030016-noage`: 실제 공고에서 나이 숫자를 지움) |
| 이벤트 | 16 | 신규 공고 15건 + 정정 공지 1건(evt-15, `wv-112285` 마감 12-28 연장, 합성) |

replay 는 실제 수집을 하지 않고 고정 입력을 순서대로 흘립니다. 같은 입력이면 같은 상태에서 시작하도록 다음을 지켰습니다.

- `data/` 는 수정하지 않습니다. 작업 폴더(`workspace/`)에 이력 시작본을 복사해서 씁니다.
- "오늘"은 첫 이벤트의 도착일(2026-12-07)로 고정합니다. `.ics` 의 `DTSTAMP` 도 시계 대신 이 날짜를 씁니다.
- 이력은 이벤트마다 임시 파일을 거쳐 원자적으로 저장합니다. 이벤트 하나가 예외로 끝나도 `error` 로 기록하고 다음 이벤트로 넘어갑니다.
- 정정 공지는 중복으로 보지 않습니다. runner 가 에이전트 시작 전에 공고에 변경을 반영하고, 마감·자격·참가비·형식이 바뀐 정정은 이미 지원한 공고라도 다시 판단합니다. 바뀐 것이 없으면 `correction without impact` 로 조용히 넘깁니다.
- 기록 파일은 `.gitattributes` 로 줄바꿈 변환을 막아 두어 `records/SHA256SUMS` 검증(`sha256sum -c`)이 OS 와 무관하게 통과합니다. 이 문서를 쓰는 시점에 열 파일(기록 6개와 산출물 4개)이 모두 OK 였습니다.

## 4. 판단 흐름: 게이트 → Deep Agent → 가드

```
이벤트 ─► gate.py (LLM 없음) ──── silent 이면 기록 한 줄 쓰고 끝
              │ escalate
              ▼
        agent.py (Deep Agent) ─► Verdict{decision, reason, evidence, hold_question}
              ▼
        guard (act 라도 check_eligibility 가 ineligible 이면 silent 로 강제)
              ▼
        승인 interrupt → outbox / history → records/<run_id>.jsonl
```

게이트는 아래 순서로 위에서부터 검사하고, 처음 걸리는 사유로 끝냅니다. 어느 것에도 안 걸리면 에이전트로 넘어갑니다(`oppagent/gate.py`).

| 순서 | 기록되는 사유(`reason`) | 조건 | 16건 replay 에서 발동 | 근거 |
|---|---|---|---|---|
| 1 | `correction without impact` | 정정 공지가 판단 필드(제목·주최·분야·대상·마감·본문·참가비)를 바꾸지 않음 | 없음 | 단위 테스트 |
| 2 | `already_applied` | 이미 지원함. 단 마감·대상·본문·참가비를 바꾸는 정정이면 통과 | evt-07 | replay 기록, 단위 테스트 |
| 3 | `rejected_before: <사유>` | 주인이 전에 거절함 | evt-08, 그리고 `04-reject-replay` | replay 기록 |
| 4 | `duplicate_of:<id>` | 본 공고와 같은 공모전(신규 이벤트만) | evt-06 | replay 기록 |
| 5 | `already_seen` | 본 적 있음(신규 이벤트만) | 없음 | 코드에만 있고 단위 테스트는 찾지 못함 |
| 6 | `expired_or_too_soon` | 마감이 오늘로부터 3일 미만(`MIN_DDAY`=3) | 없음 | 단위 테스트 |
| 7 | `off_topic` | 사진·영상 등 미디어 전용이거나 이벤트성 공고이면서 프로필 `topics` 와 안 맞음 | 없음 | 단위 테스트 |
| 8 | `age_mismatch` / `region_mismatch` / `student_only` | 규칙으로 확실히 자격 미달 | evt-09(`student_only`), evt-10·11(`region_mismatch`, 프로필 A 만) | replay 기록, `age_mismatch` 는 단위 테스트 |

중복 판정은 제목 유사도(0.90 이상이면 같은 공고, 0.75 이상이면 주최가 비슷하거나 마감이 같을 때만 같은 공고), 마감 간격(7일을 넘으면 다른 공고)으로 하고, 회차·연도·"N차"·"N월"·상반기/하반기가 서로 다르면 합치지 않습니다(`oppagent/vendor/dedupe.py`). 잘못 합치면 다른 공고가 조용히 사라지므로 합치는 쪽을 보수적으로 잡았다고 코드 주석에 적혀 있습니다.

자격 규칙(`oppagent/eligibility.py`)은 나이·지역·학생·현장·참가비 다섯 가지를 정규식으로 보고 `{rule, line_no, quote, verdict, reason}` 을 냅니다. `ineligible` 은 나이·지역·학생 세 가지에서만 나옵니다. 현장 심사와 참가비는 `unclear` 까지만 가므로 hold 로 이어집니다. 나이 숫자가 없이 "청년"만 있으면 `age_unclear` 입니다.

**가드**는 마지막 안전장치입니다. 모델이 act 라고 해도 게이트나 `check_eligibility` 결과가 같은 공고에서 `ineligible` 이면 silent 로 바꾸고 `guard_override` 를 기록합니다. 이 저장소의 replay 기록에서는 가드가 발동한 사례가 없습니다(단위 테스트로 확인).

게이트의 효과는 기록에서 셀 수 있습니다. 프로필 A 는 16건 중 6건, 프로필 B 는 4건이 게이트에서 끝나 모델을 부르지 않았습니다(프로필 A 에서 에이전트가 돈 10건의 토큰 합은 입력 234,510·출력 26,778, 프로필 B 의 12건은 입력 279,829·출력 33,739).

## 5. Deep Agents 사용: 도구, 백엔드, 사람 승인, 구조화 출력

`deepagents==0.7.46` 의 `create_deep_agent` 를 한 번 호출해 에이전트를 만듭니다(`oppagent/agent.py`). 모델은 `ChatOpenAI`(OpenRouter 또는 DeepSeek 직접), `temperature=0` 입니다.

| 요소 | 사용한 방식 |
|---|---|
| 내장 파일 도구 | `read_file`·`write_file`. 공고(`/inbox/<event_id>.md`)와 프로필(`/profile.json`)을 읽고, `/out/<event_id>/` 에 `draft.md`·`checklist.md`·`event.ics` 를 씀 |
| 백엔드 | `FilesystemBackend(virtual_mode=True)` 를 상속한 `SerialBackend`. 루트를 작업 폴더로 가둠. Windows 에서 병렬 쓰기가 경로 해석에서 충돌하는 문제를 막으려고 쓰기를 직렬화하고, `.ics` 는 쓰기·수정 뒤 한 곳에서 CRLF·75옥텟 접기·`UID`·`DTSTAMP` 를 맞춤 |
| 읽기 도구 2개 | `lookup_history(query)`: 지원·거절(사유)·중복 여부. `check_eligibility(notice_id)`: 근거 줄과 인용이 달린 자격 판정 |
| 외부 행동 도구 | `submit_registration(notice_id, summary)`. 모의 제출이며 `outbox/<notice>.json` 에 `"mock": true` 로 씀 |
| 사람 승인 | `interrupt_on={"submit_registration": {"allowed_decisions": ["approve","reject"]}}` + `InMemorySaver`. 제출 직전에 그래프가 멈추고 `Command(resume={"decisions": [...]})` 로 재개 |
| 구조화 출력 | `response_format=Verdict`: `decision`, `reason`, `evidence[{line, quote}]`, `hold_question`. 기본은 `ToolStrategy`, 모델 id 가 `anthropic/` 이면 `ProviderStrategy`(Claude 가 도구 강제 호출을 거부하기 때문) |

프롬프트는 순서를 못박습니다. 결정 전에 `check_eligibility` 와 `lookup_history` 를 반드시 부르고, act 면 초안 → 체크리스트 → `.ics` → 제출 요청 순으로 하며, 마지막에는 반드시 `Verdict` 를 냅니다.

도구 호출이 반복되는 문제는 실제로 겪었습니다. 같은 읽기 도구를 같은 인자로 3번째 부르면 `LoopDetected` 로 그 시도를 끝내고, 새 스레드에서 한 번 다시 합니다. 끊긴 시도의 호출은 기록에 남습니다. `records/03-reject.jsonl` 의 `tool_calls` 에 `_loop_retry` 표지가 있고 끊긴 첫 시도의 호출 8개가 그대로 보입니다.

**서브에이전트는 쓰지 않았습니다.** 공고 한 건의 일이 읽기 → 조회 → 결정 → 파일 쓰기 → 제출 요청의 한 줄이라 나눠 맡길 부분이 없었고, 나누면 호출만 늘어난다고 판단했습니다. `write_todos` 는 0.7.46 기본 스택에 없어서 쓰지 않았고, 장기 메모리 스토어도 쓰지 않았습니다.

## 6. 산출물: 인용이 달린 초안, 체크리스트, .ics

act 이면 에이전트가 파일 세 개를 씁니다. 아래는 `records/05-approve-files/evt-03/` 의 실제 산출물이며, 대상은 "세종사이버대학교 전국민 AI 공모전 (AI 불씨)"(`wv-112285`)입니다. 공고의 인용 대상 줄은 다음과 같습니다.

```
L2: 회의록 정리 자동화, 챗봇, 웹앱 등 AI를 어떻게 활용했고 무엇이 달라졌는지 3분 이내 영상과 접수 양식에 담아 제출하면 됩니다.
L3: 대한민국 국민 누구나.
L5: 2026년 11월 23일(월) 오전 9시 ~ 12월 20일(일) 24:00
```

**draft.md** (발췌)

```
# AI 기반 1인 개발 업무 자동화 — 회의록·챗봇·웹앱 활용 사례

1인 개발자(개인사업자)로서 AI를 업무 전반에 도입하여 생산성을 향상시킨 사례를 3분 영상으로 제출합니다.
회의록 정리 자동화, 고객 응대 챗봇, 웹앱 개발 보조 등 AI를 활용해 '무엇이 달라졌는지'를 중심으로 전/후 비교를 담습니다. [L2]

- **회의록 자동화**: AI STT + 요약 모델로 회의 기록 시간을 80% 단축 [L2]
```

**checklist.md** (발췌)와 **event.ics**

```
- [ ] 3분 이내 영상 (AI 활용 사례, 전/후 비교 포함) [L2]
- [ ] **접수 기간**: 2026-11-23(월) 09:00 ~ 2026-12-20(일) 24:00 [L5]
- [ ] 대한민국 국민 누구나 (자격 충족) [L3]

BEGIN:VEVENT
UID:5fbd406593beda79@opportunity-agent
DTSTAMP:20261207T000000Z
DTSTART;VALUE=DATE:20261217
DTEND;VALUE=DATE:20261218
SUMMARY:세종사이버대학교 AI 공모전 마감 3일 전 (알림)
END:VEVENT
```

`.ics` 는 마감(12-20)의 3일 전인 12-17 하루짜리 종일 일정입니다. 알림일(마감 - 3일)은 입력 파일 머리말에 코드가 미리 계산해 넣어 주고, 에이전트는 그 날짜로 일정을 씁니다.

**인용 검사의 한계를 이 파일에서 직접 확인했습니다.** `oppagent/cite.py` 의 검사기를 커밋된 이 두 파일에 돌리면 줄 두 개가 미인용으로 잡힙니다. `draft.md` 첫 문단의 첫 줄(문단 끝에만 `[L2]` 가 붙어 있음)과 `checklist.md` 의 알림일 줄(`[L<n>]` 대신 `[알림일]` 표지)입니다. 더 근본적으로, 검사기는 인용한 줄 번호와 `quote` 가 공고에 있는지만 봅니다. 위 초안의 "80% 단축" 같은 수치는 L2 어디에도 없는 모델의 창작인데도 `[L2]` 가 붙어 통과합니다. 이 두 한계는 10절에 다시 적었습니다.

## 7. 통제: 승인, 거절, 거절의 기억

제출은 사람이 승인해야만 나갑니다. 에이전트가 `submit_registration` 을 부르면 그래프가 멈추고 runner 가 `제출 요청: ...  초안 위치: ...  승인? [y/N]` 을 묻습니다.

| 응답 | 결과 | 기록 |
|---|---|---|
| y | `outbox/<notice>.json` 이 써지고 `history.applied` 에 추가 | `final_action: act_submitted`, `approval: {type: approve, by: owner}` |
| n + 사유 | 제출 없음. 사유가 에이전트에게 돌아가고 에이전트는 다시 부르지 않고 끝냄. 사유가 `history.rejected` 에 저장 | `final_action: act_rejected`, `approval: {type: reject, message, by: owner}` |

거절은 기억됩니다. `records/03-reject.jsonl` 은 evt-02("제1회 선봄 AI 박람회")를 거절하며 사유 "이번 달은 박람회 출품 안 함"을 입력한 기록이고, `records/04-reject-replay.jsonl` 은 같은 이벤트를 이력을 이어서 다시 돌린 기록입니다. 두 번째에는 게이트가 `rejected_before: 이번 달은 박람회 출품 안 함` 으로 끝내서 에이전트를 부르지 않았습니다(`model: null`, `tool_calls` 없음).

승인 주체는 기록의 `approval.by` 에 남습니다.

- `owner`: 프롬프트에 답한 경우. 기억 대상은 이것뿐입니다. 이 저장소의 03·05 기록은 대본 입력을 stdin 으로 흘려 넣어 만든 것이어서 실제 사람 클릭은 아닙니다.
- `auto`: `--auto-approve` 이거나 runner 가 대신 거절한 경우(잘못된 `notice_id`, 같은 공고의 두 번째 제출, 가드). `--auto-approve n` 의 거절은 기록만 하고 `history.rejected` 에 넣지 않습니다. 자동 거절이 다음 날 그 공고를 조용히 만들면 안 되기 때문입니다. 01·02·06 의 승인은 모두 `by: auto` 입니다.

정정 공지도 같은 통제를 지납니다. `records/06-correction.jsonl` 은 evt-03 을 승인한 뒤 evt-15(마감 12-28 연장)가 들어온 기록입니다. 이미 지원한 공고인데도 게이트가 `already_applied` 로 끝내지 않고 에이전트에게 올려, 정정된 마감으로 초안·체크리스트·`.ics` 를 다시 쓰고 정정 제출을 요청했습니다.

## 8. 실행 기록: 추적 스키마와 핵심 기록

이벤트 하나가 JSONL 한 줄입니다. 항상 있는 키는 `run_id`, `event_id`, `notice_id`, `type`, `profile`, `gate{verdict, reason, eligibility}`, `tool_calls[{name, args, output}]`, `verdict{decision, reason, evidence, hold_question}`, `guard_override`, `approval`, `submitted`, `final_action`, `hold_reason`, `reason`, `files_written`, `model`, `ts` 입니다. 에이전트가 돈 이벤트에는 `usage{input_tokens, output_tokens}` 도 있고, 사고가 있으면 `error`·`verdict_mismatch` 가 붙습니다. 도구 출력은 500자까지만 남습니다. 게이트에서 끝난 silent 는 `model`·`tool_calls`·`verdict`·`files_written` 이 `null` 이고 `usage` 키가 없습니다. `LANGSMITH_API_KEY` 와 `LANGSMITH_TRACING=true` 를 환경 변수로 주면 LangChain 이 따로 추적을 보내며, 코드에서 하는 일은 없습니다.

| 기록 | 입력 | 핵심 내용 | 보여주는 것 |
|---|---|---|---|
| `01-owner-full` | 프로필 A, 16건, `auto` 승인 | act 6(전부 제출까지), hold 4, silent 6(중복·이미 지원·전에 거절·학생 전용·지역 2) | 한 번의 replay 에서 세 결정이 모두 나옴 |
| `02-profile_b-full` | 프로필 B, 16건, `auto` 승인 | act 8, hold 4, silent 4 | 같은 입력에서 결정이 달라짐(9절) |
| `03-reject` | evt-02 한 건, `n` + 사유 | `act_rejected`, `approval.by: owner`, 사유가 history 에 저장, 루프 감지 후 재시도 흔적(`_loop_retry`) | 승인 거절과 그 기억 |
| `04-reject-replay` | 같은 evt-02, `--keep-history` | 게이트가 `rejected_before: 이번 달은 박람회 출품 안 함` 으로 끝냄, LLM 호출 없음 | 거절한 공고가 다시 안 옴 |
| `05-approve` | evt-03 한 건, `y` | `act_submitted`, `approval.by: owner`, 증거 6줄(L0·L2~L6), 산출물 3개와 outbox 사본이 `05-approve-files/` 에 있음 | 승인과 산출물 (6절) |
| `06-correction` | evt-03 승인 뒤 evt-15 | 이미 지원한 공고의 마감 연장 정정이 silent 가 아니라 재판단되어 정정 제출 | 정정 공지 처리 |

각 파일의 SHA-256 앞 16자는 README 에 있고 `records/SHA256SUMS` 로 검증됩니다. 기록은 `bash scripts/make_records.sh` 로 전부 다시 만들 수 있습니다(DeepSeek 기본, OpenRouter 키 필요, README 기준 약 $0.1·5분). 기대한 결과(`act_rejected`·`act_submitted`)가 안 나오면 스크립트가 최대 3번 다시 돌립니다. 기록은 모델 실행 1회분이며, 같은 명령을 다시 돌리면 문장은 달라질 수 있습니다.

## 9. 평가: 혼동행렬과 개인화 차이

라벨은 `eval/labels.json` 에 이벤트 16건 × 프로필 2개로 있습니다. 결정은 act(`act_submitted`·`act_rejected`·`act_no_submit` 모두), hold, silent 로 셉니다. 아래 두 표는 `python eval/score.py --records ... --profile ...` 의 출력이며 대상은 `records/01`·`02` 입니다. 행이 라벨, 열이 예측입니다.

| 프로필 A (서울 35세) 16/16 = 100% | act | hold | silent | missing |
|---|---|---|---|---|
| act | 6 | 0 | 0 | 0 |
| hold | 0 | 4 | 0 | 0 |
| silent | 0 | 0 | 6 | 0 |

| 프로필 B (부산 28세) 16/16 = 100% | act | hold | silent | missing |
|---|---|---|---|---|
| act | 8 | 0 | 0 | 0 |
| hold | 0 | 4 | 0 | 0 |
| silent | 0 | 0 | 4 | 0 |

키 없이 재현되는 점수는 `python eval/score.py --gate-only` 입니다. 이 출력은 "프로필 A: silent 라벨 6/6 을 게이트가 거르고 act/hold 를 잘못 거른 것은 없음, 프로필 B: 4/4, 없음" 입니다.

**개인화 차이**는 `python eval/score.py --diff records/01-owner-full.jsonl records/02-profile_b-full.jsonl` 의 출력입니다. 공고는 같고 프로필만 다른데 세 건의 결정이 바뀝니다.

| 이벤트 | 공고 | 프로필 A | 프로필 B | 바뀐 근거 |
|---|---|---|---|---|
| evt-10 | 부산AI실증지원센터 고성능 컴퓨터 이용 지원사업 | silent (`region_mismatch`) | act | L1 "지역 부산광역시 접수기간 2026-03-06 ~ 2026-12-31 18:00" 가 서울과는 `ineligible`, 부산과는 통과 |
| evt-11 | 부산글로벌테크비즈센터 입주기관 모집 | silent (`region_mismatch`) | hold | 같은 지역 줄(L1)이 B 에서 통과. 에이전트가 분기당 약 40~50만원(+VAT) 임대료를 묻는 hold 로 정함 |
| evt-13 | 창업혁신공간 남서부권(안양) 입주기업 모집 | hold | act | L5 "1차 서면평가, 2차 발표평가" 의 현장 판정이 A 에서는 `unclear`, B(`onsite_ok: true`)에서는 없음 |

같은 hold 여도 질문이 달라집니다(evt-12). A 에게는 대면심사와 월 이용료(개별사무실 월 6만원·개방사무실 월 4만원/인당)를 묻고, B 에게는 월 4~6만원과 함께 "사업장을 서울 송파구로 이전해야 하는 조건(입주 후 1개월 이내)"을 묻습니다(현재 거주지 부산을 언급).

**모델 비교**는 `eval/results/` 에 커밋된 단일 실행 값입니다(두 프로필 합계 비용).

| 모델 | 프로필 A | 프로필 B | 프로필 간 결정 변화 재현 | 비용 |
|---|---|---|---|---|
| deepseek/deepseek-v4-flash (기본) | 16/16 | 16/16 | 3/3 | $0.049 |
| anthropic/claude-sonnet-5.5 | 16/16 | 15/16 | 2/3 | $1.60 |

Sonnet 의 프로필 B 오답은 evt-13 한 건(라벨 act, 예측 hold)이며 그 때문에 변화 재현이 2/3 입니다. 가격은 2026-12-07 OpenRouter `/api/v1/models` 값이고 캐시 할인은 계산하지 않았습니다. `records/` 의 최신 DeepSeek 실행은 이 표와 별개의 재실행이며 A 16/16, B 16/16, 변화 3건입니다.

이 점수를 일반 정확도로 읽으면 안 됩니다. 표본이 15~16건이고, 라벨은 저자가 붙였으며 제3자 검수 기록은 저장소에 없고, 입력은 고정 fixture 여서 실제 공고 분포를 대표하지 않습니다. 점수는 모델 1회 실행의 값입니다.

## 10. 기존 자산과 새 자산, 한계, 다음 단계

**기존 자산에서 가져온 것**은 저자의 비공개 공모전 스캐너에서 온 세 가지입니다.

| 가져온 것 | 이 저장소에서의 위치 | 손본 점 |
|---|---|---|
| 중복 판정 | `oppagent/vendor/dedupe.py` | 복사 후 내부 사정을 드러내는 주석을 중립 문서로 정리 |
| 자격·분야 정규식 일부 (학생·지역·참가비·미디어·이벤트, 마감 3일 기준) | `oppagent/vendor/rules.py` | 같음 |
| 실제로 긁어 온 공고 | `data/source_snapshot.jsonl`: 공고 15행 중 14행. 스캐너 산출물(`snapshot_source` 가 `rows_all.jsonl` 등) 또는 원 페이지 본문(`page_text`) | 공고 출처는 위브·콘테스트코리아·올콘·K-Startup·링커리어 5곳. `data/notices/*.json` 은 이를 `L<n>` 줄 번호가 붙은 형태로 옮긴 것이고 `tests/test_fixture.py` 가 둘의 일치를 검사 |

나머지 1행(`ck-202612030016-noage`)은 합성입니다. 위 14행에는 이 대회 공고 자신(링커리어 `lk-369171`, evt-01)도 들어 있습니다.

**새로 만든 것**(vendor 를 뺀 `oppagent/` 7개 파일, 합계 1,303줄)은 다음과 같습니다.

| 새로 만든 것 | 파일 |
|---|---|
| 나이·현장·프로필 기반 지역 판정과 근거 줄 추출 | `eligibility.py` (432줄) |
| 이력 저장과 중복 조회 연결 | `history.py` (89줄) |
| 게이트(결정론적 silent 판정 순서) | `gate.py` (98줄) |
| Deep Agent 연결, 도구 3개, 프롬프트, 승인 interrupt, 루프 감지, `.ics` 정규화 | `agent.py` (353줄) |
| 인용 검사 | `cite.py` (51줄) |
| 추적(콜백과 JSONL 기록) | `trace.py` (61줄) |
| replay runner, 가드, 승인·거절 반영 | `runner.py` (219줄) |
| 평가(점수·diff·모델 비교) | `eval/score.py` (243줄), `eval/labels.json` |
| fixture 와 정정·합성 이벤트, 기록 재생성 스크립트 | `data/`, `events/`, `scripts/make_records.sh` |
| 테스트 | `tests/` — `pytest -q` 결과 64 passed, 1 skipped(live 호출) |

기존 스캐너에는 나이 판정과 현장 판정이 없었고(README 의 "새로 만든 것" 항목), 스캐너의 지역 판정은 프로필을 모르는 일괄 규칙이어서 프로필에 맞춰 비교하도록 다시 썼습니다.

**알려진 한계**는 다음과 같습니다.

- 입력은 고정 fixture 입니다. 공고 15건은 공개 공고 발췌 14건과 합성 1건이고, 이벤트 16건 중 정정 공지 1건도 합성입니다. 라이브 수집은 이 저장소 밖에 있습니다.
- 자격 판정은 한국어 정규식입니다. 처음 보는 표현은 놓칠 수 있고, 놓치면 에이전트가 읽고 판단합니다.
- 제출은 모의입니다(`outbox/*.json`, `"mock": true`). 실제 접수 사이트에는 아무것도 보내지 않습니다.
- LLM 실행마다 결과가 조금 달라집니다. 같은 act 여도 모델이 가끔 `submit_registration` 을 부르지 않고 끝내며(`act_no_submit`, 결정은 act 로 셈), 점수는 1회 실행 값입니다.
- 인용 검사는 줄 번호와 `quote` 가 공고에 있는지만 봅니다. 초안 문장이 사실인지는 보지 못해서, 6절의 "80% 단축" 같은 수치가 `[L2]` 를 달고 통과합니다. 커밋된 05 산출물에는 검사기가 미인용으로 잡는 줄도 두 개 있습니다(6절).
- hold 는 질문과 함께 `history.pending_hold` 에 쌓이지만, 주인의 답을 받아 다시 판단하는 경로는 코드에 없습니다. 쌓기만 하고 읽는 곳이 없습니다.
- 게이트의 `already_seen` 은 단위 테스트와 replay 어디에서도 발동을 확인하지 못했습니다. 가드 발동도 단위 테스트로만 확인했습니다.
- 정확도는 15~16건 표본이라 모델 간 차이를 통계적으로 말할 수 없습니다.

**다음 단계**(계획이며 이 저장소에는 아직 없음)는 다음 순서입니다.

1. 초안의 수치·사실 문장을 인용한 줄과 대조하는 검사를 더해, 근거 없는 수치를 가드에서 막기.
2. hold 에 대한 주인의 답을 받아 `pending_hold` 를 비우고 다시 판단하는 경로 만들기.
3. 기존 스캐너의 실시간 출력을 `events/` 로 연결해 replay 가 아닌 입력으로 돌리기.
4. 모의 제출을 실제 접수 방식(양식·메일)별 어댑터로 바꾸되 승인 interrupt 는 그대로 두기.
5. 표본을 늘리고 같은 입력을 여러 번 돌려 실행 간 분산을 재기.
