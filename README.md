# 기회 탐색 비서 (Opportunity Finder)

2026 LangChain Personal Agent Hackathon 출품작. 공모전·지원사업 공고가 하루에도 수십 건 올라오는 1인 개발자 한 명을 위한 개인 에이전트다.
공고 한 건이 들어올 때마다 **act**(지원 준비·제출 요청) / **hold**(주인에게 한 가지 물어봄) / **silent**(조용히 넘김) 중 하나로 정하고,
이유와 근거 줄을 JSONL 실행 기록으로 남긴다. 외부 행동(제출)은 사람이 승인해야만 나간다(`records/` 의 01·02 는 사람 없이 `--auto-approve y` 로 돌린 녹화이고, 승인 주체는 기록의 `approval.by` 가 `auto`/`owner` 로 남긴다).

## 문제와 사용자

- 사용자: 서울 사는 1인 개발자(개인사업자). 관심 주제는 AI·앱·게임. 현장 참석은 어렵다(`data/profile.json`, 가상 프로필).
- 문제: 같은 공모전이 사이트마다 제목을 달리해 올라오고, 이미 지원했거나 거절한 공고가 또 오고, 나이·지역·학생·현장 본선·참가비 같은 자격 함정이 본문 속에 숨어 있다.
- 해결: 결정 가능한 것(중복·이력·마감·명백한 자격 미달)은 코드가 LLM 없이 조용히 걸러 내고, 판단이 필요한 것만 Deep Agent가 읽고 정한다.

## 1분 빠른 시작

Python 3.11 이상이 필요하다(3.12로 검증).

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate        macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
pytest -q                                   # 오프라인 테스트 (키 불필요)
python eval/score.py --gate-only            # 키 없이 재현되는 점수: 게이트가 silent 라벨을 전부 거르는지
```

실제 모델로 돌리려면 `.env` 를 만든다(`.env` 는 git 에 올라가지 않는다).

```bash
cp .env.example .env        # OPENROUTER_API_KEY= 에 키를 넣는다
# OPP_MODEL 은 비워 두면 PROVIDER 별 기본값(openrouter: deepseek/deepseek-v4-flash, deepseek: deepseek-chat).  더 강한 모델: OPP_MODEL=anthropic/claude-sonnet-5.5
# PROVIDER=deepseek 로 두면 DEEPSEEK_API_KEY 와 https://api.deepseek.com 을 쓴다 (같은 코드 경로). OPP_MODEL 은 그 provider 의 모델 id 여야 한다.

python -m oppagent.runner                                   # 이벤트 16건 replay, 제출 요청마다 "승인? [y/N]"
python -m oppagent.runner --auto-approve y                  # 프롬프트 없이 (녹화·테스트용)
python -m oppagent.runner --profile data/profile_b.json     # 프로필 B (28세, 부산, 현장 가능)
python -m oppagent.runner --only evt-02 --keep-history      # 한 건만, 이전 기억(history) 이어서
```

이벤트는 `events/replay.jsonl` 에 고정돼 있고(replay 모드, 라이브 크롤링 없음), 결과는 `records/<run_id>.jsonl` 에 한 이벤트당 한 줄로 쌓인다.
작업 폴더(`workspace/`: history, 에이전트 파일, outbox)는 `.gitignore` 대상이고 `data/` 는 절대 수정하지 않는다.

점수 보기:

```bash
python eval/score.py --records records/01-owner-full.jsonl --profile profile      # 혼동행렬 + 틀린 이벤트
python eval/score.py --diff records/01-owner-full.jsonl records/02-profile_b-full.jsonl   # 프로필 B 로 바뀐 결정
python eval/score.py --run --model anthropic/claude-sonnet-5.5                    # 두 프로필 live 실행 + 비용표 (키 필요)
```

## 구조

```
events/replay.jsonl ──► runner.py (이벤트마다)
                          │
                          ├─ gate.py (결정론, LLM 없음) ── silent: 중복 / 이미 봄 / 이미 지원 / 전에 거절 / 마감 임박 / 주제 아님 / 확실한 자격 미달
                          │                                 (기록 한 줄 쓰고 끝)
                          └─ agent.py (Deep Agent)
                               도구: read_file (공고·프로필, /inbox, /profile.json)
                                     lookup_history(query)         [읽기: 과거 지원·거절·중복]
                                     check_eligibility(notice_id)  [읽기: 나이·지역·학생·현장·참가비 근거 줄]
                                     write_file → /out/<event_id>/{draft.md, checklist.md, event.ics}
                                     submit_registration(notice_id, summary)  [외부 행동, 승인 인터럽트]
                               response_format = Verdict{decision: act|hold|silent, reason, evidence[{line, quote}], hold_question?}
                          ├─ guard: act 라고 해도 check_eligibility 가 ineligible 이면 silent 로 강제 (guard_override 기록)
                          ├─ 승인: y → outbox/<notice>.json (모의 제출) / n → history.rejected[+사유]
                          └─ trace: records/<run_id>.jsonl
