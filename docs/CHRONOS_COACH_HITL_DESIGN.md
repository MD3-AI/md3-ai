# Chronos Coach — HITL 기반 멀티모달 AI 학습 확장 설계서

- 작성 기준: 2026-12-29
- 목적: 기존 경기 사후 분석 시스템에 고티어 경기 영상, 멀티모달 모델, 사람의 피드백, 검증된 학습 데이터 관리 및 파인튜닝을 추가한다.
- 적용 위치: 기존 프로젝트 `docs/CHRONOS_COACH_HITL_DESIGN.md`
- 상태: 구현 제안서. 실제 최신 소스 코드/DB 구조에 대한 확인은 VS Code에서 작업을 시작할 때 수행한다.
- 팀: A 오동경(Vision/ML), B 이종수(Agent/AI); 공통 계약 및 평가 기준은 공동 합의.
- 환경: Windows, VS Code, Conda chronos312(Python 3.12), RTX 4060 Ti 16GB(이종수 PC), 기존 Ollama/FastAPI/Pydantic v2/SQLite/React 구조 유지.

## 0. VS Code 코딩 에이전트에 전달할 실행 지시

이 문서는 기존 설계서를 대체하지 않는 확장 명세다. 먼저 저장소의 AGENTS.md, README, 기존 설계서, 공통 스키마, DB 마이그레이션, API, 에이전트, 프론트엔드, 테스트를 읽어라. 기존 동작을 깨뜨리지 말고 실제 존재하는 이름과 경로를 우선 사용한다.

1. 현재 분석 결과가 반복적인 템플릿으로 표시되는 원인을 조사한다. 영상 누락, 근거 부족, 모델 미호출, 모델 실패, JSON 검증 실패, fallback 적용을 구분한다.
2. 현재 테스트 실행 결과와 변경 파일 계획을 제시한다. 공통 계약 변경과 팀원 영역 변경은 합의 필요 항목으로 명시한다.
3. 이번 작업은 P0~P1(원인 진단 및 피드백 저장 기능)부터 구현한다. 이후 단계는 완료 조건을 통과했을 때만 착수한다.
4. 기존 리포트를 덮어쓰지 않고 피드백 및 수정 이력을 별도 저장한다. 실제 동작하는 최소 기능과 테스트부터 만든다.
5. 외부 영상의 다운로드/AI 학습 권한 및 API 사용 범위가 확인되지 않았다면 실제 수집/학습을 실행하지 않는다. 직접 작성한 합성 fixture로 개발한다.
6. 실제 구현되지 않은 기능은 UI에서 완료/성공으로 표시하지 않는다. 모든 신규 기능은 합성 데이터로 재현 가능해야 한다.
7. 작업 종료 시 수정 파일, 테스트 명령/결과, 신규 사용 방법, 한계 및 다음 단계 목록을 반환한다.

## 1. 목표 및 비목표

### 목표

- 종료된 LoL 경기에서 WHO/WHEN/WHERE/WHAT/WHY와 가능한 대안을 근거 중심으로 도출.
- 고티어 경기와 일반 티어 경기에서 다양한 상황을 관찰.
- 영상 이해 결과와 공식 API 시계열을 동일 경기·시점으로 정렬.
- AI의 판단을 사람이 승인·거절·수정하고 근거를 추가하는 HITL(Human-in-the-Loop) 구현.
- 검증된 피드백을 RAG와 SFT(지도 파인튜닝)에 재사용하고, 충분한 선호쌍이 생기면 DPO를 비교 실험.
- 기존 템플릿, LLM, RAG, 파인튜닝 모델을 같은 평가셋으로 비교.

### 비목표

- 실시간 코칭, 오버레이, 게임 조작, 비공개 정보 노출, 별도 랭킹/MMR 제공.
- 챌린저의 행동을 무조건 정답으로 학습하거나 경기 승패를 개별 판단의 정답으로 취급.
- 실제 발생하지 않은 대안의 승률/인과효과를 근거 없이 산출.
- 피드백 저장 시 즉시 모델 가중치를 자동 업데이트.
- 영상 수백 건을 무조건 다운로드하거나 접근 제한을 우회.

## 2. 전체 구조

