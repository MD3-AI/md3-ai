"""미니맵 탐지 결과에서 근처 아군·적 수를 직접 세는 로직 테스트.

정의 (A 결정): 반지름 0.1, 본인 포함, 대상들의 중심점 기준.
마지막 테스트는 합성 미니맵 그림 → OpenCV 탐지 → 숫자 세기 → 규칙 판단까지 끝까지 돌린다.
"""

from __future__ import annotations

import json
from pathlib import Path

from chronos.analysis import analyze_scene
from chronos.features import (
    NEARBY_RADIUS_NORM,
    build_scene_features,
    nearby_count_evidence_from_detections,
)
from chronos.features.nearby_counts import ANCHOR_SCENE_FALLBACK, ANCHOR_SUBJECT_CENTER
from chronos.schemas import (
    CaptureMode,
    CoordinateSpace,
    Location,
    Scene,
    SceneType,
    VideoArtifact,
    Visibility,
    VisionDetection,
    VisionResult,
    check_decision_evidence_eligibility,
)
from chronos.vision import (
    FixtureVisionExtractor,
    SyntheticMarker,
    detect_synthetic_markers_opencv,
    load_vision_calibration,
    render_synthetic_minimap_frame,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
CALIBRATION_PATH = REPO_ROOT / "configs" / "vision" / "minimap_1080p_default.yaml"

DECISION_MS = 600_000
FRAME_MS = DECISION_MS - 500  # 판단 0.5초 전 프레임


def _scene(subjects: list[int], loc: tuple[float, float] | None = (0.5, 0.5)) -> Scene:
    return Scene(
        match_id="m_test",
        scene_id="s_test",
        scene_type=SceneType.FIGHT,
        start_ms=DECISION_MS - 10_000,
        decision_ms=DECISION_MS,
        end_ms=DECISION_MS + 10_000,
        location=(
            Location(space=CoordinateSpace.MINIMAP_NORMALIZED, x=loc[0], y=loc[1])
            if loc is not None
            else None
        ),
        subject_participant_ids=subjects,
    )


def _det(
    label: str,
    xy: tuple[float, float],
    pid: int | None = None,
    vis: Visibility = Visibility.TEAM_VISIBLE,
) -> VisionDetection:
    return VisionDetection(
        label=label,
        confidence=0.9,
        bbox_px=(0.0, 0.0, 1.0, 1.0),
        center_px=(0.0, 0.0),
        center_norm=xy,
        participant_id=pid,
        visibility=vis,
    )


def _vision(
    detections: list[VisionDetection],
    capture_mode: CaptureMode = CaptureMode.TEAM_FOG_REPLAY,
) -> VisionResult:
    return VisionResult(
        scene_id="s_test",
        artifact_id="video_test",
        capture_mode=capture_mode,
        calibration_id="minimap_1920x1080_ui100_v1",
        calibration_matched=True,
        frame_count=1,
        detections_by_time_ms={FRAME_MS: detections},
        evidence=[],  # payload 집계가 없으므로 탐지 결과에서 직접 세야 한다
        is_mock=True,
    )


def _only_evidence(scene: Scene, vision: VisionResult):
    items = nearby_count_evidence_from_detections(scene, vision)
    assert len(items) == 1
    return items[0]


# ---------------------------------------------------------------------------
# 정의 3가지가 코드대로 동작하는지
# ---------------------------------------------------------------------------


def test_anchor_is_center_of_subjects_and_radius_boundary() -> None:
    """대상 2명(1, 2)의 중심 = (0.5, 0.5). 반지름 0.1 경계 안/밖 확인."""
    scene = _scene([1, 2], loc=None)
    r = NEARBY_RADIUS_NORM
    ev = _only_evidence(
        scene,
        _vision(
            [
                _det("ally_icon", (0.45, 0.5), pid=1),
                _det("ally_icon", (0.55, 0.5), pid=2),
                _det("enemy_icon", (0.5 + r - 0.001, 0.5)),  # 경계 바로 안 → 셈
                _det("enemy_icon", (0.5, 0.5 + r + 0.001)),  # 경계 바로 밖 → 안 셈
                _det("ally_icon", (0.5, 0.5 - r + 0.001)),  # 근처 다른 아군 → 셈
            ]
        ),
    )
    assert ev.payload["anchor"] == ANCHOR_SUBJECT_CENTER
    assert ev.payload["anchor_xy"] == [0.5, 0.5]
    assert ev.payload["nearby_ally_count"] == 3  # 본인 2명 + 근처 아군 1명
    assert ev.payload["nearby_enemy_count_observed"] == 1


def test_subject_is_always_counted_even_outside_radius() -> None:
    """결정 2: 대상이 멀리 흩어져 있어도 본인은 항상 아군 수에 들어간다."""
    scene = _scene([1, 2], loc=None)
    ev = _only_evidence(
        scene,
        _vision(
            [
                _det("ally_icon", (0.2, 0.5), pid=1),  # 중심(0.5,0.5)에서 0.3 떨어짐
                _det("ally_icon", (0.8, 0.5), pid=2),
            ]
        ),
    )
    assert ev.payload["nearby_ally_count"] == 2


def test_fallback_to_scene_location_when_no_participant_ids() -> None:
    """지금 탐지기는 '누구인지' 모른다 → 장면 위치를 기준점으로 대신 쓰고 그 사실을 남긴다."""
    scene = _scene([1], loc=(0.3, 0.3))
    ev = _only_evidence(
        scene,
        _vision([_det("ally_icon", (0.31, 0.3)), _det("enemy_icon", (0.35, 0.3))]),
    )
    assert ev.payload["anchor"] == ANCHOR_SCENE_FALLBACK
    assert ev.payload["nearby_ally_count"] == 1
    assert ev.payload["nearby_enemy_count_observed"] == 1


def test_no_anchor_means_no_evidence() -> None:
    """대상 아이콘도 없고 장면 위치도 없으면 기준점이 없어 세지 않는다."""
    scene = _scene([1], loc=None)
    assert (
        nearby_count_evidence_from_detections(
            scene, _vision([_det("enemy_icon", (0.5, 0.5))])
        )
        == []
    )


def test_zero_allies_means_subject_not_detected_not_zero() -> None:
    """본인 포함인데 아군 0명 = 본인도 못 찾음 → 아군 수는 비우고(None) 이유를 남긴다."""
    scene = _scene([1], loc=(0.5, 0.5))
    vision = _vision([_det("enemy_icon", (0.52, 0.5))])
    ev = _only_evidence(scene, vision)
    assert "nearby_ally_count" not in ev.payload
    assert ev.payload["ally_count_note"] == "subject_not_detected"

    features = build_scene_features(scene, vision)
    assert features.features["nearby_ally_count"] is None
    assert features.features["nearby_enemy_count_observed"] == 1


def test_observer_only_enemy_makes_whole_count_ineligible() -> None:
    """근처 적 한 명이라도 '관전자만 봄'이면 그 숫자 전체를 판단 근거로 못 쓴다."""
    scene = _scene([1], loc=(0.5, 0.5))
    vision = _vision(
        [
            _det("ally_icon", (0.5, 0.5)),
            _det("enemy_icon", (0.52, 0.5), vis=Visibility.OBSERVER_ONLY),
        ],
        capture_mode=CaptureMode.OBSERVER_REPLAY,
    )
    ev = _only_evidence(scene, vision)
    assert ev.visibility == Visibility.OBSERVER_ONLY
    ok, reason = check_decision_evidence_eligibility(ev, DECISION_MS)
    assert (ok, reason) == (False, "disallowed_visibility:observer_only")


def test_zero_enemies_seen_in_team_fog_is_a_real_observation() -> None:
    """팀 시야 영상에서 근처 적 0명은 '팀이 적을 못 봤다'는 관측값 → team_visible로 쓸 수 있다."""
    scene = _scene([1], loc=(0.5, 0.5))
    ev = _only_evidence(scene, _vision([_det("ally_icon", (0.5, 0.5))]))
    assert ev.payload["nearby_enemy_count_observed"] == 0
    assert ev.visibility == Visibility.TEAM_VISIBLE


def test_fixture_payload_disagrees_with_agreed_radius() -> None:
    """발견 기록용: fixture s01은 '적 4명'이라고 적혀 있지만, 반지름 0.1로 직접 세면 3명이다.

    fixture의 4명은 "근처" 정의가 없을 때 사람이 적은 숫자다. 정답지를 종수님과 다시 볼 때 확인할 것.
    지금 특징 추출은 payload 숫자가 있으면 그걸 먼저 쓰므로 s01 결과(4명)는 그대로다.
    """
    raw = json.loads(
        (FIXTURES_DIR / "fixture_001_match.json").read_text(encoding="utf-8")
    )
    scene = Scene.from_dict(raw["scenes"][0])
    vision = FixtureVisionExtractor(
        FIXTURES_DIR / "fixture_001_vision_sample.json",
        load_vision_calibration(CALIBRATION_PATH),
    ).extract(
        scene=scene, video=VideoArtifact.from_dict(raw["video_artifact"]), sync=None
    )
    counted = nearby_count_evidence_from_detections(scene, vision)
    assert counted[0].payload["nearby_enemy_count_observed"] == 3
    assert counted[0].payload["nearby_ally_count"] == 2


# ---------------------------------------------------------------------------
# 처음부터 끝까지: 합성 그림 → OpenCV 탐지 → 숫자 세기 → 규칙 판단
# ---------------------------------------------------------------------------


def test_end_to_end_synthetic_frame_to_judgment() -> None:
    cal = load_vision_calibration(CALIBRATION_PATH)
    scene = _scene([1], loc=(0.5, 0.5))

    # 기준점 (0.5, 0.5) 근처: 아군 1(본인) + 적 3, 멀리: 적 1
    markers = [
        SyntheticMarker("ally_icon", (0.5, 0.5)),
        SyntheticMarker("enemy_icon", (0.56, 0.5)),
        SyntheticMarker("enemy_icon", (0.5, 0.57)),
        SyntheticMarker("enemy_icon", (0.44, 0.45)),
        SyntheticMarker("enemy_icon", (0.85, 0.2)),  # 멀리 있음 → 안 셈
    ]
    frame = render_synthetic_minimap_frame(markers, calibration=cal)
    detections, warnings = detect_synthetic_markers_opencv(
        frame, calibration=cal, ui_scale=1.0, capture_mode=CaptureMode.TEAM_FOG_REPLAY
    )
    assert warnings == []
    assert len(detections) == 5

    vision = _vision(detections)
    features = build_scene_features(scene, vision)
    assert features.features["nearby_ally_count"] == 1
    assert features.features["nearby_enemy_count_observed"] == 3
    assert features.evidence_ids == [f"s_test_det_{FRAME_MS}"]

    by_id = {
        ev.evidence_id: ev
        for ev in nearby_count_evidence_from_detections(scene, vision)
    }
    analysis = analyze_scene(scene, features, by_id)
    # 보인 적 3 > 아군 1 → 대안 2개. 탐지기 품질이 low라 신뢰 수준도 low.
    assert analysis.judgment_held is False
    assert [a.action for a in analysis.alternatives] == ["wait_for_allies", "disengage"]
    assert all(a.confidence.value == "low" for a in analysis.alternatives)
