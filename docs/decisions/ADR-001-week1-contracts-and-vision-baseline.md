# ADR-001: 1주차 공통 계약 초안, 환경 기준 및 비전 좌표/시야 규칙

- **날짜**: 2026-12-18
- **작성자**: 오동경(A)
- **상태**: Proposed (이종수(B) 검토 및 합의 대기)
- **관련 문서**: [CHRONOS_COACH_DESIGN.md](../CHRONOS_COACH_DESIGN.md), [MVP_PLAN.md](../MVP_PLAN.md)

## 1. 로컬 환경 점검 결과 (2026-12-18, Role A 작업 환경)

실제 명령으로 확인한 현재 머신 구성:

| 항목 | 확인된 상태 | 비고 |
| --- | --- | --- |
| Python | `3.12.3` (`/usr/bin/python3`) | `requires-python >= 3.11` 충족 (`chronos311` 공통 환경과 패치 버전 비교 필요) |
| 패키지 관리자 | `pip` 미설치 (`venv` 모듈 존재) | 외부 패키지 설치 전 환경 세팅 확인 필요 |
| 테스트 도구 | `pytest 7.4.4` (`/usr/bin/pytest`) | `pyproject.toml` 하한(`pytest>=8`)과 차이 있음 — 두 PC 공통 버전 합의 필요 |
| 영상/비전 | `ffmpeg 6.1.1`, `opencv-python 4.6.0`, `numpy 1.26.4`, `Pillow 10.2.0`, `PyYAML 6.0.1` | 오프라인 합성 이미지 생성·ROI 크롭·OpenCV 실험 즉시 가능 |
| 스키마/딥러닝 | `pydantic` 미설치, `torch` 미설치, `nvidia-smi` 미확인 | GPU/CUDA 환경은 별도 확인 필요 |

## 2. 결정 사항

### 결정 A: 1주차 스키마 초안의 Zero-Dependency 우선 구현 + Pydantic v2 전환 경로 확보
- **해결할 문제**: 현재 환경에 `pip` 및 `pydantic`이 설치되어 있지 않아, 즉시 `pydantic.BaseModel`에 의존하면 오프라인 단위 테스트를 실행할 수 없다.
- **대안 비교**:
  1. `pydantic` 설치 전까지 스키마/경계 테스트 작성을 보류 → 1주차 일정 지연.
  2. Python 표준 라이브러리(`dataclasses`, `enum`) + 엄격한 런타임 검증(`from_dict`/`to_dict`)으로 공통 계약 초안을 먼저 구현하고, `chronos311` 환경에 `pydantic>=2`가 설치되면 동일 필드·검증 규칙으로 교체 → **채택**.
- **평가 및 재검토 조건**: 두 팀원 PC에 `pydantic>=2`가 설치되고 FastAPI 연동(1~2주차 B 담당)을 시작하는 시점에 `src/chronos/schemas/contracts.py`를 Pydantic v2 `BaseModel`로 전환한다. 이때 `tests/unit/test_schemas_and_boundaries.py`가 수정 없이 통과해야 한다.

### 결정 B: 시야(Fog of War) 검증을 위한 `capture_mode` 필드 추가 제안 *(공동 계약 변경안)*
- **해결할 문제**: 설계서 5.1절은 `player_visible` / `team_visible` / `observer_only` / `unknown`을 구분하도록 요구하지만, 입력 영상 자체가 1인칭 녹화(POV)인지 전체 관전 리플레이인지 나타내는 필드가 `VideoArtifact`/`VisionResult`에 없으면 비전 모듈이 관측 가시성을 일관되게 판정할 수 없다.
- **제안 내용**: `CaptureMode` enum (`synthetic`, `pov_recording`, `team_fog_replay`, `observer_replay`, `unknown`)을 `VideoArtifact`와 `VisionResult`에 추가한다.
  - `observer_replay`에서 추출된 적 위치는 기본적으로 `Visibility.OBSERVER_ONLY`로 표기해 대안 판단 근거에서 자동 배제되도록 강제한다.
  - `unknown` 모드에서는 가시성을 `Visibility.UNKNOWN`으로 표기하고 판단 보류를 유도한다.
  - 탐지 박스뿐 아니라 영상에서 나온 `Evidence`(`vision_observation`)에도 같은 상한을 적용한다(`cap_vision_evidence_visibility`). Evidence는 아군·적 인원을 한 레코드에 묶으므로 `observer_replay`에서는 레코드 전체를 `observer_only`로 내린다. 아군만 담긴 근거도 함께 제외되는 보수적 규칙이며, 필요하면 근거를 아군/적 단위로 쪼개는 방식으로 완화한다.
  - 파생 근거(`parent_evidence_ids`가 있는 근거)는 부모 근거가 모두 판단 근거로 허용될 때만 허용한다. 부모를 조회할 수 없으면(조회 테이블 없음, 없는 ID, 순환) 거부한다.
  - 리포트 검증기는 다른 경기/장면 근거 인용, 대안의 `probability` 값(미검증 확률), 판단 보류가 아닌데 대안이 2개 미만인 경우를 위반으로 기록한다.
- **협업 절차**: 공통 계약(`src/chronos/schemas/`) 변경이므로 B(이종수) 검토 후 `main` 병합 여부를 확정한다.

### 결정 C: 미니맵 좌표계 및 캘리브레이션 불일치 시 보류 정책
- **좌표 규칙**:
  - `screen_px`: 원점 `top_left (0, 0)`, `+x` 오른쪽, `+y` 아래쪽, 단위 `px`.
  - `minimap_normalized`: 원점 `top_left (0.0, 0.0)`, `+x` 오른쪽(`[0.0, 1.0]`), `+y` 아래쪽(`[0.0, 1.0]`), 미니맵 ROI 내부 상대 좌표.
  - `world`: 게임 월드 좌표(Riot Timeline 기준). 1주차에는 변환 행렬을 임의로 가정하지 않으며, 캘리브레이션 검증 전 `world <-> minimap_normalized` 자동 변환을 금지한다.
- **불일치 처리**: 입력 프레임의 해상도(`width`, `height`) 또는 `ui_scale`이 `configs/vision/*.yaml` 설정과 일치하지 않으면 좌표 변환을 수행하지 않고 `status="calibration_mismatch"`(좌표 `None`)를 반환해 거리 기반 판단을 보류한다.

### 결정 D: 추상 합성 미니맵 기반 1주차 비전 검증
- **해결할 문제**: Riot 자산·실제 경기 영상의 사용·학습 권한이 미확보된 상태에서 ROI 크롭, 좌표 변환, `VisionExtractor` 계약 및 누락 처리를 테스트해야 한다.
- **선택**: `numpy` + `cv2`로 순수 기하 도형(격자 배경 + 파란색/빨간색 원형 마커)의 추상 미니맵 프레임을 결정론적으로 생성하고, `FixtureVisionExtractor`(모의 JSON 계약)와 `SyntheticMinimapGenerator`를 분리한다.
- **주의**: 이 추상 테스트는 **인터페이스·ROI·좌표 오차 검증 전용**이며, 실제 LoL 미니맵 탐지 성능으로 해석하지 않는다.