```mermaid
flowchart TD
    A[허가된 영상 또는 직접 생성한 fixture] --> G[수집 권한 및 출처 검증]
    B[공식 Riot MATCH-V5] --> G
    G --> C[경기 ID 매칭 / 시계 동기화 / 장면 선정]
    C --> D[Vision: 검출 / 추적 / VLM]
    C --> E[API 시계열 및 이벤트]
    D --> F[FeatureSet / Evidence]
    E --> F
    F --> H[Agent: Tool Calling + RAG]
    H --> V[구조화 출력 및 근거 검증]
    V --> R[SceneReport / MatchReport]
    R --> U[사람 검토 / 승인 / 수정 / 보류]
    U --> W[원본 보존 + 수정 이력]
    W --> Q[품질 / 권한 / 데이터 누출 검사]
    Q --> S[경기 단위 분할 및 데이터셋 버전 고정]
    S --> T[RAG 인덱스 또는 오프라인 SFT / QLoRA]
    T --> X[고정 평가셋 검증]
    X --> Y{승인 기준 통과?}
    Y -->|Yes| Z[수동 모델 승격]
    Y -->|No| N[기존 모델 유지 / 실패 분석]
    Z --> H
```

피드백 저장, RAG 갱신, 모델 학습, 배포는 별도 작업이다. 사람의 승인 없이 학습 모델을 운영 모델로 교체하지 않는다.

## 3. 영상 수집 및 데이터 권한

### 3.1 허용되는 수집 경로

| 출처 | 활용 방식 | 제한 |
|---|---|---|
| 공식 롤 클라이언트 | 권한이 확인된 리플레이를 직접 녹화(.webm/MP4) | 패치 변경 시 재생 제한, 공식 다운로드 한도 준수 |
| Challenger Replays 등 | 권리자에게 원본 제공 또는 다운로드 및 학습 허가 요청 | 제3자 영상 다운로드/학습 권한이 자동 부여되지 않음 |
| 공개 연구 데이터셋 | 라이선스와 원본 권리 확인 후 활용 | 데이터셋 라이선스만으로 Riot 자산 사용권이 확보되는 것은 아님 |
| 합성 fixture | 코드·통합 테스트용 | 실제 경기/모델 성능으로 보고하지 않음 |

참고 링크: https://www.youtube.com/@ChallengerReplays/about
라이엇 개발자 포털: https://developer.riotgames.com/docs/lol
라이엇 일반 정책: https://developer.riotgames.com/policies/general
공식 리플레이 안내: https://support.riotgames.com/ko-kr/league-of-legends/gameplay/replays-faq-pro-tips/
유튜브 다운로드 안내: https://support.google.com/youtube/answer/56100
연구 참고: https://tsunehiko.github.io/lol-v2t/ (원본 영상 직접 배포 아님), https://huggingface.co/datasets/boboyes/leagueoflegends-minimap (합성 이미지 예시, CC BY-NC 4.0 표기; 별도 권리 검토).

### 3.2 권한 게이트

`SourcePermission` (신규 또는 기존 provenance 확장):
- source_id, source_url, source_type, rights_holder, checked_at, permission_reference
- allow_download, allow_store, allow_analysis, allow_training, allow_publication (bool)
- expires_at nullable, restrictions, permission_status: pending/approved/denied/revoked
- 권한 불명 시 기본 false. 다운로드, 분석, 학습, 공개는 각 동작에 해당하는 권한을 별도로 검사.
- 실제 영상 학습 전 채널 운영자 및 필요한 권리자 허가와 Riot 정책 검토 기록을 보존. 비상업적 목적 및 익명화만으로 학습 허가를 대체하지 않는다.
- 닉네임/계정 ID/채팅/음성은 데이터셋과 공개 산출물에서 제외한다. 분석 내부에서 필요한 매칭 ID는 접근 제한된 원본 저장소에 보관하고 학습용 식별자는 비식별화한다.
- API 키, 원본 영상 및 실제 데이터는 Git에 올리지 않는다.

### 3.3 영상 가져오기

우선 로컬 파일 등록(MP4, WebM)을 구현한다. URL 수집기는 권한이 확인된 항목에 대한 선택 기능으로 P2 이후 구현할 수 있다.

권한이 확인된 영상만 대상으로 Windows Anaconda Prompt에서 영상 전용 다운로드를 테스트한다. 플랫폼이 허용하는 방법 또는 운영자가 제공하는 원본을 우선 사용한다.

```cmd
conda activate chronos312
python -m pip install -U "yt-dlp[default]"
python -m yt_dlp --version
python -m yt_dlp --no-playlist -f "bv[ext=mp4][height<=1080]" -o "data/raw/videos/%(id)s.%(ext)s" "허가된 영상 URL"
```

