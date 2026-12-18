"""장면 하나에서 판단에 쓸 특징(숫자)을 뽑는다. (A 담당, 1주차 최소 버전)

한 줄 요약:
  "판단 시점에 플레이어가 알 수 있었던 근거만 골라서, 근처 아군 수와 관측된 적 수를 꺼낸다."

지금 뽑는 특징 (1주차):
  - nearby_ally_count:           근처 아군 수
  - nearby_enemy_count_observed: 근처에서 "보인" 적 수 (실제 적 수가 아니라 관측된 수)

중요한 원칙:
  1. 근거 검사 규칙(schemas/validation.py)을 통과한 근거만 쓴다.
     → 미래 정보, 관전자만 본 정보, 늦게 도착한 정보는 자동으로 빠진다.
  2. 값을 못 구하면 0이 아니라 None으로 두고, 왜 못 구했는지 missing_reasons에 적는다.
     (0은 "0명 봤다"는 관측값이고, None은 "모른다"는 뜻이라 서로 다르다.)
  3. 너무 오래된 관측은 쓰지 않는다. (MAX_OBSERVATION_AGE_MS 참고)

아직 안 하는 것:
  - 체력, 골드 격차, 오브젝트 타이머 같은 타임라인 특징 (B의 정규화 코드가 나온 뒤 추가)
  - "근처" 거리 기준과 "아군 수에 본인 포함 여부" 정의는 아직 팀 합의 전이다.
    지금은 비전 근거(payload)에 적힌 값을 그대로 쓴다.
"""

from __future__ import annotations

from collections.abc import Iterable

from chronos.schemas import (
    Evidence,
    EvidenceType,
    FeatureSet,
    Scene,
    VisionResult,
    check_decision_evidence_eligibility,
)

# ──[합의 필요 #4] "근처 아군 수", "보인 적 수"의 정확한 뜻 정하기 ─────────────
# 무엇을 정하나:
#   1) "근처"란 어디까지인가?  예) 미니맵 좌표로 반지름 0.1 이내, 또는 같은 구역(zone)
#   2) 아군 수에 분석 대상 플레이어 "본인"이 포함되나?
#      예) 혼자 있으면 1인가 0인가 → "보인 적 2 > 아군 1"이 열세인지 판단이 달라진다
#   3) 분석 대상이 여러 명(교전)이면 누구를 기준으로 "근처"를 재나?
# 왜 같이 정하나: 종수님이 만드는 장면 선택·리포트 문장이 같은 뜻으로 써야 한다.
# 지금 상태:     정의 없음. fixture에 적힌 숫자를 그대로 쓴다.
# 정하면 바꿀 곳: 이 파일(비전 탐지 결과에서 직접 세도록), configs/에 거리 기준값
# ─────────────────────────────────────────────────────────────────────
# 1주차에 뽑는 특징 이름들. 비전 근거의 payload에 같은 이름의 키가 있으면 그 값을 쓴다.
VISION_COUNT_FEATURES: tuple[str, ...] = (
    "nearby_ally_count",
    "nearby_enemy_count_observed",
)

# 판단 시점보다 이만큼 이상 오래된 관측은 "지금 상황"으로 보지 않는다. (단위: ms)
# 5초는 임시 가정값이다. 실제 영상으로 검증한 수치가 아니며, 설정 파일로 옮기고 실험으로 정한다.
MAX_OBSERVATION_AGE_MS = 5_000


