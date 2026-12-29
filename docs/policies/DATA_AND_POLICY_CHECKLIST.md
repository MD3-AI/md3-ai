# 데이터 사용 권한 및 정책 확인 기록 (초안)

- **작성일**: 2026-12-18
- **작성자**: 오동경(A) — 이종수(B) 검토 필요
- **목적**: [CHRONOS_COACH_DESIGN.md](../CHRONOS_COACH_DESIGN.md) 2장 및 [MVP_PLAN.md](../MVP_PLAN.md) 첫날 체크리스트 5번에 따라 자료 출처별 사용·학습·공유 허용 범위를 구분하고, 미확인 자산의 무단 사용을 차단한다.

## 1. 자료원별 현재 상태 (2026-12-18 기준)

| 자료원 | 출처 유형 | 수집/확인 상태 | 분석(오프라인/로컬) | 모델 학습 | 공개 저장소/재배포 | 비고 |
| --- | --- | --- | --- | --- | --- | --- |
| 직접 제작 합성 JSON fixture | 자체 제작 (`tests/fixtures/`) | **확보 완료** | 허용 | 계약 검증용만(성능 주장 금지) | 허용 | 실제 LoL/Riot 자산 미포함 |
| 직접 제작 추상 미니맵 이미지 | 자체 코드 생성(기하 도형) | **확보 완료** | 허용 | 인터페이스/ROI 검증용 | 허용 | Riot 아트·아이콘·맵 이미지 미포함 |
| Riot Match-V5 / Timeline API | 공식 Riot Developer API | **미확인 (키 미발급)** | 발급·승인 후 검토 | 정책 확인 전 금지 | 원문 커밋 금지 | B(이종수) 확인 예정 |
| 본인 직접 녹화 경기 영상(POV) | 본인 플레이 로컬 녹화 | **미확보 / 권한 확인 필요** | 확인 후 로컬 전용 | 정책 확인 전 금지 | 금지 | `data/` (.gitignore)에만 보관 |
| 리플레이 / LCU 자동 수집 | 클라이언트 기능 | **기술 확인 완료** (본인 경기 12-24, 다른 사람 경기 1건 12-29) | 로컬 전용 | 한 팀 시야 녹화만, 배포 없는 로컬 실험 (A 결정 12-29, `합의 필요` B) | 금지 | 경기 수 제한 없음, Riot 다운로드 제한은 준수. 공개 전 Riot 문의 |
| Data Dragon 챔피언 아이콘/맵 | Riot 정적 자산 | **미확인** | 확인 전 미사용 | **확인 전 금지** | **확인 전 금지** | 상업화·모델 가중치 재배포 조건 별도 확인 |
| 타인/프로 경기 영상(VOD) | 제3자 콘텐츠 | **미허가** | **금지** | **금지** | **금지** | 저작권·초상권·이용약관 이슈 |

## 2. 절대 준수 범위 (비범위 확인)

1. 종료된 경기의 사후 분석만 수행한다. 실시간 오버레이, 적 위치 알림, 자동 입력, 자체 MMR/ELO 기능은 구현하지 않는다.
2. API 키, LLM 키, 실제 사용자 원본 영상/경기 DB는 Git에 커밋하지 않는다.
3. 실제 데이터 권한이 확보되기 전까지 본 저장소의 모든 비전/규칙/리포트 결과는 **합성 기술 검증판**으로만 표기한다.
4. 시야 검증이 불가능한 관전자 전체 화면(`observer_replay`)에서 탐지된 적 위치는 대안 행동 판단 근거로 사용하지 않는다(`observer_only`로 분리).

## 3. `data_manifest` 기록 템플릿 (실데이터 확보 시 필수 작성)

향후 허용된 실데이터를 `data/`에 적재할 때 아래 JSON 형식으로 `data/manifests/<dataset_id>.json`을 기록한다(원본 데이터는 Git 제외, 메타데이터 요약만 검토 후 기록).

```json
{
  "manifest_version": "1.0",
  "dataset_id": "example_dataset_001",
  "source_type": "synthetic_abstract | riot_api | self_recorded_pov",
  "collected_at": "2026-12-18",
  "owner": "A | B",
  "patch_version": "unknown",
  "capture_mode": "synthetic | pov_recording | team_fog_replay | observer_replay",
  "allowed_uses": ["local_dev_test"],
  "training_allowed": false,
  "redistribution_allowed": false,
  "anonymized": true,
  "policy_reference": "https://developer.riotgames.com/policies/general",
  "notes": "미확인 사항과 제한 조건 기재"
}
```