명령은 수동 실행 예시이며, 무조건적인 다운로드를 수행하는 기능이 아니다. 제공 포맷에 따라 실패할 수 있다. 실제 코드에서는 shell 문자열 연결 대신 인자 배열, timeout, 종료 코드 검사, 허가 ID, 다운로드 대상 제한을 적용. 오디오를 수집하지 않고 필요 시 로컬 전처리로 제거. 임의 URL/경로를 받는 공개 다운로드 API는 MVP에서 제외한다.

영상 등록 필드: artifact_id, source_id, match_id nullable, source_video_id, relative_path, sha256, duration_ms, width, height, fps, patch nullable, capture_mode, matching_status, permission_status. 기존 VideoArtifact와 artifacts 테이블 재사용을 우선한다.

권장 촬영: 1920×1080, 30 FPS, 1배속, 미니맵 크기 고정. 전체 관전자 영상은 observer_replay. 팀 시야/플레이어 POV는 실제 검증된 경우만 해당 capture_mode 부여. 출처 불명은 unknown.

## 4. 경기 매칭, 시간 정렬, 장면 선정 (B)

- Match ID는 공식 API 경기 식별자(예: KR_...)를 사용. YouTube video ID와 동일하지 않음.
- 후보 매칭은 허용된 출처의 날짜, 서버, 챔피언 조합, 경기 길이, 결과를 이용하고 수동 확인을 지원. 편집된 영상/복수 후보는 unmatched 또는 ambiguous를 유지한다.
- 공식 MATCH-V5 상세 및 타임라인을 받아 기존 MatchRecord/EventRecord로 정규화. 타임라인 위치는 보통 분 단위 스냅샷과 일부 이벤트 위치이며 초 단위 실측 위치로 간주하지 않는다. 보간은 estimated로 분리.
- game_time_ms와 video_time_ms 분리. 기준점 2개 이상, 별도 검증점으로 오차 평가. 영상 편집/재생 속도 변화는 구간별 동기화 또는 해당 영상 제외.
- 결합 분석의 초기 동기화 허용 오차 1초(기존 작업순서 기준). 실패 시 API-only 또는 판단 보류.
- 사망/교전/오브젝트 사건의 사건 시각과 실제 decision_ms를 구분. 초기에 판단 전 15초, 이후 5초를 기본 검토 구간으로 삼되 개선 대상 결정이 언제였는지 확인.
- 결과 구간은 결과 설명 및 학습 라벨에만 사용. 모델 입력은 decision_ms 이전 정보만 제공. 같은 경기의 결과나 향후 이벤트가 입력에 섞이지 않도록 한다.
- 기존 ID/snake_case/null/누락 사유/schema_version 규칙 유지. 기존 결정론적 ID에 UUID v5를 사용하는 경우 동일 규칙 재사용, 피드백/실행 기록은 UUID v4 원칙 제안(공동 합의).

## 5. 멀티모달 분석 및 에이전트

### 5.1 모듈별 기술

| 기술 | 역할 | 담당/단계 |
|---|---|---|
| OpenCV | 영상/미니맵 ROI, 프레임 추출, 좌표 변환 | A, P2 |
| YOLO | 챔피언 아이콘, UI 정보 등 검출 | A, P2 이후 |
| ByteTrack | 검출 결과의 시간적 연결; 겹침/가려짐으로 인한 ID 변경 평가 | A, 후속 |
| Qwen3-VL 계열 | 선택된 프레임에서 상황 설명 및 구조화 관측값 추출 | A/B, P3 |
| Rule baseline | 확인 가능한 규칙·수치에 기반한 후보 행동 | A/B, P0 유지 |
| LightGBM/XGBoost | 충분한 라벨 확보 시 관측된 교전 결과/위험 분류 | A, P4 이후 |
| Ollama LLM | 도구 호출, 근거 종합 및 한국어 리포트 | B, P3 |
| RAG | 허가된 게임 지식/검수된 과거 사례 조회 | B, P3 |
| SFT/LoRA/QLoRA | 검증된 정답 출력 패턴 학습 | B, P4 |
| DPO | 동일 입력에 대한 비교 가능한 좋은/나쁜 답변 학습 | B, P5 |

기술은 문제를 해결할 경우만 채택. Qwen3-VL은 영상/이미지도 이해할 수 있는 모델 후보이나, 작은 미니맵/스킬 상태를 자동으로 정확히 읽는다는 보장은 없다. 16GB VRAM에서는 소형 양자화 모델, ROI 및 소수의 샘플 프레임으로 먼저 검증하고 학습 필요 시 별도 환경을 검토한다. Ollama는 기존 추론 환경으로 유지하며 모델 학습은 별도 PyTorch/Transformers/PEFT 등의 호환 환경에서 실시한다.

