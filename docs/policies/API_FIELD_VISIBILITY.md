# Riot API 필드 등급표 (초안 v0.1)

- 작성: ODK2(A) · 2026-12-21 · 상태: **초안, B 합의 필요** (공통 계약 `schemas/` 영역에 영향)
- 목적: API로 받은 값을 **판단 근거로 써도 되는지** 필드마다 정한다. 원본은 전부 받아 저장하되, 쓰임새는 이 표로 나눈다.
- 근거 원칙: [설계서](../CHRONOS_COACH_DESIGN.md) "당시 보이지 않았던 정보나 미래 사건을 대안 행동 판단 근거로 사용하지 않는다", 그리고 `validation.py`의 근거 자격 검사.

## 1. 등급 정의

필드마다 두 가지를 붙인다.

**시야 등급** — 기존 계약 `Visibility` 값을 그대로 쓴다.

| 등급 | 뜻 | 판단 근거 |
|---|---|---|
| `player_visible` | 분석 대상 플레이어 본인 화면·UI에 보임 | ✅ |
| `team_visible` | 같은 팀이 볼 수 있음. 모든 플레이어에게 공개되는 화면 정보(킬 알림, 점수판) 포함 | ✅ |
| `observer_only` | 관전자·API만 앎. 게임 중 그 팀은 볼 수 없음 | ❌ 결과 설명·평가·학습 정답에만 |
| `unknown` | 아직 확인 못 함 | ❌ 확인 전까지 `observer_only`처럼 다룸 |

**알 수 있는 시점** (`available_at_ms`)

| 값 | 뜻 |
|---|---|
| `event_time` | 이벤트가 일어난 순간부터 |
| `frame_time` | 1분 프레임 시각부터. 판단 순간보다 최대 60초 오래된 값이라 `MAX_OBSERVATION_AGE_MS`(현재 임시 5초)에 걸리면 현재 상태 근거로는 쓰지 못한다 |
| `game_start` | 로딩 화면부터 공개 |
| `game_end` | 경기가 끝나야 생김. **판단 근거로는 절대 쓸 수 없음** |

판단 순간 이후에 생긴 값은 등급과 상관없이 근거에서 빠진다(기존 검사가 처리).

"아군" = 분석 대상과 같은 팀. 등급이 "아군이면 A, 적이면 B"처럼 갈리는 필드는 표에 둘 다 적었다.

## 2. match-v5 경기 정보

| 필드 | 시야 | 시점 | 쓰임 |
|---|---|---|---|
| 패치, 큐, 맵 | `team_visible` | `game_start` | 데이터 구분 |
| 챔피언, 팀, 참가자 번호 | `team_visible` | `game_start` | 참가자 식별, 아이콘 연결 |
| 밴 | `team_visible` | `game_start` | 맥락 |
| 소환사 주문 | `team_visible` | `game_start` | 특징 (점멸 보유 등) |
| 룬 핵심 | `team_visible` | `game_start` | 특징. 세부 룬은 `unknown` |
| 포지션(`teamPosition`) | `team_visible` | `game_start` | Riot 추정값. 틀릴 수 있음 |
| 최종 K/D/A, CS, 골드, 피해량, 시야 점수, 핑 횟수, `challenges` | — | `game_end` | ❌ 근거 금지. 경기 요약·평가에만 |
| 승패, 경기 길이, 팀 오브젝트 합계 | — | `game_end` | ❌ 결과 설명·정답 만들기에만 |

## 3. 타임라인: 1분 프레임 (`participantFrames`)

| 필드 | 아군 | 적 | 시점 | 쓰임 |
|---|---|---|---|---|
| 위치 x, y | `team_visible` | `observer_only` | `frame_time` | 아군: 미니맵 탐지 점검. 적: 평가·자동 라벨 보조만 |
| 레벨 | `team_visible` | `team_visible` (점수판) | `frame_time` | 레벨 차이 특징 |
| CS | `team_visible` (점수판) | `team_visible` (점수판) | `frame_time` | 특징 |
| 현재·누적 골드 | `observer_only` (본인은 `player_visible`) | `observer_only` | `frame_time` | 본인만 근거. 팀 골드 차이는 근거 금지 |
| 체력·최대 체력 | `team_visible` | `observer_only` | `frame_time` | 1분 간격이라 한타 근거로는 부적합. 체력바 탐지로 대체 |
| 공격력·방어력 등 스탯 | `player_visible` (본인) / `unknown` (아군) | `observer_only` | `frame_time` | 본인만 |
| 누적 피해량 (`damageStats`) | `observer_only` | `observer_only` | `frame_time` | 평가에만 |
| 경험치 | `observer_only` (본인 `player_visible`) | `observer_only` | `frame_time` | 본인만 |