```

- `oppagent/eligibility.py`: 나이(만 N세~M세, N세 이하, 출생연도)·지역(프로필 지역과 비교)·학생·현장/온라인·참가비를 정규식으로 보고 `{rule, line_no, quote, verdict}` 를 낸다. "청년"만 있고 숫자가 없으면 unclear.
- `oppagent/gate.py`: 위 결과와 `oppagent/history.py` 의 이력(seen/applied/rejected, 제목·주최·마감 기반 중복 판정)으로 silent 를 정한다. 나머지는 escalate.
- 정정 공지(`type: correction`)는 중복으로 보지 않고 다시 판단한다. 마감·자격·참가비가 바뀌었으면 이미 지원한 공고라도 에이전트에게 올라간다.

## Deep Agents 를 쓴 부분과 한계

`deepagents==0.7.46` 의 `create_deep_agent` 한 번 호출로 에이전트를 만든다(`oppagent/agent.py`).

| 쓴 것 | 어디에 |
|---|---|
| 내장 파일 도구 `read_file`·`write_file` (+ `FilesystemBackend(virtual_mode=True)`) | 공고·프로필 읽기, `out/<event_id>/` 에 초안·체크리스트·.ics 쓰기. 루트는 workspace 폴더로 가둠 |
| 커스텀 도구 3개 | `lookup_history`, `check_eligibility`(읽기), `submit_registration`(외부 행동) |
| 사람 승인 interrupt (`interrupt_on={"submit_registration": {"allowed_decisions": ["approve","reject"]}}`) + `checkpointer=InMemorySaver()` | 제출 직전에 그래프가 멈추고 runner 가 `승인? [y/N]` 을 묻는다. `Command(resume={"decisions": [...]})` 로 재개. 거절은 사유와 함께 에이전트에게 돌려준다 |
| `response_format` (구조화 출력) | `Verdict` 스키마. 모델이 안 정하고 끝나는 일을 막는다 |

쓰지 않은 것: 서브에이전트(`task`), 장기 메모리 스토어, `write_todos`(0.7.46 기본 스택에 없음). 기억은 `history.json` 한 파일이고 에이전트 폴더 밖에 둔다(`lookup_history` 로만 접근).

한계(솔직하게):

- 입력은 고정 fixture(공고 15건 = 공개 공고 발췌 14건 + 합성 1건 `ck-202612030016-noage`("청년" 나이 숫자를 지운 변형), 이벤트 16건 중 정정 공지 1건도 합성)이고 라이브 수집은 이 저장소 밖이다.
- 자격 판정은 한국어 정규식이다. 처음 보는 표현은 놓칠 수 있다(놓치면 에이전트가 읽고 판단한다).
- 제출은 모의(`outbox/*.json`, `"mock": true`)다. 실제 접수 사이트에는 아무것도 보내지 않는다.
- LLM 실행마다 결과가 조금 달라진다. 같은 act 라도 모델이 가끔 `submit_registration` 을 부르지 않고 끝낸다(`act_no_submit`, 결정은 act 로 센다). 점수는 1회 실행 값이다.
- `[L<n>]` 인용 검사는 줄 번호와 quote 가 공고에 있는지만 본다. 초안 문장이 사실인지(예: 모델이 지어낸 "회의 시간 50% 단축" 같은 아이디어 문장)는 검사하지 못한다.
- 정확도는 15~16건짜리 표본이라 모델 간 차이를 통계적으로 말할 수 없다.

## 평가 (`eval/score.py`)

라벨 `eval/labels.json` 은 이벤트 16건 × 프로필 2개. 모델 호출 1회씩(단일 실행), 가격은 2026-12-07 OpenRouter `/api/v1/models` 의 값이고 캐시 할인은 계산하지 않았다.
아래 표의 원자료(혼동행렬·틀린 이벤트·토큰·비용)는 `eval/results/<모델>.json` 에 커밋돼 있다(`eval/score.py --run` 이 쓰는 `summary.json` 사본).

| 모델 | 프로필 A(서울 35세) | 프로필 B(부산 28세) | 프로필 간 결정 변화 | 비용(두 프로필 합) |
|---|---|---|---|---|
| deepseek/deepseek-v4-flash (기본) | 16/16 | 16/16 | 3/3 | $0.049 |
| anthropic/claude-sonnet-5.5 | 16/16 | 15/16 | 2/3 | $1.60 |

- 게이트만(키 없음, `--gate-only`): silent 라벨은 프로필 A 6/6, B 4/4 를 걸러 내고 act/hold 를 silent 로 잘못 거른 것은 없다.
- 개인화: 같은 공고 3건의 결정이 프로필만 바꿔 달라진다 (`--diff`).
  - evt-10 부산 전용 공고: A silent → B act (지역 L1 "부산광역시")
  - evt-11 부산 센터 입주: A silent → B hold
  - evt-13 2차 발표평가(현장): A hold → B act (`onsite_ok`)
- `records/` 의 최신 deepseek 실행(2026-12-07, 위 표와 별개 재실행): A 16/16, B 16/16, 변화 3건.

## 실행 기록 (`records/`)

`bash scripts/make_records.sh` 로 전부 다시 만든다(deepseek 기본, `OPENROUTER_API_KEY` 필요, 약 $0.1·5분). 대화형 입력은 stdin 으로 흘려 넣어서 터미널 없이 재현된다.
스크립트는 임시 폴더(`.scratch/rec/out`)에 만든 뒤 마지막에 `records/` 로 옮기고 `SHA256SUMS` 를 다시 만든다. 03·05·06 은 기대한 결과(`act_rejected`·`act_submitted`)가 안 나오면(모델이 act 만 하고 제출을 안 부르는 경우) 최대 `TRIES`(기본 3)번 다시 돌고, 그래도 안 되면 `records/` 를 건드리지 않고 비정상 종료한다. 01·02 는 이벤트가 예외로 끝나거나 act 가 제출 없이 끝나(`act_no_submit`) 면 같은 방식으로 다시 돈다. 03~06 은 기록에 `error` 키가 있어도 기대와 다른 것으로 본다. `SHA256SUMS` 는 임시 폴더에서 6개 기록 id 를 명시해 만들고(`*.local.jsonl` 은 해시하지 않는다) 검증한 뒤에야 `records/` 로 옮긴다. 스크립트가 만드는 파일만 교체하고 `records/` 의 다른 파일은 지우지 않는다.
`records/` 는 `.gitattributes` 로 줄바꿈을 바꾸지 않게 해 둬서 아래 해시가 어느 OS 에서도 같다 (`cd records && sha256sum -c SHA256SUMS`).

| 파일 | 내용 | 보여주는 것 | SHA-256 (앞 16자) |
|---|---|---|---|
| `01-owner-full.jsonl` | 프로필 A 전체 16건, `--auto-approve y`(승인은 `approval.by: "auto"`, 사람이 누른 게 아님; act 6건 모두 제출까지 가 `act_no_submit` 없음) | act·silent(중복·이미 지원·전에 거절·학생 전용·지역)·hold(현장·참가비·"청년")·정정 | `2bcd81d13b3b9d7a` |
| `02-profile_b-full.jsonl` | 프로필 B 전체 16건, `--auto-approve y`(`by: "auto"`) | 같은 공고가 다른 결정으로 | `1aa1588386f9a3cc` |
| `03-reject.jsonl` | evt-02 한 건, 승인 프롬프트에 `n` + 사유를 stdin 으로 입력(`by: "owner"`, 대본 입력이라 실제 사람 클릭은 아님) | 승인 거절: `act_rejected`, 사유가 history 에 저장 | `5a1ae96de63741da` |
| `04-reject-replay.jsonl` | 같은 evt-02 를 `--keep-history` 로 다시 | `silent`, `rejected_before: 이번 달은 박람회 출품 안 함` (에이전트 호출 없음) | `bc626d692e457943` |
| `05-approve.jsonl` | evt-03 한 건, 프롬프트에 `y`(`by: "owner"`) | 승인: `act_submitted`. 산출물은 `05-approve-files/`(draft·checklist·.ics·outbox) | `ad45fc344c720e12` |
| `06-correction.jsonl` | evt-03 승인(`--auto-approve y`) 뒤 evt-15(마감 12/28 연장 정정) | 이미 지원한 공고의 정정이 silent 가 아니라 재판단되어 정정 제출 | `d7c851e58c0b477a` |

기록 한 줄(항상 있는 키): `{run_id, event_id, notice_id, type, profile, gate{verdict, reason, eligibility}, tool_calls[이름·인자·출력], verdict{decision, reason, evidence, hold_question}, guard_override, approval, submitted, final_action, hold_reason, reason, files_written, model, ts}`.

- `approval`: 승인 요청이 없었으면 `null`. 있으면 `{type: approve|reject, message?, by: auto|owner}`(한 이벤트에 요청이 여러 번이면 배열). `by: auto` 는 `--auto-approve` 와 runner 가 대신 거절한 경우(중복 제출·잘못된 notice_id·guard), `owner` 는 프롬프트에 답한 경우다. `message` 는 거절일 때만 있다. `history.rejected` 에 남는 건 `by: owner` 의 거절뿐이다(`--auto-approve n` 은 기록만 하고 기억하지 않는다).
- `.ics` 산출물: 백엔드(`SerialBackend`)가 write·edit 뒤에 한 곳에서 CRLF 줄바꿈, 75옥텟 접기, VEVENT 마다 `UID`(파일 경로 해시)·`DTSTAMP`(실행의 `--today` 날짜)를 맞춘다. 시계를 안 읽어서 기록이 재현된다.
- `reason`: 게이트가 거른 silent 는 게이트 사유, 그 외에는 `verdict.reason`(guard 가 뒤집었으면 guard 사유).
- 게이트에서 끝난 silent 는 에이전트가 안 돌아서 `model`·`tool_calls`·`verdict`·`files_written` 이 `null` 이고 `usage` 키가 없다. `usage{input_tokens, output_tokens}` 는 에이전트가 돈 이벤트에만 있다.
- 조건부 키: `verdict_mismatch`(승인된 제출이 나간 뒤 verdict 가 act 가 아닐 때), `error`(이벤트가 예외로 끝남. `final_action` 은 `error`, 이미 제출이 나갔다면 `act_submitted`).

## 기존 자산 vs 새로 만든 것

- 가져온 것: 저자의 비공개 공모전 스캐너에서 중복 판정(`oppagent/vendor/dedupe.py`)과 자격 정규식 일부(`oppagent/vendor/rules.py`)를 복사해 중립 문서로 정리했다.
- 새로 만든 것: 나이·현장·프로필 기반 지역 판정(`eligibility.py`), 이력(`history.py`), 게이트(`gate.py`), Deep Agent 연결·도구·프롬프트·승인(`agent.py`), 인용 검사(`cite.py`), 추적(`trace.py`), runner, 평가(`eval/score.py`), fixture·라벨, 테스트 64 passed, 1 skipped(live).

## 선택: LangSmith

`LANGSMITH_API_KEY` 와 `LANGSMITH_TRACING=true` 를 환경 변수로 주면 LangChain 이 알아서 추적을 보낸다. 코드에서 따로 하는 일은 없다.

## 개인정보

`data/` 의 프로필은 가상 값("Owner")이고, 공고는 공개 페이지 발췌이고 전화번호·이메일은 넣지 않았다(`tests/test_fixture.py` 가 검사). 실행 기록에는 키·토큰이 없다(커밋 전에 `sk-`와 키 값을 검색해 확인).