### 5.2 Agent Tool Calling (B)

기존 agents/pipeline 인터페이스를 우선 적용한다. 도구는 읽기 전용, scene_id와 cutoff를 서버에서 강제.
- get_scene(scene_id): 시간/대상/사건/사용 가능한 데이터.
- get_timeline_before(scene_id): 당시 이용 가능했던 시계열만.
- get_vision_features(scene_id): 검증된 비전 특징/누락 상태.
- get_game_knowledge(champion_id, patch): 해당 패치의 허가된 지식.
- retrieve_similar_scenes(scene_id): 훈련용 허가 사례 검색, 현재 경기와 평가 경기 제외.
- get_evidence(evidence_ids): 존재 여부/시간/가시성 검증.
- predict_context(scene_id): 실제로 검증된 모델이 있을 때만 사용.

Planner → 도구 조회 → 관측 사실 정리 → 대안 후보 → Report Generator → Verifier. 최대 tool 호출 수, timeout 및 1회 재생성 후 기존 fallback. 프롬프트에 직접 모든 게임 데이터를 넣지 않는다. Tool Calling 지원 여부는 실제 모델/adapter에서 테스트하고 미지원 시 고정 워크플로 사용.

### 5.3 리포트 출력 규칙

기존 SceneReport/MatchReport를 유지하고 필요한 최소 확장만 한다. 기존 필드명과 다르면 아래를 매핑한다.
- 상황: 대상, 판단 시각과 사건 시각, 위치, 관측 사실, 실제 행동(확인 가능 시), 이후 결과(분리).
- 판단: 문제/강점, 판단 근거 ID, 조건, confidence(기존 정성 신뢰도), missing_data.
- 대안: 충분한 근거가 있을 경우 2~3개. 행동·위치·조건·장점·단점·실행 난이도·출처·근거를 표시.
- 판단 보류: no_video, sync_failed, visibility_unknown, insufficient_evidence, model_unavailable, validation_failed 등을 구분. 부족한 항목과 추가 데이터 요청을 명확히 표현.
- 관찰된 위치/체력/레벨과 모델 추정값을 분리. 실제 관측되지 않은 수치 생성 금지.
- observer_only/unknown 또는 미래 정보는 행동 판단 근거에서 제외. 결과 설명 전용 영역과 구분.
- 기존의 같은 장면 근거 원칙을 유지. RAG의 다른 경기 사례는 일반 지식/유사 사례 출처로 별도 표시하며 현재 장면의 관측 근거로 사용하지 않는다.
- 모델 버전, prompt 버전, pipeline 버전, 입력 해시, tool trace, output_source(model/rule/fallback), fallback_reason 기록.

## 6. HITL 피드백 기능 — 지금 우선 구현할 핵심 (B)

기존 리포트 상세 화면에 검수 패널을 추가한다. 원본 출력과 수정안을 나란히 비교 가능하게 한다.

### 화면 동작

1. 경기/장면 선택 → 영상 해당 시점 이동 → AI 리포트/근거 조회.
2. 승인, 수정, 거절, 근거 부족(보류) 중 선택.
3. 수정 시 판단 설명/대안/근거 ID/누락 목록 편집. 수정 이유 입력.
4. 저장 시 검증 API 실행. 실패는 구체적인 사유를 표시하고 수정 초안 보존.
5. 원본 모델 결과와 모든 검수 버전은 변경 불가 이력으로 유지.
6. 검토 목록에서 상태/장면 유형/패치/오류 유형/모델 버전/검수자 필터.
7. 검증된 검수만 학습 후보 표시. 학습 포함 여부는 별도 선택 및 승인.
8. 보류도 좋은 정답이 될 수 있다. 근거 부족이 정당한 사례를 포함하되 일괄 승인 금지.

검수 상태: pending → approved / corrected / rejected / deferred.
수정이 완료되면 새로운 revision 생성. 이전 revision은 superseded 표시 또는 최신 포인터로 구분. 승인된 상태라도 권한·근거 검사를 통과하지 못하면 학습 부적격. 학습용 최종 승인자는 공동 합의; 팀원 교차 검수 및 의견 불일치 기록 권장.

오류 태그: factual_error, missing_evidence, wrong_timestamp, hidden_information, future_leakage, impossible_action, generic_advice, overconfidence, incomplete_alternative, correct_abstention, other.

### 데이터 계약 예시 (신규, 합성 fixture)

