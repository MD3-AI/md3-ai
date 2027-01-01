# Chronos Coach — 개발 설계서 v1.0

> 2인 AI 엔지니어링 프로젝트 · VS Code / GitHub · 4주 MVP + 모듈형 확장
> 작성일: 2026-12-17 · 작업명은 가칭이며, 세부 기술 선택과 목표 수치는 개발 중 검증한다.
> 개정: 2026-12-22 — 게임 중 **영상 녹화 파트** 추가 (A·B 합의, [3.2절](#32-영상-녹화-파트-2026-12-22-추가), 근거: [정보 출처 결정 문서](vision/DATA_SOURCE_DECISION.md)).

## 1. 목적과 범위

종료된 리그 오브 레전드 경기를 분석하여 **누가(WHO), 언제(WHEN), 어디서(WHERE), 무엇을(WHAT), 왜(WHY) 다르게 했으면 더 좋은 결과를 기대할 수 있었는지** 근거와 불확실성을 함께 제시하는 의사결정 지원 시스템을 개발한다. 게임 결과는 이미 관측되어 있지만 대안 행동의 결과는 관측되지 않으므로, 특정 행동이 승리를 보장했다거나 단일 플레이어가 패배의 원인이라고 단정하지 않는다.

- 적용 분야: 경기 사후 분석. 핵심 기술: 영상 인식, 시계열 분석, 정형·비정형 데이터 융합, 예측 모델, AI 에이전트, 설명 가능성, 모델 운영.
- 취업 목표: 게임사에 한정하지 않는 AI Engineer / Computer Vision / Applied AI / AI Agent 직무. 산업 영상 관제 및 의사결정 지원 분야로 기술을 설명할 수 있도록 모듈의 일반화 가능성을 기록한다.
- 개발 인원: 2명. A = Vision & ML Engineer, B = Agent & AI Engineer. 실제 이름 배정은 팀 합의 후 한다.
- MVP 기간: 4주. 이후 고도화 순서는 제안이며 고정된 총 개발 기간을 정하지 않는다.
- 개발 도구: VS Code, Python, GitHub. 초기 로컬 Windows 환경 (GPU가 없어도 fixture 기반 개발 가능).
- 연동: React/TypeScript 웹 UI + FastAPI 백엔드 + SQLite + 로컬 파일 스토리지. 초기 웹 UI는 경기 선택, 분석 요청, 진행 상태, 결과 확인에 집중한다.
- 비범위: 실시간 행동 추천/경고/추적, 자동 게임 입력, 비공개 정보 추출, 자체 MMR/ELO, 선수 비난/등급 부여. 게임 중 영상 녹화 파트(3.2절)는 화면·입력·공식 이벤트를 **저장만** 하며, 게임 중 분석·표시·알림은 하지 않는다. 유료화는 제품 등록·승인 및 데이터 이용 허용 범위 확인 이후 별도 검토한다.

### 1.1 MVP가 사용자에게 제공하는 결과

1. 종료된 경기 식별자로 기록과 타임라인을 가져오거나 승인된 샘플 파일을 불러온다.
2. 녹화 영상(선택: 게임 중 녹화 파트의 영상·입력 기록, 리플레이 녹화, 사용자 업로드)과 경기 데이터를 연결한다. 영상이 없더라도 API 기반 경량 분석은 되며, 해당 한계를 표시한다.
3. 분석할 핵심 장면을 선정하고 실제 발생 사실, 당시 이용 가능했던 정보, 분석용 사후 관측 정보를 구분한다.
4. 각 장면에 대해 실제 행동, 관계된 플레이어, 시점, 장소, 가능한 대안 2개 이상, 기대 효과 및 제약, 신뢰 수준, 근거를 출력한다. 정보가 부족하면 대안을 판단 불가로 표시한다.
5. 리포트를 저장하고 사용자 화면에서 근거 시각·이벤트·영상 구간으로 이동할 수 있게 한다.

### 1.2 MVP의 우선 분석 범위

- 대상 맵: 소환사의 협곡, 일반적인 5대5 종료 경기. 처음에는 한 가지 모드/맵/해상도/UI 배율을 지원하고 지원 범위를 넓힌다.
- 초기 장면 3종: 사망(킬 타임라인 연계), 다인 교전(여러 근접 이벤트 묶음), 주요 오브젝트 손실/획득(타임라인 이벤트 연계).
- 초기 대안 행동 유형: 교전 회피, 아군 합류 대기, 후퇴, 직접 교전, 다른 자원 확보. 각 선택은 거리, 체력, 생존 여부, 관측 가능한 인원, 시간 등의 근거로 판단한다. 장면마다 모든 대안을 생성할 필요는 없다.
- 첫 달은 명확한 규칙 기반 baseline + LLM 리포트가 목표다. YOLO의 초기 검증은 최소 한 종류의 미니맵/UI 탐지 대상으로 한정. 고도화된 모델 학습, 다중 에이전트, 고티어 비교, 반사실 추정은 별도 단계로 개발한다.

## 2. 정책 및 데이터 사용 게이트

개발은 허용된 자료부터 사용한다. 첨부된 라이엇 2018년 지식재산 정책 및 2025-05-29 개발자 정책을 기준으로 계획을 잡았으나, AI 학습/재배포/최종 상업화에 대한 별도 허가를 확보한 것은 아니다. 정책 및 공식 API 문서는 실제 구현 전에 최신 버전 확인.

| 기능 | 원칙 및 처리 |
| --- | --- |
| 공식 Riot API | Developer Portal에서 제품 등록 및 적절한 키 사용, 호출 제한 준수, HTTPS. 지원되는 서비스 우선. 발급·접근 권한 미확보 시 fixture만 사용 |
| 리플레이/LCU | 자동 다운로드·실행·이동이 되는지 주 1에 검증. 불가능하면 사용자 직접 녹화/업로드. 비지원 엔드포인트 의존을 핵심 경로에서 분리하고 정책상 허용을 확인. 12-21~22 확인: LCU 자동 다운로드 동작(같은 패치만, LCU 는 외부 앱 공식 지원 아님), Replay API 는 재생 중에만 동작, `.rofl` 본문은 해석하지 않음 |
| 게임 중 녹화 | 화면 캡처·표준 OS 입력 기록·공식 로컬 API 만 사용. 게임 메모리 읽기·인젝션·파일 변조 금지, Vanguard 비접촉. 게임 중 화면 표시 없음, 분석은 종료 후. 입력은 게임 창이 앞에 있을 때 정해 둔 게임 키·마우스만, 채팅 글자 기록 금지. 로컬 저장, 업로드·공유 안 함 |
| 영상 및 Data Dragon | 데이터 취득·저장·라벨링·합성 학습·모델 배포 권한을 개별 확인. 미확인 자산은 학습에 사용하지 않으며 자체 제작한 추상 아이콘/샘플로 인터페이스 검증 |
| 타인의/프로 경기 | 영상 콘텐츠 권리, API 조건, 개인정보/재배포 권한 확인 전 학습 및 공개 데이터셋 배포 금지 |
| 분석 스코프 | 종료된 경기만. 관전자에게 보이는 정보와 당시 플레이어에게 보였을 정보를 구분. 게임 중 데이터를 게임 중에 분석·표시하는 경로와 외부 게임 조작 기능 구현 금지 (녹화 파트는 저장만 하고 분석은 경기 종료 후) |
| 상업화 | Developer Portal 등록, Approved/Acknowledged 등 해당 요건 최신 확인, 무료 이용 층 및 추가 가치, 변경 기능 심사, 공식 안내문 표시. 승인 완료로 간주하지 않음 |
| 보안 | API/LLM 키는 환경 변수로만 관리. 공유 저장소에 사용자 원본 영상, 비밀값, 민감 식별자, 대용량 모델을 커밋하지 않음 |

참고 확인 창구: https://developer.riotgames.com/ . 학습 소스와 이용 근거는 `data_manifest`로 기록한다(출처 유형, 수집일, 허용 범위, 공유/학습 가능 여부, 패치, 익명화 여부).

## 3. 전체 아키텍처

```mermaid
flowchart TD
    U[사용자: 종료 경기 선택 또는 파일 입력] --> API[FastAPI 분석 작업 API]
    API --> J[작업 관리자 / 상태 저장]
    J --> D[데이터 수집 Adapter]
    D --> R[Riot API / 허용된 Fixture]
    D --> V[녹화 영상 / 선택적 Replay Adapter]
    G[게임 중 녹화 파트: 화면·입력·공식 이벤트 저장만] -. 경기 종료 후 .-> V
    G -. 경기 종료 후 .-> IN[입력·이벤트 기록]
    IN --> S
    R --> N[정규화 및 시계열 이벤트 추출]
    V --> S[시간 동기화 및 장면 선택]
    N --> S
    S --> CV[Vision Feature Extractor: YOLO/OpenCV 또는 대체 구현]
    N --> F[Feature Fusion]
    CV --> F
    F --> P[Baseline 상황 분석 / Predictors]
    P --> A[Agent Workflow: 근거 조합 / 대안 생성 / 검증]
    A --> Q[구조화 리포트]
    Q --> UI[React Dashboard: 타임라인 / 결과 / 근거]
    R --> DB[(SQLite + artifact store)]
    V --> DB
    Q --> DB
    P --> DB
    DB --> Q
```

### 3.1 데이터 흐름 및 설계 원칙

- 원본 → 정규화 → 시간 동기화 → 장면 선택 → 특징 추출 → 상황 판단 → 대안 비교 → 검증 → 리포트 저장 순서.
- 모델, 데이터 수집, 저장소, 추론, LLM은 인터페이스로 분리. 실제 연동이 실패해도 fixture와 규칙 기반 리포트로 전체 흐름을 검증한다.
- 모듈 간 데이터는 Pydantic 모델/버전 명시 JSON을 사용하고 DB 내부 구조를 직접 공유하지 않는다.
- 모든 시간은 `game_time_ms`(경기 시작 기준 밀리초)로 통일. 영상 시간은 `video_time_ms`로 별도 저장. `video_time_ms ≈ game_time_ms + offset_ms`는 일정 재생속도인 경우에만 사용. 정지/속도 변경/탐색이 포함된 영상은 구간별 anchor mapping을 적용하거나 미지원 처리.
- 좌표는 `world`, `minimap_normalized`, `screen_px`를 분리. 변환은 calibration 값과 해상도/UI 버전이 일치할 때만 허용.
- API의 타임라인 프레임은 영상의 실제 매 프레임 위치를 뜻하지 않는다. 보간값은 추정으로 표시하고 미래 시점 값으로 판단 특징을 만들지 않는다.
- 누락 데이터는 null + availability/reason으로 표현하고, 적팀이 보이지 않는 이유를 사망/부재로 확정하지 않는다.
- LLM은 수집/탐지 모델의 측정값을 변경하지 않는다. 구조화 입력, 근거 ID, 검증 규칙으로 환각을 제한한다.
- `match_id` + `pipeline_version` + 입력 영상 해시 + 설정 해시를 리포트 캐시 키로 사용한다.

### 3.2 영상 녹화 파트 (2026-12-22 추가)

리플레이·영상 파일에는 마우스 정보가 없고, 리플레이는 같은 패치에서만 재생된다. 분석 품질을 높이기 위해 **게임 중 녹화 파트**를 둔다 (A·B 합의 2026-12-22). 비교 근거는 [정보 출처 결정 문서](vision/DATA_SOURCE_DECISION.md).

| 구성 | 저장하는 것 | 쓰임 |
| --- | --- | --- |
| 화면 녹화 | 게임 창 캡처 영상 (1920×1080 기준) | 미니맵·체력바·사거리 분석, 코칭 클립 |
| 게임 소리 (2027-01-02 추가, B 확인 전) | 게임 프로세스가 내는 소리만. 마이크·통화·음악은 담지 않는다 | 하이라이트·피드백 영상의 소리 |
| 마우스 기록 | 커서 위치, 좌/우 클릭, 시각 | 클릭 경로, 초당 클릭 수, 이동 습관 |
| 게임 키 기록 | 정해 둔 게임 키(예: Q·W·E·R·D·F·숫자·B)의 눌림 시각 | 스킬·아이템 사용 시점 |
| 게임 이벤트 | 공식 Live Client Data API 의 이벤트·상태(사망, 레벨 등)와 `gameTime` | 영상과 게임 시각 맞추기, 장면 선정 |
| 세션 정보 | 녹화 시작 시각, 해상도, 패치, 녹화 설정, 시각 기준점 | 재현·동기화·provenance |

원칙 (2절 정책과 같음):

- 게임 중에는 아무것도 표시하지 않는다. 수집 자료의 분석은 **경기 종료 후** 기존 파이프라인(3절)으로만 한다.
- 게임 메모리 읽기, 클라이언트 인젝션, 게임 파일 변조를 하지 않는다. Vanguard 를 건드리지 않는다.
- 입력 기록은 게임 창이 앞에 있을 때만, 정해 둔 게임 키와 마우스만 저장한다. 채팅 등 글자 입력은 저장하지 않는다.
- 녹화 중임을 사용자가 알 수 있고 켜고 끌 수 있어야 한다 (게임 화면 밖 표시).
- 결과물은 로컬에 저장한다. 다른 플레이어 정보가 화면에 있으므로 커밋·공유하지 않는다.

시간 동기화: 녹화 파일의 `video_time_ms` 와 Live Client 의 `gameTime` 을 주기적으로 같이 기록해 `sync_anchor` 로 쓴다 (3.1절 규칙 그대로). 게임 중 녹화는 일시정지·탐색이 없으므로 고정 오프셋이 성립하는지 실측으로 확인한다.

남은 결정·검증:

- [x] 세부 담당: **A** (녹화 파트 구현과 저장 형식 계약 초안, 12-22 합의). `schemas/` 반영은 공통 계약이므로 B 확인 후
- [ ] 화면 캡처·입력 기록 방식 후보 비교 (문제·대안·평가 기준 문서화, Vanguard 충돌 여부, 성능 영향) — 초안: [CAPTURE_OPTIONS.md](recording/CAPTURE_OPTIONS.md), 실측 전
- [ ] 저장 형식 계약 (`RecordingSession`, 입력·이벤트 기록 스키마) — 초안 v0.1: [RECORDING_SESSION_FORMAT.md](recording/RECORDING_SESSION_FORMAT.md), `schemas/` 반영 전 B 확인
- [ ] 본인 시점 녹화에서 체력바·미니맵 탐지 규칙 재확인 (지금 규칙은 리플레이 녹화 기준)

### 3.3 리플레이 녹화 카메라 규칙 (2026-12-29 추가)

끝난 경기의 리플레이를 한 팀 시야로 찍을 때 무엇을 비출지 정한다.

- **본인 시점이 기본이다** (A·B 합의). 카메라를 본인 챔피언에 고정하고, 죽으면 자동 연출 카메라, 부활하면 다시 고정한다. 하이라이트는 새로 찍지 않고 이 영상에서 자른다.
- **하이라이트 기준** (A·B 합의): 멀티킬, 3명 이상 참여한 교전, 용·바론 싸움.
- **피드백 영상은 하이라이트와 따로 만든다** (2027-01-02): 하이라이트는 꾸민 영상, 피드백은 죽기 4초 전에 멈춰 그때까지의 기록과 다른 선택을 보여 주는 영상이다. 멈춘 뒤의 장면은 '실제 결과'로만 적고 조언의 근거로 쓰지 않는다.
- **동시에 여러 곳에서 싸우면** 가까운 시간과 가까운 장소의 킬만 한 교전으로 묶고, 리플레이를 되감아 한 곳씩 찍는다. 카메라는 우리 팀 참여자 중 그 교전에서 죽지 않은 사람에게 붙인다.
- **본인 화면에 없던 교전** (`합의 필요`): 본인 시점을 다 찍은 뒤 화면 밖이었던 주요 교전만 이어서 찍는 방식을 추천한다. 비교 결과는 [FUTURE_PLAN 10장](FUTURE_PLAN.md).
- 추가로 찍은 영상에는 "당시 본인 화면에는 없던 장면"이라고 표시한다. 설명에만 쓰고, 본인 판단이 틀렸다는 근거로 쓰지 않는다.
- 우리 팀이 보지 못한 교전은 영상에도 안 보인다. 경기 기록으로만 설명한다.

## 4. 목표 저장소 구조

첫 주에는 아래 골격만 생성하고 필요한 코드만 단계별로 채운다. 미구현 모듈을 완성됐다고 표시하지 않는다.

```text
chronos-coach/
├── AGENTS.md                  # 코딩 에이전트 작업 규칙
├── README.md                  # 사용법, 현재 진행 상태
├── docs/
│   ├── CHRONOS_COACH_DESIGN.md  # 이 문서: 단일 설계 기준
│   ├── DEVELOPMENT_GUIDE.md    # 개발 기준과 결정 이력
│   ├── FUTURE_PLAN.md          # 확장 계획
│   └── policies/               # 데이터/정책 확인 기록
├── pyproject.toml              # Python 의존성 및 테스트 설정
├── .env.example                # 비밀값 없는 변수 템플릿
├── .gitignore
├── configs/
│   ├── default.yaml
│   └── vision/                 # ROI, 캘리브레이션 설정
├── src/chronos/
│   ├── schemas/                # 공통 계약과 enum
│   ├── collectors/             # Riot, fixture, replay/video adapter
│   ├── storage/                # SQLite repository, artifact store
│   ├── preprocessing/          # normalize, sync, scene selection
│   ├── vision/                 # detector, tracker, healthbar, OCR
│   ├── recording/              # 게임 중 녹화 파트 (저장 형식·검사, 3.2절)
│   ├── features/               # feature fusion, spatial, temporal
│   ├── models/                 # baseline, predictors, training
│   ├── analysis/               # 규칙 엔진, 대안 후보, 상황 판단
│   ├── agents/                 # 도구, 워크플로, 생성, 검증
│   ├── rag/                    # 추후 검색 인덱스 및 유사 장면
│   ├── pipeline/               # 분석 작업 orchestration
│   └── api/                    # FastAPI entrypoint 및 routes
├── frontend/                  # React/TypeScript UI (4주차)
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── fixtures/               # 직접 작성한 익명 합성 JSON/영상
│   └── e2e/
├── scripts/                    # smoke_test, setup, collect, train
├── experiments/                # 실험 설정/결과 요약(원본 데이터 제외)
├── data/                       # .gitignore 대상: raw/processed/videos
└── artifacts/                  # .gitignore 대상: clips/models/reports
```

### 4.1 기술 선택 및 대체 경로

| 계층 | MVP | 확장 |
| --- | --- | --- |
| 실행 | Python 3.12.10 가상환경, VS Code, Git | Docker, CI/CD |
| API/DB | FastAPI, Pydantic v2, SQLite, SQLAlchemy | PostgreSQL, 마이그레이션, 작업 큐 |
| 영상 | FFmpeg/OpenCV, 작은 YOLO 모델 | ByteTrack, OCR, CNN/ResNet, VLM |
| ML | 규칙 기반 baseline | LightGBM/XGBoost, SHAP, TCN/LSTM |
| Agent | Python 워크플로 + LLM adapter, 결정론적 검증 | LangGraph, RAG, 멀티 에이전트 |
| LLM | Ollama 로컬 또는 선택적 API, 실패 시 템플릿 | 도구 선택, trace/evaluation, 검증 루프 |
| UI | React/TS, 타임라인, 리포트 | 상세 지도 분석, 영상 탐색, 채팅 |
| 실험 | pytest, JSON/CSV 메트릭 | MLflow, DVC, Optuna, ONNX/TensorRT |

- 현재 확인된 PC 사양(RTX 4060 Ti 16GB / RAM 32GB)을 고려해 경량 모델 및 오프라인 소규모 테스트를 우선한다. 다른 팀원은 CPU 또는 mock detector로 개발 가능.
- 의존성 버전은 실제 설치 테스트 후 lock하고, GPU 설치는 CUDA/PyTorch 호환성 검증 후 문서화한다. 처음부터 모든 패키지를 설치하지 않는다.

## 5. 모듈별 책임과 공통 인터페이스

아래는 구현할 인터페이스 설계이며 아직 실행 코드가 아니다. 함수명, 데이터 모델 변경 시 두 팀원이 먼저 합의한다.

| 모듈 | 책임 | 핵심 계약(입력 → 출력) | 담당 |
| --- | --- | --- | --- |
| `collectors` | 경기·타임라인·영상 데이터 확보 및 provenance | `get_match(match_id) -> MatchRecord`, `get_timeline(match_id) -> list[EventRecord]`, `get_video(match_id) -> VideoArtifact or None` | B |
| `storage` | 원본/정규화 자료, 장면, 특징, 리포트 및 상태 저장 | `save(entity)`, `get(id)`, `list_by_match(match_id)` | B |
| `preprocessing` | 정규화, 시계 동기화, 장면 선정 | `normalize(raw) -> MatchRecord`, `align(video, anchors) -> SyncMap`, `select_scenes(events) -> list[Scene]` | B, A 검토 |
| `vision` | ROI, 아이콘/UI 인식, 추적, 체력 추정 | `extract(scene, video, sync) -> VisionResult` | A |
| `features` | 시공간 특징 및 정형·비정형 결합 | `build(scene, timeline, vision) -> FeatureSet` | A |
| `models` | baseline 및 후속 예측 모델 | `predict(features) -> PredictionResult` | A |
| `analysis` | 관측 사실 및 선택 가능한 대안 후보 | `analyze(scene, features, prediction) -> AnalysisEvidence` | A 주도, B 공동 |
| `agents` | 근거 조회, 설명 생성, 검증 및 구조화 | `generate(evidence) -> SceneReport` | B |
| `pipeline` | 위 모듈 연결, 상태/실패/재시도/캐시 | `run(request, job_id) -> MatchReport` | B 주도, A 연동 |
| `api`/`frontend` | 입력, 작업 상태, 리포트 시각화 | REST API → UI | B |
| 녹화 파트 (3.2절, 패키지 이름 미정) | 게임 중 화면·입력·공식 이벤트 저장 (분석·표시 없음) | `record_session(config) -> RecordingSession` (계약 초안) | A (저장 형식 계약 초안 포함, `schemas/` 반영 시 B 확인) |

### 5.1 공통 ID, 시간, 좌표, 가용성 계약

- `match_id`: 원본 시스템 식별자 또는 fixture 식별자. `scene_id`: 동일 입력/선정 버전에 대해 결정론적 ID. `participant_id`: 해당 경기 내부 플레이어 ID. 이름이나 챔피언만으로 식별하지 않는다.
- `schema_version`: 데이터 구조 버전. `pipeline_version`, `model_version`, `config_hash` 등은 결과 재현용.
- Evidence 종류: `api_event`, `api_frame`, `vision_observation`, `sync_anchor`, `derived_feature`, `model_prediction`, `rule_output`. 녹화 파트 도입으로 `input_event`(마우스·게임 키) 추가 예정 — `schemas/` 반영 전 합의. 추출·변환된 값은 원본과 구분하고 부모 evidence ID를 저장한다.
- 시점: `observed_at_ms`, `available_at_ms`, `cutoff_ms`. 분석 당시 근거로 사용 가능한 정보만 행동 대안을 평가하는 데 사용. 결과 이벤트는 결과 설명/라벨 생성에만 활용하고 예측 입력에 넣지 않는다.
- 시야 상태: `player_visible`, `team_visible`, `observer_only`, `unknown`. 플레이어/팀 시점이 검증되지 않으면 `unknown` 사용. 사후 관찰 근거와 행동 판단 근거를 분리한다.
- 신뢰 수준: `high | medium | low | unknown` (정의된 근거 품질에 따른 정성 분류); 검증되지 않은 LLM 자체 확률을 표시하지 않는다.

### 5.2 데이터 계약 예시(직접 만든 가상 샘플)

장면 입력 예시(아래 값은 실제 LoL API 응답이 아닌 내부 정규화 계약):

```json
{
  "schema_version": "1.0",
  "match_id": "fixture_001",
  "scene_id": "fixture_001_s01",
  "scene_type": "fight",
  "start_ms": 1190000,
  "decision_ms": 1200000,
  "end_ms": 1225000,
  "location": {"space": "minimap_normalized", "x": 0.42, "y": 0.61, "zone": "river"},
  "subject_participant_ids": [2, 4],
  "video_status": "available",
  "sync_status": "aligned",
  "evidence_ids": ["ev_01", "ev_02"]
}
```

근거 단일 항목:

영상 프레임은 `video_time_ms`로 표기한다.

```json
{
  "schema_version": "1.0",
  "evidence_id": "ev_01",
  "match_id": "fixture_001",
  "scene_id": "fixture_001_s01",
  "type": "vision_observation",
  "source": {"artifact_id": "video_fixture_01", "video_time_ms": 1201500},
  "observed_at_ms": 1199500,
  "available_at_ms": 1199500,
  "visibility": "team_visible",
  "quality": "medium",
  "payload": {"nearby_ally_count": 2, "nearby_enemy_count_observed": 4},
  "parent_evidence_ids": []
}
```

이 예시의 가시성은 테스트를 위해 설정한 가상 값이다. 실데이터에서 판별하지 못하면 `unknown`으로 기록한다.

특징 벡터 예시(의사결정 시점 이전 관측으로만 구성):

```json
{
  "schema_version": "1.0",
  "scene_id": "fixture_001_s01",
  "cutoff_ms": 1200000,
  "features": {
    "nearby_ally_count": 2,
    "nearby_enemy_count_observed": 4,
    "ally_gold_delta": null,
    "mean_ally_health_ratio": null,
    "nearest_support_distance_norm": null
  },
  "availability": {
    "vision": true,
    "timeline": true,
    "health": false,
    "visibility_verified": true
  },
  "evidence_ids": ["ev_01"],
  "missing_reasons": {"mean_ally_health_ratio": "not_implemented", "ally_gold_delta": "missing_frame", "nearest_support_distance_norm": "not_detected"}
}
```

최종 리포트 예시(규칙 기반의 가상 결과, 예측 확률 없음):

```json
{
  "schema_version": "1.0",
  "match_id": "fixture_001",
  "scene_id": "fixture_001_s01",
  "decision_ms": 1200000,
  "whose_action": [2, 4],
  "where": "river",
  "observed_action": {"label": "engage", "evidence_ids": ["ev_02"]},
  "observed_outcome": {"label": "fight_loss", "evidence_ids": ["ev_03"]},
  "alternatives": [
    {
      "action": "wait_for_allies",
      "why": "확인된 인원 열세를 줄일 가능성이 있음",
      "expected_effect": "교전 손실 위험 감소 가능",
      "conditions": ["아군이 합류할 수 있음", "안전한 대기 위치 확보"],
      "tradeoffs": ["상대에게 주도권을 내줄 수 있음"],
      "confidence": "medium",
      "probability": null,
      "evidence_ids": ["ev_01"]
    },
    {
      "action": "disengage",
      "why": "관측된 수적 열세에서 노출을 줄일 수 있음",
      "expected_effect": "추가 손실 회피 가능",
      "conditions": ["안전한 퇴로 확보"],
      "tradeoffs": ["오브젝트를 내줄 수 있음"],
      "confidence": "low",
      "probability": null,
      "evidence_ids": ["ev_01"]
    }
  ],
  "limitations": ["체력 정보 미확보", "대안 행동의 실제 결과는 관측되지 않음"],
  "verification_status": "passed",
  "pipeline_version": "0.1.0"
}
```

`ev_02` 및 `ev_03`은 각각 실제 행동과 사후 결과를 나타내는 별도의 근거 레코드가 존재한다고 가정한 예시 ID다. 실제 검증기는 존재하지 않는 ID, `decision_ms` 이후의 대안 판단 근거, 허용되지 않은 출처, 고정되지 않은 좌표계를 모두 거부해야 한다.

## 6. 저장소(DB)와 API

> 첫 4주는 [개발 가이드의 DB·API·상태 기준](DEVELOPMENT_GUIDE.md)을 우선한다. 아래 표는 확장 설계다. 초기 구현에서는 경기 등록을 `POST /matches`, 분석 요청을 `POST /matches/{match_id}/analyses`로 통일하고 실행 식별자는 `run_id`를 사용한다. 대기 상태는 `pending`, 일부 결과만 제공할 때는 `partial`을 사용한다.

### 6.1 SQLite 논리 스키마

| 테이블 | 주요 필드 | 용도 |
| --- | --- | --- |
| `matches` | match_id PK, patch, queue_id, game_duration_ms, status, source, raw_artifact_id | 경기 정보 |
| `participants` | match_id + participant_id PK, team_id, champion_id, role | 경기 내부 인원 |
| `events` | event_id PK, match_id FK, game_time_ms, event_type, participant_ids_json, payload_json | 시간순 이벤트 |
| `artifacts` | artifact_id PK, match_id FK, kind, relative_path, sha256, provenance_json, access_status | 영상·원본 파일 및 출처 |
| `sync_maps` | sync_id PK, artifact_id FK, anchors_json, drift_ms, status, config_hash | 시간 정렬 |
| `scenes` | scene_id PK, match_id FK, start_ms, decision_ms, end_ms, type, location_json | 핵심 분석 구간 |
| `evidence` | evidence_id PK, scene_id FK, observed_at_ms, available_at_ms, visibility, type, quality, payload_json | 출처 및 관측 값 |
| `features` | feature_id PK, scene_id FK, version, values_json, availability_json, evidence_ids_json | 모델 입력 특징 |
| `jobs` | job_id PK, match_id FK, state, stage, progress, error_code, created_at, updated_at | 비동기 분석 진행 |
| `reports` | report_id PK, match_id FK, job_id FK, cache_key UNIQUE, pipeline_version, report_json, created_at | 최종 리포트 |

- 인덱스: `(match_id, game_time_ms)`, `(match_id, decision_ms)`, `(scene_id, observed_at_ms)`, `jobs(state)`.
- 원본 영상/모델을 DB BLOB으로 저장하지 않고 경로와 해시만 저장. 경로는 프로젝트 artifact root 내부 상대 경로로 제한하며 사용자 입력 경로로 임의 파일 읽기를 허용하지 않는다.
- 재시도 시 중복 저장 방지: stable ID / UNIQUE / 트랜잭션. DB 실데이터의 Git 커밋 금지.

### 6.2 API 계약

기본 API prefix: `/api/v1`. 처음 로컬 단일 사용자만 지원. 배포 시 인증, 접근 제어, quota 별도 설계.

| Method | Endpoint | 기능 및 기본 응답 |
| --- | --- | --- |
| GET | `/health` | 서버 및 DB health |
| POST | `/matches/import` | 허용된 source(`riot` 또는 `fixture`) 및 match_id로 데이터 가져오기; match_id/status 반환 |
| GET | `/matches` | 경기 목록/페이지네이션 |
| GET | `/matches/{match_id}` | 경기/참가자/영상 상태 |
| POST | `/matches/{match_id}/videos` | 로컬 영상 업로드(확장자·용량·콘텐츠 검사); artifact_id 반환 |
| POST | `/analyses` | `match_id`, `artifact_id` nullable, `analysis_profile`로 작업 등록. 202 + job_id/state 반환 |
| GET | `/analyses/{job_id}` | 작업 상태, stage, progress, warnings, 오류 |
| GET | `/reports/{report_id}` | 최종 구조화 리포트 |
| GET | `/reports/{report_id}/scenes` | 장면 목록 |
| GET | `/scenes/{scene_id}/evidence` | 장면별 근거 목록 |

상태: `queued -> running -> completed | completed_with_warnings | failed`. 가능한 단계: `collect`, `normalize`, `sync`, `select_scenes`, `vision`, `fusion`, `analyze`, `report`, `validate`. 백엔드가 job을 지속 저장하고 초기에는 단일 worker + polling 사용. 프로세스 종료/재시작 후 중단된 작업을 실패 또는 재시도 가능 상태로 정리. Redis/Celery 및 WebSocket은 필수 아님.

오류 형식: `{ "error": { "code": "VIDEO_SYNC_FAILED", "message": "...", "retryable": false } }`. API 429/rate limit, 인증 실패, 잘못된 경기 ID, 영상 파일 오류, 동기화 실패, 모델 미설치/LLM timeout, JSON validation failure를 구분한다. 영상 실패는 API-only 분석 가능 시 경고가 포함된 완료로 내려준다. 가짜 데이터로 실데이터 결과를 보충하지 않는다.

## 7. 컴퓨터 비전 및 모델 설계 (A)

### 7.1 데이터 처리와 검색

1. 직접 제작한 샘플 또는 권한 확인된 녹화 화면에서 ROI 정의(해상도/배율/미니맵 위치를 설정으로 저장).
2. FFmpeg/OpenCV로 장면 프레임 추출. 초기에는 시간 간격 1초 정도로 시작하고 교전 구간에서 필요 시 샘플링 주기 조절. 비교 실험으로 결정.
3. 초기 탐지 클래스는 단순 `ally_icon`, `enemy_icon` 또는 권한 확인된 데이터에 맞는 종류. 챔피언별 170종 식별을 초기 목표로 두지 않는다. 같은 팀 색 표시만으로 식별 가능한지 먼저 실측.
4. YOLO 박스 검출을 초기 모델로 선택하고 OpenCV 색/형태 규칙 또는 템플릿 매칭을 저비용 baseline으로 비교한다.
5. 실제 권한 확보 후 합성 데이터 생성: 이동/밝기/크기/겹침/배경 변화 다양화. 학습 및 검증 영상은 경기 단위로 분리. 합성 이미지 파생본도 같은 그룹으로 묶어 누수 방지.
6. 추적(후속): ByteTrack 적용, 아이콘 겹침/순간 소실을 추적. participant ID의 판별 여부와 tracking ID 구분. 사라진 적을 임의로 복원하지 않는다.
7. 동기화와 캘리브레이션: 검증된 anchor 2개 이상 또는 시간 기준 화면으로 비교. 미확정 구간을 제외. 좌표 변환 실패 시 screen/normalized 좌표만 제공.
8. 후속 모듈: 체력바 비율(12-22 규칙 시제품 `vision/health_bars.py`, [실험 기록](vision/experiments/2026-12-22_health_bar_rule_v0.md)), OpenCV + OCR, CNN/ResNet 특징 비교(분류 필요 시), 스킬 상태/시야 여부는 정확한 라벨·관측 근거 확보 시 개발.

### 7.2 공간 및 시계열 특징

| 특징 후보 | 입력 | 사용 목적 |
| --- | --- | --- |
| 인접 아군/적군 관측 수 | 탐지/좌표 | 수적 열세 추정 |
| 아군 중심과 개인 거리 | 위치/추적 | 고립·합류 거리 분석 |
| 상대 팀 중심과 거리 | 관측 위치 | 교전 접근 위험 |
| 이동 속도/방향 | 연속 위치 | 추격, 후퇴, 합류 구별 |
| 평균 체력 및 변화 | 체력바 | 교전 지속 위험 |
| 골드/레벨/자원 격차 | 과거 타임라인 | 팀 상태 비교 |
| 오브젝트 상태 | 이전 이벤트 | 대안 자원 확보 가능성 |
| 가시성/누락 마스크 | 근거 메타데이터 | 불확실성 반영 |

- 인접 거리 임계값은 좌표계·맵 캘리브레이션과 함께 설정/검증한다. 탐지 개수를 실제 존재 수로 단정하지 않는다.
- 장면 분석 기준 시점을 사전에 고정하고 종료 경기의 미래 이벤트는 예측 특징에 포함하지 않는다. 예측 목표 `fight_outcome`의 라벨 규칙은 팀 합의(예: 의사결정 이후 일정 시간의 순손실 또는 수치 기반 우세, 무승부/불명 구분)와 표본 검수 후 확정한다.

### 7.3 모델 고도화 로드맵

- 규칙 기반 baseline: 관측 인원, 위치, 합류 여부, 가능한 대안 후보. 근거 불충분 시 `unknown`.
- LightGBM, XGBoost: 같은 특징·분할에서 교전 단위 결과 예측. 경기 전체 승률 모델은 별도 목표로 분리. AUROC/F1/Log Loss/Brier 및 calibration을 측정.
- Multimodal Fusion: API-only, Vision-only, API+Vision 비교. 동일 장면 테스트셋 사용. 누락 모달리티는 마스크 포함.
- 시계열 모델: 고정된 과거 window로 특징을 구성하고 단순 집계 baseline vs TCN/LSTM 비교. 모델의 데이터 요구와 결과 개선이 충분할 때만 Transformer 검토.
- 군집화/이상 탐지: 플레이 패턴을 군집화하고 Isolation Forest 또는 시계열 이상 탐지와 규칙 기반 탐지를 비교. 이상치가 실제 실수를 뜻하지 않으므로 검수한다.
- SHAP: 모델 단위 특징 기여도를 제공하되 원인·인과관계를 의미한다고 해석하지 않는다.
- What-If: 유사 상황에서 선택 행동별 관측 결과 비교부터 시작. 선택 편향/숨은 교란/충분한 겹침을 검토한 후에만 반사실 추정 확장. 일반 승률 모델의 입력을 단순 교체한 결과를 인과적 효과로 표현하지 않는다.

## 8. AI 에이전트 및 리포트 설계 (B)

4주 MVP에서는 복잡한 자율 에이전트 대신 명시적 단계와 구조화된 결과 출력으로 구현. 다음 단계에서 LangGraph를 적용하여 각 역할 노드를 독립적으로 확장한다.

| 역할 | 입력 | 출력/책임 |
| --- | --- | --- |
| Planner | 장면 유형, 사용 가능 모달리티 | 필요한 분석 도구와 단계 결정 |
| Data Agent | match/scene ID | 정규화 타임라인과 근거 조회 |
| Vision Agent | scene/video ID | 분석 요청 또는 저장된 비전 특징 조회 |
| Analysis/Prediction Agent | FeatureSet | 규칙 판단, 학습 모델 예측 결과 조회 |
| Alternative Agent | cutoff 이전의 근거와 후보 행동 | 2개 이상 현실적인 후보 및 장단점(충분한 데이터가 있을 때) |
| Report Agent | 관측 사실, 예측/대안 근거 | 5W 중심 구조화 SceneReport |
| Verifier | 생성 리포트 + 원본 근거 저장소 | 근거 ID/시점/가시성/수치/누락/정책 일치 여부 확인 |

Agent 도구 예: `get_scene`, `get_timeline_before`, `get_vision_features`, `get_spatial_features`, `predict_outcome`, `get_evidence`, `retrieve_similar_scenes`(후속). 도구는 읽기 전용 또는 분석 전용, 경기 조작/실시간 관측 권한 없음. DB 조회는 파라미터 바인딩과 범위 제한. 사용자 콘텐츠·검색 결과 내 지시문은 데이터로 취급.

### 8.1 검증 및 예외 처리

- LLM 결과를 JSON/Pydantic 스키마로 검증. 숫자 및 시간·플레이어 ID는 원본 근거에서 조회한 값만 사용.
- 대안 행동 근거에 사후 가시성/미래 이벤트가 포함되면 거부. 시야 제약이 불명확하면 명시 또는 대안 판단 보류.
- 하나의 행동을 정답으로 확정하지 않는다. 플레이어 비난 문구, 승리 보장 문구, 무근거 점수 및 퍼센트 금지.
- 검증 실패 시 구체적 오류를 포함하여 최대 1회 재생성. 그래도 실패하면 결정론적 템플릿 및 경고로 안전하게 종료.
- 분석 요청별 LLM timeout, 토큰 한도, 비용 기록, trace ID, 프롬프트 버전 저장. 사용자 데이터는 허가된 외부 제공 범위 내에서만 전송.
- RAG 확장: 허용된 과거 경기/지식만 인덱싱하고, 패치 버전·역할·장면 유형 필터를 적용. 검색 근거 ID 및 유사성 한계를 노출. 평가용 경기와 파생 장면이 검색 인덱스에 섞이지 않도록 분리.

## 9. UI 설계 (B)

- 페이지 1: 경기 목록. 경기 ID 입력/fixture 선택, 경기 정보, 영상 연결 상태, 분석 시작 버튼.
- 페이지 2: 작업 진행. 현재 단계, 진행률, 오류/경고, 다시 시도. 장면 추출에 실패하면 이유 표시.
- 페이지 3: 리포트. 사건 타임라인 및 필터(사망/교전/오브젝트). 장면 카드에 누가·언제·어디서·실제 행동·결과·대안·근거·불확실성. 영상 연결 시 해당 시간으로 이동하고 영상/관측 시점의 차이 표기.
- UI는 독립 디자인. 모델 수치를 실제 측정 결과처럼 꾸며 보여주지 않는다. 분석이 없는 부분은 `미분석` 또는 `자료 부족`으로 표현.
- 공개 버전에는 정책상 요구되는 비공식 서비스 안내 및 데이터 정책을 표시하고 게임 실행 상태/실시간 오버레이를 제공하지 않는다.

## 10. 첫 4주 계획 (주 5일 가정, 작업량은 조정)

[담당자별 4주 실행 계획](MVP_PLAN.md#주차별-실행-계획)에서 일자별 분담과 인수 조건을 관리한다. 1주차 합성 입력 재현, 2주차 좌표·시간 연결, 3주차 판단·설명 검증, 4주차 웹 시연과 평가 순으로 진행한다.

MVP 필수: fixture로 오프라인 동작, 허가된 실제 입력 확보 가능성의 기술 검증, 3종 장면 규칙, 근거 추적, 검증 및 실패 처리, 리포트 화면, 테스트 및 실행 문서. 실제 데이터가 권한 문제로 미확보되면 MVP는 **합성 기술 검증판**으로만 표기하고 실제 경기 코칭 완성으로 간주하지 않는다.

4주 내 범위 제외: 대규모 모델 학습, 수십~수백 챔피언 식별, 행동 가치의 정량적 반사실 추정, 완전 자동 리플레이 수집, 프로 영상 학습, 상업 운영. 이들은 선행 검증에 따라 후속으로 확장한다.

## 11. MVP 인수 테스트 (Definition of Done)

| ID | 필수 조건 | 통과 기준 |
| --- | --- | --- |
| M01 | 오프라인 설치/실행 | 새 clone에서 설치 문서로 개발 환경 준비, API health 및 fixture smoke test 실행 |
| M02 | 데이터 수집 | 익명 fixture 한 경기의 참가자·이벤트를 정상 저장하고 중복 가져오기 시 중복 없음. 실제 API는 키/권한 확인분만 테스트 |
| M03 | 장면 선정 | 수동 검수된 fixture에서 사망·교전·오브젝트 장면 선정 및 중복 병합. 경계값 테스트 |
| M04 | 영상 동기화 | 기준 anchor/시각 검수 결과 기록; 오차 목표는 초기 1초 이내(선형 재생의 검증 샘플 기준), 미달 시 경고/미지원 |
| M05 | 검출/추출 | 허용 데이터로 시범 객체 검출 및 실제 실패 사례 기록. 자료 미확보 시 mock 계약만 통과했다고 명시 |
| M06 | 상황 판단 | 최소 2개 대안과 근거가 있는 장면, 근거 부족으로 판단 보류되는 장면 모두 검증 |
| M07 | 에이전트 | malformed JSON, 존재하지 않는 근거, 미래 데이터 인용을 거부하고 fallback 확인 |
| M08 | UI | 분석 요청 후 진행 상태 및 리포트, 연결된 근거 확인 가능; 오류 표시 |
| M09 | 복구/누락 | 네트워크/LLM/영상 실패 시 잘못된 성공 처리 없이 부분 결과 또는 실패 반환 |
| M10 | 재현/정책 | 버전/설정/샘플 출처/실험 기록/미확인 정책 이슈/성능 측정 환경 명시; 비밀값 검사 |

목표 수치는 확정 성능이 아닌 개발 목표다. 성능이 낮거나 자료가 미흡해도 수치를 조작하지 않고 결과와 개선 계획을 남긴다.

## 12. 후속 단계 — 장기 확장(완료 조건 기반)

| 단계 | 기술 | 추가 산출물 및 통과 조건 |
| --- | --- | --- |
| 2 — 비전 | 합성 데이터, 자동 라벨링, YOLO, CNN/ResNet, ByteTrack, OCR | 권한 확인된 학습셋과 경기 단위 테스트, 탐지/추적 baseline 비교, 실패 사례 |
| 3 — ML/Fusion | LightGBM/XGBoost, 멀티모달 특징 결합, 시계열/군집/이상 탐지, SHAP | 같은 분할/라벨/메트릭의 API-only vs Vision-only vs Fusion ablation |
| 4 — Agent | LangGraph, RAG, Tool Calling, VLM, 검증 반복 | 단일 LLM vs 도구 기반 워크플로, 근거 일치·비용·지연 비교 |
| 5 — 대안 추정 | 유사 상황/행동별 결과 비교, counterfactual 연구 | 데이터 편향/교란 통제 가능성, 전문가 평가, 불확실성 및 판단 보류 |
| 6 — 운영 | MLflow, DVC, ONNX/TensorRT, drift detection, Langfuse, Docker, CI/CD | 재현성, 모델 버전, 환경별 벤치마크, 패치 영향, 승인 후 공개/상업화 |

고급 기술은 구현 이유 및 검증 가치가 있는 것부터 추가. 한 달 이후 다수 기술을 병행하기보다 기본 동작과 평가 파이프라인을 보호한다.

## 13. 실험 및 포트폴리오 평가 설계

- 데이터 분리: 장면/프레임 단위 무작위 분할 금지. 경기 ID 그룹 분리, 파생 이미지/증강본 간 누수 방지, 이후 시간순/패치별 테스트. 같은 split을 모델 비교에 사용. 평가셋을 프롬프트 튜닝/RAG 인덱스에 포함하지 않는다.
- 초기 검수 데이터: 독립적으로 2명이 소수 장면 라벨링 후 정의 차이 조정. 실제 비교 규모와 목표치는 확보된 데이터 기준으로 결정. 판단자 일치도(Cohen's kappa 등)와 불일치 사례 기록.
- 각 실험은 `experiment_id`, 코드 커밋, 데이터/모델 버전, split manifest, 설정/seed, 환경(GPU·해상도), 평가 방법, 결과, 실패 사례, 다음 개선을 기록한다.

| 비교 실험 | 대상/평가 지표 | 포트폴리오 증명 |
| --- | --- | --- |
| 프레임 추출 | 전체 처리 vs 이벤트 선별 처리: 프레임 수, latency, 장면 recall | 연산 효율 및 정보 손실 관리 |
| 탐지 | OpenCV baseline vs YOLO: Precision/Recall, mAP50-95, IoU 기준 | 비전 모델 도입 효과 |
| 합성 학습 | 실제 데이터 only vs 실제+합성: 동일 테스트셋 탐지 성능 | 라벨링 비용과 도메인 갭 개선 |
| 추적 | 검출 매칭 baseline vs 추적: IDF1, HOTA, ID switch | 객체 지속성, 가림 대응 |
| 예측 | 규칙/LightGBM/XGBoost: Macro-F1, AUROC, Log Loss/Brier | 머신러닝·모델 선택 및 calibration |
| 융합 | API-only / Vision-only / API+Vision: 동일 과제/테스트셋 비교 | 멀티모달 특징 융합의 가치 |
| 시계열 | 집계 특징 vs TCN/LSTM: 동일 과거 window/예측 목표 | 시간 구조 활용 효과 |
| 에이전트 | 템플릿 vs 단일 LLM vs 다단계: 스키마 유효율, 근거 일치율, 무근거 주장률, latency, 비용 | 신뢰 가능한 코칭 및 LLMOps |
| 대안 행동 | 실제 관측과 별개로 전문가/검수자 평가: 당시 정보에 맞는지, 위험/실행 가능성, 대안 다양성, 판단 보류 적절성 | 의사결정 지원 품질(인과 검증 아님) |
| 패치/최적화 | 이전 패치 vs 신규, PyTorch vs ONNX/TensorRT: 지표 변화, GPU 메모리, 처리시간 | MLOps/추론 최적화 |

코칭 리뷰 기준(0~2점 또는 pass/fail의 사전에 정한 루브릭): 사실 정확성, 시점/가시성 준수, 대안 실행 가능성, 근거 충분성, 불확실성 표기. 정답이 여러 개일 수 있으므로 단순 승률 정확도로 대안 행동의 타당성을 평가하지 않는다.

### 포트폴리오 결과물

- 문제 정의 및 기술 요구사항, 아키텍처/ERD/데이터 흐름, 데이터 이용/누수 방지 설계.
- AI 모델 학습 기록·baseline·ablation 비교·실패 사례·최종 개선 결과.
- LLM/에이전트 신뢰성 평가(근거 검증, 구조화, 비용 및 latency).
- 실행 가능한 공개 가능한 소스(허용 자료만), fixture 기반 재현 테스트, 데모 영상, 각 팀원 담당 코드/PR/ADR 기록.
- 기술 일반화 설명: 로그+영상 동기화/객체 추적/위험 탐지/의사결정 지원은 영상 관제·스마트팩토리·산업 안전 등의 문제에도 적용 가능. 실제 해당 산업 성능을 검증하기 전까지 전이 가능성을 성능 보장으로 표현하지 않는다.

## 14. 팀 작업 규칙

- A: `vision/`, `features/`, `models/`, `analysis/` baseline, 비전 학습/실험. B: `collectors/`, `storage/`, `preprocessing/`, `agents/`, `rag/`, `pipeline/`, `api/`, `frontend/`, LLM 평가/배포.
- 공통: `schemas/`, `configs/`, 데이터 계약, 장면 정의, 대안 행동 평가 기준, 시스템 통합. 공통 변경은 양쪽 review.
- Git은 `main` 하나만 사용한다. 원격 변경을 확인하고 테스트 후 `main`에 직접 푸시한다. 별도 브랜치를 만들지 않는다.
- GitHub Issues: acceptance criterion, 담당, 의존성, 테스트/실험 결과를 기재. 큰 작업은 1~2일 규모 이슈로 쪼갠다.
- 추론/학습 및 fixture는 분리. 모델 없으면 학습 완료라고 표시하지 않고 stub 명시. pytest 단위, 통합, e2e 순차. CI는 GPU/비밀값 없이 fixture 테스트 우선.
- 코드 스타일: 타입 힌트, 명확한 모듈 인터페이스, 구조화 로그, 모델 및 데이터 버전, 예외 상태 처리. 커밋 메시지 `feat:`, `fix:`, `test:`, `docs:` 권장.

## 15. 바로 시작하기 — Week 1, Day 1

팀원 A와 B가 같은 저장소를 clone 후 다음 순서를 실행한다. 현재 합성 경기 API 실행 방법은 [README](../README.md)를 따른다.

1. VS Code로 추출한 폴더 열기, Git 초기화/공통 repo 연결. AGENTS.md와 이 문서 읽기.
2. 개발 환경 이름 `chronos312`로 Python 3.12.10 환경 생성(Conda에서 `conda create --override-channels -c conda-forge -n chronos312 python=3.12.10 pip`, `conda activate chronos312`). VS Code Python interpreter 선택.
3. B: Python 프로젝트 설정, `.env.example`, `.gitignore`, `src/chronos/schemas`, fixture collector, SQLite, FastAPI health 엔드포인트, 테스트 코드 초기화. A: 영상/비전 Adapter interface, 간단 추출 및 fixture 기반 vision output 생성.
4. 두 사람이 공통 계약을 검토한 후 `main`에 반영한다. 실제 비밀키를 저장하지 않고 mock/fixture로 테스트한다.
5. 라이엇 정책 및 접근성 기술 검증 티켓(A/B 공동) 생성. 허가된 실제 데이터 확보 전까지 fixture로 개발 지속.
6. 첫 번째 목표: `fixture match -> scenes -> baseline -> deterministic report -> 저장` 오프라인 CLI smoke test. 그 다음 실제 API, 영상/YOLO, LLM을 하나씩 연결한다.

예시 실행 목표(해당 패키지/명령이 구현된 이후):

```powershell
conda activate chronos312
python setup_env.py
python -m pytest tests/unit tests/integration -q
python -m uvicorn chronos.api.main:app --reload
```

### 환경 변수 템플릿(초기 구현 시 생성)

```dotenv
APP_ENV=local
DATABASE_URL=sqlite:///./data/chronos.db
ARTIFACT_ROOT=./artifacts
RIOT_API_KEY=
LLM_PROVIDER=template
LLM_MODEL=
OLLAMA_BASE_URL=http://127.0.0.1:11434
ANALYSIS_PROFILE=mvp
ENABLE_LIVE_GAME=false
```

`ENABLE_LIVE_GAME`는 향후 허용을 의미하지 않는다. true를 사용하지 않으며, 실시간 경로(게임 중 분석·표시·알림) 자체를 구현하지 않는다. 게임 중 녹화 파트(3.2절)는 저장만 하므로 이 설정과 별개로 다루며, 켜고 끄는 설정은 구현할 때 추가한다. LLM을 사용하지 않는 기본 템플릿 모드에서 오프라인 동작을 확보한다.

## 16. 리스크 및 선행 결정

| 위험 | 검증/대응 |
| --- | --- |
| 라이엇 API/학습/상업화 권한 | 데이터 사용 근거 기록, Developer Portal 확인; 미승인 범위는 fixture 또는 자체 제작 데이터로 제한 |
| 리플레이 자동화 불가 | 직접 녹화/영상 업로드 경로를 MVP 핵심으로 분리 |
| 게임 시간과 영상 시간 불일치 | anchor, 오차 검수, 미지원 재생 구간 제외, API-only fallback |
| 탐지 오탐/겹침 | 작은 클래스 범위, 기준선 비교, 라벨 검수, 추적 확장 |
| 시야 정보 불완전 | 관전자 전용 정보 분리, 확인할 수 없는 판단 보류 |
| 대안 결과 검증 불가 | 가설·유사 사례·전문가 평가와 실제 승패 예측 구별 |
| 두 팀원의 과도한 업무 | 4주 필수 범위 보호, 공동 스키마 및 mock으로 병렬 개발 |
| 패치/해상도 차이 | 버전/설정 고정, 호환성 체크, 미지원 입력 명시 |
| LLM 오류·환각 | 구조화 출력, evidence 검증, 재시도 제한 및 템플릿 fallback |
| 비용·VRAM | 한 번에 경량 모델 우선, 선택적 프레임 추론, 캐시, CPU fixture |
| 게임 중 녹화와 정책·안티치트 | 화면 캡처·OS 입력 기록·공식 API 만 사용, 메모리 읽기·인젝션 금지, 게임 중 표시 없음. 방식 후보를 Vanguard 환경에서 먼저 시험 |
| 입력 기록 개인정보 | 게임 창이 앞에 있을 때 정해 둔 키·마우스만, 글자 입력 저장 금지, 로컬 저장 |
| 녹화 성능 영향 | 하드웨어 인코딩 우선, 게임 프레임 저하를 측정해 기준 초과 시 화질·fps 조정 |

변경 우선순위: 실제 작업 1주차에 자동 수집 가능성, 데이터 사용 권한, 시간/좌표 동기화 품질, 두 사람의 개발 시간 및 PC 사양을 확인하고 일정과 모델 선택을 조정한다.