## 4. 타임라인: 이벤트

| 이벤트 · 필드 | 시야 | 시점 | 쓰임 |
|---|---|---|---|
| 챔피언 킬: 시각, 가해자, 피해자, 어시스트 | `team_visible` (킬 알림) | `event_time` | 생존 수, 한타 구간, 동기화 기준점, 결과 설명 |
| 챔피언 킬: 위치 | 아군이 가해자·피해자·어시스트면 `team_visible`, 아니면 `observer_only` | `event_time` | 안개 속 킬 위치는 근거 금지 |
| 챔피언 킬: 피해 상세 (`victimDamageReceived/Dealt`) | 피해자가 본인이면 `player_visible`(죽음 요약), 아니면 `observer_only` | `event_time` | 결과 설명·평가 |
| 특수 킬 (퍼스트 블러드, 멀티킬, 에이스) | `team_visible` | `event_time` | 결과 설명 |
| 용·전령·바론 처치 (종류, 팀) | `team_visible` (처치 알림) | `event_time` | 오브젝트 상황 특징, 결과 설명 |
| 용·전령·바론 처치: 위치 | `team_visible` (오브젝트 위치는 고정) | `event_time` | 특징 |
| 용 영혼 | `team_visible` | `event_time` | 특징 |
| 포탑·억제기 파괴 | `team_visible` (알림) | `event_time` | 남은 포탑 특징 |
| 포탑 방패 파괴 | `unknown` | `event_time` | 확인 전 근거 금지 |
| 와드 설치 | 아군 설치 `team_visible`, 적 설치 `observer_only` | `event_time` | 적 와드는 근거 금지 |
| 와드 제거 | 아군이 제거 `team_visible`, 적이 우리 와드 제거 `unknown` | `event_time` | 시야 특징 (확인 필요) |
| 아이템 구매·판매·사용 | 아군 `team_visible`, 적 `unknown` | `event_time` | 적 아이템이 점수판에 바로 반영되는지 확인 필요 |
| 레벨업 | `team_visible` (점수판) | `event_time` | 레벨 차이 |
| 스킬 레벨업 | 본인 `player_visible`, 그 외 `observer_only` | `event_time` | 본인만 |
| 현상금 (`OBJECTIVE_BOUNTY` 등) | `unknown` | `event_time` | 확인 전 근거 금지 |
| 경기 종료 | — | `game_end` | 결과 설명만 |

## 5. 다른 API

| API | 쓰임 | 제한 |
|---|---|---|
| account-v1, summoner-v4 | Riot ID → PUUID, 최근 경기 목록 | 경기 찾기용. 원본 ID는 커밋 금지 |
| league-v4 (티어) | 맥락 정보 | 자체 점수(MMR/ELO) 계산 금지 |
| champion-mastery-v4 | 참고 | 근거로 쓰지 않음 |
| spectator-v5 (진행 중 경기) | **사용 안 함** | 실시간 기능 금지 |
| Data Dragon (이름·수치) | 챔피언·아이템 이름과 수치 | 이미지 학습은 권한 확인 전 금지 |

## 6. 운영 규칙 (제안)

1. 원본 JSON은 받은 그대로 `data/raw/`에 저장한다. 커밋하지 않는다. 받은 날짜, API, 키 종류를 기록한다.
2. 원본을 `EventRecord`나 근거(Evidence)로 바꿀 때 이 표의 시야 등급과 `available_at_ms`를 함께 넣는다. 표에 없는 필드는 `unknown`.
3. 등급표가 바뀌면 버전을 올리고, 같은 경기를 다시 분석할 때 어느 버전으로 처리했는지 남긴다.

## 7. 확인이 필요한 것

- 점수판에서 적 아이템이 실시간인지, 마지막으로 본 시점 기준인지 → 적 아이템 이벤트 등급.
- 포탑 방패, 현상금 알림이 상대 팀에게도 보이는지.
- 아군 스탯을 클릭해서 볼 수 있는지 (현재 `unknown`).
- 필드 이름과 값 형식은 실제 응답 JSON을 받아 맞춘다. 이 표는 공개 문서와 기억에 기반한 초안이다.