아래 JSON은 구현 목표 예시이며 현재 존재하는 실제 스키마는 아니다.
```json
{
  "schema_version": "1.0",
  "feedback_id": "11111111-1111-4111-8111-111111111111",
  "revision": 1,
  "report_id": "fixture_report_001",
  "scene_id": "fixture_scene_001",
  "match_id": "fixture_001",
  "decision_ms": 339000,
  "reviewer_id": "reviewer_b",
  "status": "corrected",
  "error_tags": ["generic_advice"],
  "reason": "당시 확인된 정보와 대안의 조건을 명시하도록 수정",
  "original_report_hash": "fixture_hash",
  "corrected_report": {
    "summary": "시야 정보가 부족하여 교전 우열은 확정할 수 없음",
    "evidence_ids": ["fixture_evidence_001"],
    "alternatives": [],
    "missing_data": ["enemy_visibility"],
    "confidence": "low"
  },
  "validation_status": "passed",
  "training_opt_in": true,
  "training_eligible": false,
  "eligibility_reasons": ["fixture_only"],
  "created_at": "2026-12-29T00:00:00Z"
}
```

corrected_report는 실제 구현에서는 기존 SceneReport 계약 전체로 검증한다. 위의 간략 객체를 기존 계약에 강제로 대입하지 않는다. approved는 원본의 검증된 복사본을 학습 목표로, corrected는 수정본을 목표로 사용한다. rejected는 사유만으로 SFT 정답을 만들지 않는다. deferred는 근거가 부족한 적절한 보류라면 별도 승인 후 학습 가능. eligibility는 서버가 계산하며 클라이언트가 true로 강제할 수 없다.

## 7. DB와 API 확장 (B, 공동 계약 검토)

기존 SQLite 테이블은 유지. 신규 테이블/마이그레이션은 실제 repository 관례에 맞게 작성.

| 테이블 | 필수 정보 |
|---|---|
| source_permissions | source_id, source_url, permission flags, status, reference, checked_at |
| feedback_revisions | feedback_id, revision, report_id, scene_id, reviewer_id, status, reason, error_tags_json, corrected_report_json, original_report_hash, validation_status, created_at |
| feedback_selection | report_id, scene_id, active_feedback_id, active_revision, concurrency_version, training_opt_in |
| dataset_versions | dataset_id, version, manifest_path, dataset_hash, split_policy, created_at, status |
| training_runs | run_id, dataset_id, base_model, adapter_ref, config_path, metrics_json, status |
| model_registry | model_id, base_model, adapter_path, dataset_version, metrics_ref, active_status |

- feedback_revisions: PK(feedback_id, revision). 기존 reports/scenes에 FK. append-only.
- 피드백 저장과 active revision 갱신은 한 트랜잭션, expected_revision으로 충돌 방지. 동시 수정 409.
- 학습 원본은 report_id/scene_id/input snapshot/hash를 연결. 원본 수정 금지.
- 권한 철회나 삭제 시 학습 후보 및 검색 인덱스에서 제외하고 영향받은 기존 dataset/model 버전 기록 및 사용 중지 검토. 이미 학습된 모델 가중치에서 데이터가 저절로 제거되는 것은 아님.

신규 API 제안(기존 prefix /api/v1 또는 실제 프로젝트 prefix 유지):

| Method | 경로 | 목적 |
|---|---|---|
| POST | /reports/{report_id}/scenes/{scene_id}/feedback | 피드백 초안/확정 저장, 수정 이력 추가 |
| GET | /reports/{report_id}/scenes/{scene_id}/feedback | 현재 검수와 전체 이력 |
| GET | /feedback | 상태/태그/기간 필터 및 페이지네이션 |
| POST | /datasets/build | 권한/검증/분할 검사를 수행하고 고정 데이터셋 생성 |
| GET | /datasets/{dataset_id} | 버전, 건수, 분할 및 제외 사유 |
| GET | /training-runs/{run_id} | 학습 상태와 로그/메트릭(MVP 이후) |

P1에서는 첫 3개와 저장소/테스트만 구현. P2 이후 데이터셋 API 또는 로컬 CLI. 학습 시작은 별도 로컬 명령과 명시적 승인으로 시작하며 공개 API에서 임의 쉘/모델 경로를 지정하지 않는다. 현재 로컬 단일 사용자 MVP를 유지하고 추후 팀 공유 시 인증/권한/검수자 식별 추가.

## 8. 학습 데이터셋 관리 (B, A 공동 검증)

### 8.1 네 가지 데이터 종류 구분

