"""미니맵 탐지 결과(아이콘 위치)에서 "근처 아군 수"와 "보인 적 수"를 직접 센다. (A 담당)

정의 (A 결정, 2026-12-18 · 종수님께 공유 필요):
  1) 근처 = 기준점에서 미니맵 좌표 반지름 0.1 이내
           (미니맵 전체 폭을 1로 볼 때 10%. 임시 값이며 실제 영상으로 조정한다)
  2) 아군 수에는 분석 대상 플레이어 "본인"도 포함한다. 혼자 있으면 1명.
  3) 분석 대상이 여러 명이면 그 사람들 위치의 "중심점(평균)"을 기준점으로 쓴다.

그림으로 보면:
      ● 아군   ▲ 적   ✚ 기준점(대상들의 중심)   ○ 반지름 0.1 원
                 ▲
            ○───────○
           │  ● ✚ ●  │ ▲      ← 원 안의 ● 2명, ▲ 0명 + 원 밖 ▲ 2명
            ○───────○
      → 근처 아군 2, 보인 적 0

기준점을 어떻게 찾나:
  - 탐지 결과에 participant_id(누구인지)가 붙어 있으면, 분석 대상들의 아이콘 위치 평균.
  - 지금 탐지기는 아군/적 색만 구분하고 "누구인지"는 모른다.
    그래서 participant_id가 없으면 장면에 적힌 위치(scene.location)를 대신 쓰고,
    근거 payload에 anchor="scene_location_fallback"이라고 남긴다. (결정 3과 다른 임시 방법)

알려진 한계:
  - 아이콘이 겹치면 탐지기가 하나로 합쳐서 셀 수 있다 → 실제보다 적게 셀 수 있다.
  - 보인 적 수는 "최소한 이만큼"이다. 안 보이는 적이 더 있을 수 있다.
"""

from __future__ import annotations

import math

from chronos.schemas import (
    ConfidenceLevel,
    CoordinateSpace,
    Evidence,
    EvidenceType,
    Scene,
    Visibility,
    VisionDetection,
    VisionResult,
    cap_vision_evidence_visibility,
)

# 결정 1: "근처" 반지름 (미니맵 정규화 좌표 기준, 임시 값)
NEARBY_RADIUS_NORM = 0.1

# 기준점을 어디서 얻었는지 (근거 payload의 "anchor" 값)
ANCHOR_SUBJECT_CENTER = "subject_center"  # 결정 3대로: 대상들의 중심
ANCHOR_SCENE_FALLBACK = (
    "scene_location_fallback"  # 대상 아이콘을 못 찾아서 장면 위치로 대신함
)

# 시야 등급 "나쁜 순서". 여러 아이콘을 하나의 근거로 묶을 때 가장 나쁜 등급을 따른다.
# (적 한 명이라도 "관전자만 봄"이면 그 숫자 전체를 판단 근거로 쓰면 안 되기 때문)
_VISIBILITY_WORST_FIRST = [
    Visibility.OBSERVER_ONLY,
    Visibility.UNKNOWN,
    Visibility.TEAM_VISIBLE,
    Visibility.PLAYER_VISIBLE,
]


def nearby_count_evidence_from_detections(
    scene: Scene,
    vision: VisionResult,
) -> list[Evidence]:
    """비전 결과의 프레임마다 근처 아군·적 수를 세서, 프레임당 근거 1개씩 만든다.

    만든 근거:
      - 종류: vision_observation (영상에서 직접 센 관측)
      - 시각: 그 프레임의 게임 시간 (detections_by_time_ms의 키를 게임 시간으로 본다)
      - payload: nearby_ally_count, nearby_enemy_count_observed, anchor, radius_norm 등
      - 품질: low (탐지기가 실제 영상으로 검증되지 않았으므로)
    판단 시점보다 뒤 프레임도 일단 만든다. 걸러내는 건 근거 검사 규칙이 한다.
    """
    evidence: list[Evidence] = []
    for time_ms in sorted(vision.detections_by_time_ms):
        detections = vision.detections_by_time_ms[time_ms]
        item = _count_one_frame(scene, vision, time_ms, detections)
        if item is not None:
            evidence.append(item)
    return evidence


