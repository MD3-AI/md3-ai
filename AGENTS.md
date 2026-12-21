# Chronos Coach — 코딩 에이전트 작업 지침

## 프로젝트 목적

종료된 LoL 경기의 로그 및 영상 데이터를 분석하여 WHO/WHEN/WHERE/WHAT/WHY, 가능한 복수의 대안 행동, 판단 근거, 불확실성을 제시하는 멀티모달 AI 의사결정 지원 시스템이다. 게임사는 취업 목표가 아니다. AI 엔지니어링 기술, 재현성, 성능 검증 및 모듈형 설계를 우선한다. 2인 개발, VS Code, 4주 MVP 이후 단계별 고도화.

**작업 전 `docs/CHRONOS_COACH_DESIGN.md`를 읽고 현재 구현 상태와 요청을 비교하라.** 이 파일은 구현 범위와 책임을 안내하고 상세 계약은 설계서를 기준으로 한다. 문서 간 불일치나 필요한 설계 변경이 있으면 먼저 보고하고 합의한다.

## 경로 이식성

- 개인 PC의 사용자명, 드라이브, 설치 경로를 코드·설정·공유 문서에 고정하지 않는다. 저장소 경로는 `chronos.paths`와 `pathlib`으로 구성한다. 실행 시 작업 디렉터리에 의존하지 않는다.
- 로컬 경로 재정의는 환경변수나 Git에서 제외한 `.env`로 받는다. 저장소를 다른 위치에서 실행하는 테스트를 유지한다.

## 절대 원칙

- 종료된 경기 사후 분석만 수행한다. 실시간 오버레이, 적 위치 알림, 게임 자동 조작, 비인가 데이터 수집, 자체 MMR/ELO 기능을 구현하지 않는다.
- Riot 정책 확인 및 자료 사용 권한 확보를 선행한다. 키/권한 없는 경우 직접 작성한 합성 fixture, mock, 추상 아이콘만 사용해 기술 흐름을 검증한다. 확인되지 않은 Riot 자산으로 학습하거나 모델을 배포하지 않는다. 상업화 승인으로 간주하지 않는다.
- 로그, 영상, 모델 출력, 추정, LLM 판단을 구분하고 처리를 추적할 수 있는 근거 ID를 유지한다. 당시 보이지 않았던 정보나 미래 사건을 대안 행동 판단 근거로 사용하지 않는다.
- 대안 결과를 사실/인과효과/승리 보장으로 단정하지 않는다. 상황별 근거와 제약/장단점/불확실성을 제공한다. 정보가 부족하면 `unknown` 혹은 판단 보류.
- API 키/LLM 키/실제 사용자 데이터는 커밋하지 않는다. 외부 전송 시 이용 권한·개인정보 여부 확인. 데이터 권한과 모델/데이터 버전 기록.
- 한 번에 전체 시스템을 생성하지 않는다. 요청받은 단계의 변경에 집중하고 실제 구현된 것과 mock/stub/미검증 기능을 명시한다.
- 새로운 도구/라이브러리 추가에는 해결할 문제, 대안, 평가 기준을 문서화한다. 미검증 성능을 사실처럼 작성하지 않는다.

## 팀 및 소유 영역

담당자는 A 오동경, B 이종수다. 공동 작업 순서와 주차별 완료 기준은 [4주 실행 계획](docs/MVP_PLAN.md)을 참고한다.

- A: Vision & ML Engineer — `vision/`, `features/`, `models/`, `analysis/` baseline. 데이터셋, 비전 모델, 추적, 모델 평가, 설명 및 추론 최적화.
- B: Agent & AI Engineer — `collectors/`, `storage/`, `preprocessing/`, `agents/`, `rag/`, `pipeline/`, `api/`, `frontend/`. Riot/fixture, DB, 동기화, LLM 검증, 서비스.
- 공동: `schemas/`, `configs/`, 인터페이스·장면 정의·평가 기준·통합 검증. 타 담당 코드/공통 계약에 영향 주는 수정은 먼저 알린다.

## 초기 구현 순서 (가장 중요한 선행 작업)

1. 저장소 및 Python 3.12.10 개발 환경 설정; 비밀값 없는 `.env.example`, `.gitignore`, `pyproject.toml`, `README.md` 및 테스트 구조.
2. 공통 Pydantic 계약(`MatchRecord`, `EventRecord`, `Scene`, `Evidence`, `FeatureSet`, `AnalysisEvidence`, `SceneReport`, `MatchReport`), fixture, ID/시각/좌표 및 가용성 규칙 확정.
3. SQLite repository + fixture collector + 정규화/scene selection + 규칙 baseline + deterministic report, 오프라인 통합 테스트.
4. 회사 정책/키/권한 확인 뒤 Riot adapter와 영상 입력·동기화·비전 feature extractor 연결. fixture 경로 유지.
5. LLM adapter와 구조화/결정론적 검증/fallback, FastAPI 분석 작업, React 최소 UI.
6. 평가, 실패 처리, UI 통합, MVP 데모. 후속 기능은 별도 승인된 이슈에서 확장.

## 구현 및 테스트 규칙

- `src/chronos` 패키지 구조와 typed interfaces. `game_time_ms`/`video_time_ms` 분리, 단위·좌표계 명시, 누락 값과 visibility 플래그 유지.
- 초기 모델/LLM/네트워크 없이 fixture 기반 테스트가 실행되어야 한다. 모델 학습/실데이터 확보는 별도 실험. 모든 모델 추론은 동일 계약의 adapter로 교체 가능.
- 구조화 리포트는 근거 ID 존재 여부, 실제 관측과 추정 구분, 미래 정보/관전자 전용 정보 사용 여부, 불확실성, JSON schema를 검증한다. 재생성 최대 1회 이후 템플릿 fallback.
- 테스트 범위: unit → integration → e2e. 네트워크/키/GPU 의존 없는 기본 CI. 실제 모델/외부 API 검증은 opt-in으로 분리한다.
- 테스트 실패를 숨기거나 삭제하지 않는다. 명령, 결과, 미검증 항목을 보고한다. 프로젝트에 아직 없는 명령을 실행 성공했다고 보고하지 않는다.
- Git 변경은 담당별 feature branch + 작은 PR, 변경 이유와 검증 결과를 기록. 기존 사용자 작업을 덮어쓰지 않는다.

## 작업 요청에 대한 응답 형식

작업할 때 ① 현재 단계/범위 ② 수정 파일 ③ 구현한 부분 ④ 실행한 테스트와 결과 ⑤ 미구현/리스크/다음 단계 순으로 짧게 보고한다. 실측하지 않은 성능 목표 수치는 별도로 표시한다. 기본 설계의 단계별 완료 조건을 충족하기 전 다음 대규모 기술 확장을 시작하지 않는다.