1. 비전 학습: 영상 ROI, 검수한 객체 bbox/클래스/가시성, 추적 ID. API 좌표는 일부 기준점·약한 라벨이며 사람 검수 없이 모든 프레임 GT로 사용할 수 없음.
2. VLM 학습: 판단 시점 이전 영상 프레임 + 질문 + 검수한 관측 설명. 이미지에서 알 수 없는 정보를 정답으로 강제하지 않음.
3. Agent SFT: 정형 상태/허용 evidence/RAG 문맥 + 검수된 최종 분석 JSON. 영상 원본이 없어도 정형 입력으로 학습 가능.
4. DPO: 동일 prompt/동일 입력에 대한 chosen(검수된 선호 답변)과 rejected(열등한 답변). 불확실한 선호나 다른 문맥을 비교하지 않음.

### 8.2 데이터셋 빌드 규칙

- 권한 approved + allow_training + 최종 승인 + 근거/시야/시간 검증 통과 + 비식별화 + 학습 포함 동의/선택 충족 시에만 실제 학습 후보.
- 원본 장면/영상 해시, 입력 스냅샷, 라벨 버전, 권한 기록, 검수 revision, patch, source_group, split을 manifest에 기록.
- 같은 경기(match_id)의 모든 장면, 프레임, 다른 시야 영상은 하나의 split에만 배치. 같은 영상 또는 동일 경기의 재업로드도 그룹화. 임의 프레임 단위 분할 금지.
- 기본 제안: train 70%, validation 15%, test 15%, 경기 그룹 기준. 데이터가 적으면 분할 가능성을 검토하고 고정 test 경기 목록을 먼저 정한다.
- 동일/유사 사례 중복 제거. 패치 변화 및 티어/챔피언/장면 유형 분포 기록.
- validation/test 사례는 학습뿐 아니라 RAG 인덱스, 프롬프트 예시, 튜닝용 피드백 수집에서도 제외. test는 최종 비교용으로 잠근다.
- 대안 실행의 실제 반사실 결과는 알 수 없으므로 결과 예측 모델을 학습하더라도 대안의 인과적 성공률로 표시하지 않는다.
- 합성 fixture와 실제 데이터셋은 분리. 데이터셋/모델 버전은 증분 번호와 해시로 고정; 이전 버전 보존.

### 8.3 저장 포맷

`manifest.json`: 권한 검사 결과, 데이터 출처, split별 경기/장면 수, 해시, 스키마/추출기 버전, 제외 사유 및 재현 설정.
`train.jsonl` / `validation.jsonl` / `test.jsonl`: 레코드 단위로 저장.
SFT export는 모델별 chat template에 맞춰 system/user/assistant messages로 변환한다. 학습 대상은 assistant의 검수된 structured output. DPO는 prompt/chosen/rejected 구조. VLM은 별도의 이미지 경로 및 허용 프레임 참조와 모델 processor 사용.
훈련용 데이터에는 원본 계정 식별자와 모델 생성 이후의 정보가 입력으로 들어가지 않도록 검사한다.

## 9. RAG 및 실제 학습 전략

### P3: RAG 우선

- 초기에 권한 내 게임 지식 및 검수된 train 사례만 검색.
- SQLite FTS 또는 단순 검색 baseline부터 구현. 필요하면 embedding/vector 검색 추가.
- patch, role, scene_type, visibility 필터. retrieval_top_k 기본 제안 3(검증 후 조정).
- 과거 사례와 현재 관측 사실을 구분하여 citation/출처 표시.
- 인덱스 버전, 검색된 사례 ID, 검색 결과 기록. 피드백 반영은 명시적 인덱스 갱신 후.

### P4: SFT/QLoRA

- 로컬 에이전트가 사용할 수 있는 소형 instruct 모델(우선 3B~4B급)부터 실험. 실제 호환성과 라이선스 확인.
- 초기 실험은 텍스트 Agent 출력 SFT 우선. VLM 전체 파인튜닝은 16GB VRAM에서 메모리/속도 측정 후 선택.
- 별도 training Conda 환경, 고정 seed, 버전/학습 설정 기록, GPU 메모리 피크 및 시간 기록. 기존 chronos312 추론 환경의 의존성 충돌 방지.
- 학습 시작값 후보: LoRA rank 8 또는 16, 4-bit 양자화 가능한 경우 QLoRA, batch 1 + gradient accumulation, context 2048부터, 1~3 epoch, validation 및 early stopping 검토. 값은 성능 보장이 아닌 실험 설정이며 환경/모델별 검증 필요.
- PEFT adapter 또는 호환 포맷을 저장. Ollama 연동은 대상 모델의 adapter/변환 호환성 확인 후 실시; 미지원 시 별도의 로컬 추론 adapter로 A/B 평가.
- 기존 모델(rollback)을 보존. 모델 교체는 평가 결과를 보고 사람이 승인할 때만.