def _count_one_frame(
    scene: Scene,
    vision: VisionResult,
    time_ms: int,
    detections: list[VisionDetection],
) -> Evidence | None:
    """프레임 하나에서 기준점을 정하고 반지름 안의 아군·적을 센다."""
    anchor_xy, anchor_kind = _find_anchor(scene, detections)
    if anchor_xy is None:
        # 기준점을 정할 방법이 없으면 이 프레임은 세지 않는다.
        return None

    subject_ids = set(scene.subject_participant_ids)
    counted: list[VisionDetection] = []
    ally_count = 0
    enemy_count = 0
    for det in detections:
        if det.center_norm is None:
            # 좌표 변환이 보류된(설정 불일치 등) 탐지는 거리를 잴 수 없다.
            continue
        is_subject = (
            det.participant_id is not None and det.participant_id in subject_ids
        )
        near = _distance(det.center_norm, anchor_xy) <= NEARBY_RADIUS_NORM
        if det.label == "ally_icon" and (near or is_subject):
            # 결정 2: 본인(분석 대상)은 거리와 상관없이 항상 아군 수에 포함
            ally_count += 1
            counted.append(det)
        elif det.label == "enemy_icon" and near:
            enemy_count += 1
            counted.append(det)

    payload: dict[str, object] = {
        "nearby_enemy_count_observed": enemy_count,
        "anchor": anchor_kind,
        "anchor_xy": [round(anchor_xy[0], 6), round(anchor_xy[1], 6)],
        "radius_norm": NEARBY_RADIUS_NORM,
        "counting_rule": "include_subject",
    }
    if ally_count > 0:
        payload["nearby_ally_count"] = ally_count
    else:
        # 본인을 포함해서 세는데 아군이 0명 = 본인 아이콘조차 못 찾았다는 뜻.
        # "아군 0명"이라고 하면 틀린 말이 되므로 아군 수는 비워 둔다.
        payload["ally_count_note"] = "subject_not_detected"

    return Evidence(
        evidence_id=f"{scene.scene_id}_det_{time_ms}",
        match_id=scene.match_id,
        scene_id=scene.scene_id,
        type=EvidenceType.VISION_OBSERVATION,
        source={
            "artifact_id": vision.artifact_id,
            "frame_game_time_ms": time_ms,
            "derived_from": "detections_by_time_ms",
        },
        observed_at_ms=time_ms,
        available_at_ms=time_ms,
        visibility=_combined_visibility(vision, counted),
        quality=ConfidenceLevel.LOW,
        payload=payload,
    )


def _find_anchor(
    scene: Scene,
    detections: list[VisionDetection],
) -> tuple[tuple[float, float] | None, str]:
    """기준점을 찾는다. 대상 아이콘이 있으면 그 중심, 없으면 장면 위치."""
    subject_ids = set(scene.subject_participant_ids)
    subject_points = [
        det.center_norm
        for det in detections
        if det.participant_id is not None
        and det.participant_id in subject_ids
        and det.center_norm is not None
    ]
    if subject_points:
        # 결정 3: 대상들의 중심점 = x 평균, y 평균
        cx = sum(p[0] for p in subject_points) / len(subject_points)
        cy = sum(p[1] for p in subject_points) / len(subject_points)
        return (cx, cy), ANCHOR_SUBJECT_CENTER

    loc = scene.location
    if (
        loc is not None
        and loc.space == CoordinateSpace.MINIMAP_NORMALIZED
        and loc.x is not None
        and loc.y is not None
    ):
        return (loc.x, loc.y), ANCHOR_SCENE_FALLBACK
    return None, ""


def _combined_visibility(
    vision: VisionResult, counted: list[VisionDetection]
) -> Visibility:
    """센 아이콘들의 시야 등급 중 가장 나쁜 것을 근거 전체의 등급으로 쓴다.

    아무것도 안 셌으면 녹화 방식이 보장하는 등급을 쓴다.
    (예: 팀 시야 리플레이에서 "적 0명"은 팀이 실제로 적을 못 본 것 → team_visible)
    """
    base = cap_vision_evidence_visibility(Visibility.TEAM_VISIBLE, vision.capture_mode)
    levels = [base] + [det.visibility for det in counted]
    return min(levels, key=_VISIBILITY_WORST_FIRST.index)


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    """두 점 사이의 직선 거리 (미니맵이 정사각형이라 정규화 좌표로 바로 잴 수 있다)."""
    return math.hypot(a[0] - b[0], a[1] - b[1])