def build_scene_features(
    scene: Scene,
    vision: VisionResult | None,
    extra_evidence: Iterable[Evidence] = (),
) -> FeatureSet:
    """장면(scene)과 비전 결과(vision)로 FeatureSet을 만든다.

    scene:          분석할 장면. scene.decision_ms(판단 시점)가 기준 시각이 된다.
    vision:         비전 추출 결과. 영상이 없으면 None.
    extra_evidence: 비전 말고 다른 곳(예: API 이벤트)에서 온 근거. 원재료 검사용 표에 같이 넣는다.

    돌려주는 FeatureSet:
      features:        특징 값. 못 구하면 None.
      missing_reasons: None인 특징마다 이유.
      evidence_ids:    값을 꺼낼 때 실제로 쓴 근거 ID (리포트에서 인용할 근거).
      availability:    어떤 자료가 있었는지 표시.
    """
    decision_ms = scene.decision_ms
    vision_evidence = list(vision.evidence) if vision is not None else []

    # 원재료 근거를 ID로 찾을 수 있게 표를 만든다. (계산된 근거의 원재료 검사에 필요)
    lookup: dict[str, Evidence] = {ev.evidence_id: ev for ev in extra_evidence}
    lookup.update({ev.evidence_id: ev for ev in vision_evidence})

    # 비전이 아예 없는 경우: 영상이 없거나, 설정이 안 맞아 비전을 건너뛴 경우.
    vision_available = vision is not None and vision.frame_count > 0
    vision_missing_reason = _vision_missing_reason(vision)

    features: dict[str, int | float | bool | str | None] = {}
    missing_reasons: dict[str, str] = {}
    used_evidence_ids: list[str] = []

    for feature_name in VISION_COUNT_FEATURES:
        if not vision_available:
            features[feature_name] = None
            missing_reasons[feature_name] = vision_missing_reason
            continue

        value, used_id, reason = _pick_latest_eligible_value(
            feature_name, vision_evidence, decision_ms, lookup
        )
        features[feature_name] = value
        if used_id is not None:
            if used_id not in used_evidence_ids:
                used_evidence_ids.append(used_id)
        else:
            missing_reasons[feature_name] = reason or "not_observed"

    return FeatureSet(
        scene_id=scene.scene_id,
        cutoff_ms=decision_ms,
        features=features,
        availability={
            "vision": vision_available,
            # 타임라인 특징(골드, 오브젝트 등)은 아직 구현하지 않았다.
            "timeline": False,
            # 체력바 인식도 아직 없다.
            "health": False,
            # 쓴 근거가 하나라도 있으면, 그건 시야 검사를 통과한 근거다.
            "visibility_verified": bool(used_evidence_ids),
        },
        evidence_ids=used_evidence_ids,
        missing_reasons=missing_reasons,
    )


def _vision_missing_reason(vision: VisionResult | None) -> str:
    """비전 결과가 없을 때 그 이유를 짧은 문자열로 만든다."""
    if vision is None:
        return "vision_not_run"
    # FixtureVisionExtractor 등은 건너뛴 이유를 warnings에 남긴다. (예: video_missing, calibration_hold)
    for warning in vision.warnings:
        if warning.startswith("video_missing"):
            return "video_missing"
        if warning.startswith("calibration_hold"):
            return "calibration_mismatch"
    if vision.frame_count == 0:
        return "no_frames"
    return "vision_unavailable"


def _pick_latest_eligible_value(
    feature_name: str,
    vision_evidence: list[Evidence],
    decision_ms: int,
    lookup: dict[str, Evidence],
) -> tuple[int | float | None, str | None, str | None]:
    """특징 하나에 대해, 쓸 수 있는 근거 중 판단 시점에 가장 가까운(최신) 값을 고른다.

    돌려주는 값: (특징 값, 쓴 근거 ID, 못 구했을 때 이유)
    """
    # 이 특징 값을 담고 있는 비전 근거만 후보로 본다.
    candidates = [
        ev
        for ev in vision_evidence
        if ev.type == EvidenceType.VISION_OBSERVATION and feature_name in ev.payload
    ]
    if not candidates:
        # 탐지기가 이 값을 아예 안 남겼다. ("적을 0명 봤다"와 다르다)
        return None, None, "not_observed"

    rejected: list[str] = []
    best: Evidence | None = None
    for ev in candidates:
        # 규칙 1~4 (미래 정보, 늦은 정보, 시야, 원재료) 검사
        ok, reason = check_decision_evidence_eligibility(ev, decision_ms, lookup)
        if not ok:
            rejected.append(f"{ev.evidence_id}={reason}")
            continue
        # 너무 오래된 관측은 지금 상황을 나타내지 못한다.
        if decision_ms - ev.observed_at_ms > MAX_OBSERVATION_AGE_MS:
            rejected.append(f"{ev.evidence_id}=stale_over_{MAX_OBSERVATION_AGE_MS}ms")
            continue
        # 남은 것 중 판단 시점에 가장 가까운 관측을 고른다.
        if best is None or ev.observed_at_ms > best.observed_at_ms:
            best = ev

    if best is None:
        # 후보는 있었지만 전부 탈락. 왜 탈락했는지 그대로 남겨서 리포트에서 설명할 수 있게 한다.
        return None, None, "no_eligible_evidence:" + ",".join(sorted(rejected))

    value = best.payload[feature_name]
    return value, best.evidence_id, None