### P5: 선호 학습 및 Active Learning

- DPO는 동일 입력의 chosen/rejected 선호쌍이 충분하고 품질 검증된 경우만 실험.
- RLHF/강화학습은 별도 보상 모델/환경이 필요한 장기 연구로 MVP에서 제외.
- 검수 우선순위: 검증 실패, 영상/로그 불일치, 드문 상황, 낮은 신뢰도, 오류가 집중된 유형. 일정 비율 무작위 표본도 함께 리뷰하여 편향 방지.
- 신규 모델이 잘못된 출력을 생성해도 미검수 상태로 자동 학습시키지 않는다.

## 10. 폴더 구성 제안

기존 구조가 다르면 실제 모듈을 확장한다. 새 전용 프로젝트를 생성하지 않는다.

```text
chronos-coach/
  docs/CHRONOS_COACH_HITL_DESIGN.md
  configs/
    hitl.yaml
    training.yaml
  src/chronos/
    collectors/       # 권한 확인, 로컬 영상 등록; 기존 수집기 유지
    preprocessing/    # 매칭, 동기화, 장면 추출
    vision/           # A 담당: 비전/VLM 관측
    features/
    agents/           # B 담당: 도구, 프롬프트, 출력 검증
    rag/
    feedback/         # 신규: service, repository adapter, validation
    datasets/         # 신규: eligibility, split, export, manifest
    training/         # 후속: 독립 학습 실행, 평가, registry
    schemas/          # 공동 계약
    storage/          # 기존 DB + migrations
    api/
  frontend/           # 기존 리포트 페이지에 검수 기능 추가
  data/               # 실제 데이터 Git 제외
    raw/videos/
    processed/scenes/
    datasets/
  artifacts/models/   # 실제 모델 Git 제외
  tests/
    fixtures/
    unit/
    integration/
```

기존 run.py가 있는 경우 feedback-list/dataset-build/evaluate 등을 후속 명령으로 연결할 수 있다. 이 명칭은 제안이며 구현 전 사용자에게 실행 가능한 명령으로 안내하지 않는다.

## 11. 일정 및 단계별 완료 기준

| 단계 | 예상 작업 | 완료 조건 |
|---|---|---|
| P0 (1~2일) | 기존 분석/fallback 진단, 테스트 baseline | 원인과 재현법 문서화; 모델/템플릿 출처 구분 |
| P1 (3~5일) | 검수 UI + API + DB + 수정 이력 | fixture 리포트에서 수정 저장/재조회/이력/검증 오류 처리 |
| P2 (약 1주) | 허가된 영상 등록/매칭, 동기화, 입력 스냅샷, 데이터셋 빌드 | 적절한 권한·매칭·시야 검사와 경기 단위 분할 검증 |
| P3 (약 1주) | Tool Calling/RAG, A의 영상 결과 연동 | 근거 있는 분석과 정당한 보류, 검색 on/off 비교 |
| P4 (MVP 이후) | 검수 데이터 확보 및 텍스트 SFT/QLoRA | 동일 평가셋에서 학습 전후 비교 및 rollback |
| P5 (장기) | DPO, Active Learning, VLM 추가 학습, 위험 모델 | 별도 평가 통과 및 문서화 |

기존 4주 MVP 진행 상황을 우선하며 일정은 제안이다. P0~P3를 한 달 내 기본 목표로 설정하되 영상 허가, 검수 비용, 비전 모델 개발 상황에 따라 조절한다. 실제 파인튜닝이나 모델 성능 개선을 한 달 내 보장하지 않는다.

초기 권한 확보/영상 목표: 30~50경기(실행 가능한 경우). 30분 경기 30개는 약 15시간이므로 영상 전체 수동 라벨링 대신 중요한 장면을 선정한다. 검수 목표: 100개(피드백 검증) → 500개(초기 실험) → 1,000개(비교) → 3,000개 이상(확장). 연속 프레임/동일 경기 장면은 독립 표본이 아니며 품질 및 경기 다양성이 수량보다 우선이다.

## 12. 테스트와 포트폴리오 평가

### 필수 테스트 (P0~P2)

- 기존 테스트 회귀 없이 통과; 최신 코드에서 baseline을 실제 측정.
- 영상 없는 장면 → 명확한 보류 및 누락 정보 표시.
- 허가 미확인/철회 자료 → 해당 동작 차단, 학습 export 제외.
- 동일 영상 등록 재시도 → 중복 방지, 모호한 경기 매칭 → 결합 제외.
- feedback 수정 → 원본 hash 동일, revision 증가, 재조회 일치.
- 동일 수정 충돌 → 409, 트랜잭션 실패 → 롤백.
- 존재하지 않는 evidence ID, 타 장면 근거, 미래 정보, 관전자 전용 정보 → 판단용 출력 및 학습 후보 거부.
- 승인/수정/거절/보류 상태 및 오류 태그/권한 규칙 검사.
- 동일 경기 다른 프레임/영상/장면이 train/test에 섞이지 않음. test 사례 RAG 검색 제외.
- 데이터셋을 같은 입력/설정으로 재생성했을 때 동일 manifest 내용 및 레코드 해시(생성 시간 등 변동 필드 제외).
- fixture-only 환경에서 네트워크/GPU/API 키 없이 CI 실행.

### 비교 실험

고정된 평가 경기와 동일한 정보 컷오프 사용. 모델별 입력/출력 예산과 평가 범위를 기록.
1. 기존 template/rule baseline
2. LLM only
3. LLM + Tool Calling
4. LLM + Tool Calling + RAG
5. 4번 + SFT/QLoRA
6. 선택: 5번 + DPO

| 지표 | 측정 방법 |
|---|---|
| 근거 일치율 | 검수자가 실제 근거와 주장 일치 여부 평가 |
| 사실 오류율 | 평가된 관측 주장 중 틀린 비율 |
| 근거 없는 주장율 | 근거 요구 주장 중 지원되지 않는 비율 |
| 미래/관전자 정보 누출률 | 평가 장면 중 누출 포함 비율; 목표 0% |
| 적절한 보류율 | 근거 부족 장면 중 올바르게 보류한 비율 |
| 과잉 보류율 | 충분한 근거 장면 중 불필요하게 보류한 비율 |
| 대안 적합성 | 두 검수자의 현실성/조건/장단점 평가 rubric |
| 일치도 | 검수자 간 raw agreement 또는 Cohen's kappa 등 |
| 비전 성능 | precision/recall/mAP 및 추적 ID 변경/누락; 별도 평가 |
| 처리 성능 | 장면당 latency, 전체 시간, GPU VRAM, 실패율 |

초기 목표: 구조화 리포트 생성 성공률 95% 이상, 사람 판단 일치율 80% 이상은 기존 작업순서의 목표값이며 실측이 아니다. 학습 모델 승격은 누출 방지 테스트 전부 통과, 근거 일치/대안 적합성 개선 여부와 보류 성능 저하 여부를 검토한 뒤 공동 승인한다. 승률이나 대안 인과효과 개선을 증명했다고 주장하지 않는다.

## 13. 팀 역할과 첫 번째 구현 이슈

| 작업 | A 오동경 | B 이종수 |
|---|---|---|
| 권한/영상 등록/API 매칭/시간 동기화 | 검토 | 주도 |
| 미니맵 검출/추적/멀티모달 관측 | 주도 | 계약/통합 |
| 근거 구조/라벨 규칙 | 공동 | 공동 |
| Tool Calling/RAG/리포트 검증 | 비전 결과 제공 | 주도 |
| HITL UI/DB/API/데이터셋 export | 검수 | 주도 |
| 비전 모델 학습/평가 | 주도 | 지원 |
| 에이전트 SFT/평가 | 공동 검수 | 주도 |
| 최종 검수/모델 승격 결정 | 공동 | 공동 |

### Issue: P0~P1 — HITL feedback MVP

- [ ] 현재 분석 카드가 같은 템플릿을 출력하는 원인, output_source 및 fallback_reason 확인.
- [ ] 분석 실패/보류 원인 UI 표시.
- [ ] 기존 SceneReport와 호환하는 Feedback 모델 및 migration 작성.
- [ ] 원본 비교 및 승인/수정/거절/보류 UI 연결.
- [ ] 서버에서 검수 입력과 근거 ID 검증, 수정 이력 저장.
- [ ] 영상이 없어도 올바른 보류에 대한 피드백 저장 가능.
- [ ] 기존 fixture와 신규 테스트 통과.
- [ ] README/CHANGELOG에 사용 방법 및 남은 P2~P5 과제 기록.

이 이슈를 끝내기 전 외부 영상 일괄 수집, 대형 모델 설치, 장시간 파인튜닝부터 시작하지 않는다.
