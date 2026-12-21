"""특징 추출(features)과 규칙 판단(analysis) 테스트.

fixture 3개 장면을 비전 → 특징 → 판단 순서로 돌려서, 검수표(expected_review)와 같은 답이 나오는지 본다.
그리고 경계 상황(오래된 관측, 적 0명 관측, 관전 리플레이 등)을 따로 확인한다.
"""

# ──[합의 필요 #5] 검수표(정답지) 같이 만들기 ─────────────────────────────
# 무엇을 정하나: tests/fixtures/fixture_001_expected_review.json 의 "정답"
#   - 장면마다: 써도 되는 근거, 쓰면 안 되는 근거, 나와야 할 대안, 판단 보류 여부와 이유
# 지금 상태:     동경 혼자 작성함. 특히 s03(영상 없는 오브젝트 장면 → 판단 보류)은 새로 추가.
# 같이 할 일:    1) 같은 장면을 각자 따로 보고 정답을 적는다 (서로 안 보고)
#                2) 비교해서 다른 부분을 토론하고 하나로 합친다
#                3) 판단 보류가 정답인 장면을 꼭 넣는다
# 왜 같이 하나:  한 사람이 만든 정답지로 자기 코드를 채점하면 의미가 없다.
# 정하면 바꿀 곳: expected_review.json → 이 테스트가 자동으로 새 정답으로 채점한다
# ─────────────────────────────────────────────────────────────────────

from __future__ import annotations

import json
from pathlib import Path

from chronos.analysis import (
    HOLD_ENEMY_COUNT_LOWER_BOUND,
    HOLD_NO_ENEMY_OBSERVATION,
    HOLD_VISION_UNAVAILABLE,
    analyze_scene,
)
from chronos.features import MAX_OBSERVATION_AGE_MS, build_scene_features
from chronos.schemas import (
    CaptureMode,
    ConfidenceLevel,
    Evidence,
    EvidenceType,
    Scene,
    SceneReport,
    VerificationStatus,
    VideoArtifact,
    Visibility,
    VisionResult,
    validate_scene_report_evidence,
)
from chronos.vision import FixtureVisionExtractor, load_vision_calibration

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
CALIBRATION_PATH = REPO_ROOT / "configs" / "vision" / "minimap_1080p_default.yaml"


def _load(name: str) -> dict:
    with (FIXTURES_DIR / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _scene(scene_id: str) -> Scene:
    raw = _load("fixture_001_match.json")
    return next(Scene.from_dict(s) for s in raw["scenes"] if s["scene_id"] == scene_id)


def _video(capture_mode: CaptureMode | None = None) -> VideoArtifact:
    video = VideoArtifact.from_dict(_load("fixture_001_match.json")["video_artifact"])
    if capture_mode is not None:
        video = VideoArtifact.from_dict({**video.to_dict(), "capture_mode": capture_mode})
    return video


# ──[합의 필요 #7] 실제 파이프라인 연결과 주말 통합 점검 ────────────────────────
# 무엇을 정하나: 아래 _run()은 테스트용 임시 연결이다. 진짜 연결은 종수님 pipeline/ 담당.
#   - 종수님 pipeline이 A 함수를 어떤 순서·이름으로 부를지
#       FixtureVisionExtractor.extract() → build_scene_features() → analyze_scene()
#   - A가 돌려준 결과(FeatureSet, AnalysisEvidence)를 DB 어디에 저장할지
# 주말 점검:     수동으로 고른 장면 하나로 "경기 입력 → 비전 → 특징 → 판단 → 저장"을
#                오프라인으로 끝까지 돌리고, 같은 입력을 두 번 넣어 결과·저장 건수가 같은지 확인
#                (설계서 인수 기준 M01, M02)
# 필요한 것:     종수님의 수집기(collectors/)와 저장소(storage/)
# ─────────────────────────────────────────────────────────────────────
def _run(scene: Scene, video: VideoArtifact | None):
    """비전 → 특징 → 판단을 한 번에 돌린다. (실제 파이프라인 연결 전 임시 흐름)"""
    extractor = FixtureVisionExtractor(
        FIXTURES_DIR / "fixture_001_vision_sample.json",
        load_vision_calibration(CALIBRATION_PATH),
    )
    vision = extractor.extract(scene=scene, video=video, sync=None)
    features = build_scene_features(scene, vision)
    by_id = {ev.evidence_id: ev for ev in vision.evidence}
    analysis = analyze_scene(scene, features, by_id)
    return vision, features, analysis, by_id


def _to_report(scene: Scene, analysis, by_id) -> SceneReport:
    """검증기 확인용으로 AnalysisEvidence를 최소한의 SceneReport로 옮긴다.

    실제 리포트 생성은 B의 agents/ 담당이다. 여기서는 "A의 판단 결과가 검증기를 통과하는가"만 본다.
    """
    return SceneReport(
        match_id=scene.match_id,
        scene_id=scene.scene_id,
        decision_ms=scene.decision_ms,
        whose_action=list(scene.subject_participant_ids),
        where=scene.location.zone if scene.location else None,
        observed_action={
            "label": analysis.observed_action_label,
            "evidence_ids": analysis.observed_action_evidence_ids,
        },
        observed_outcome={
            "label": analysis.observed_outcome_label,
            "evidence_ids": analysis.observed_outcome_evidence_ids,
        },
        alternatives=analysis.alternatives,
        limitations=analysis.limitations,
        verification_status=VerificationStatus.PASSED,
        pipeline_version="0.1.0",
        judgment_held=analysis.judgment_held,
        hold_reason=analysis.hold_reason,
    )


# ---------------------------------------------------------------------------
# fixture 장면 3개: 검수표와 같은 답이 나오는지
# ---------------------------------------------------------------------------


def test_s01_outnumbered_fight_gives_two_alternatives_matching_review() -> None:
    review = _load("fixture_001_expected_review.json")["scenes"]["fixture_001_s01"]
    scene = _scene("fixture_001_s01")
    _, features, analysis, by_id = _run(scene, _video())

    # 특징: 아군 2, 보인 적 4 (ev_01에서 꺼냄)
    assert features.features["nearby_ally_count"] == 2
    assert features.features["nearby_enemy_count_observed"] == 4
    assert features.evidence_ids == ["ev_01"]
    assert features.cutoff_ms == scene.decision_ms

    # 판단: 보류 아님, 대안 2개 이상, 검수표가 허용한 대안만
    assert analysis.judgment_held is review["expect_judgment_held"] is False
    assert len(analysis.alternatives) >= review["min_alternatives"]
    assert {a.action for a in analysis.alternatives} <= set(review["allowed_alternative_actions"])

    # 대안 근거는 검수표의 "써도 되는 근거" 안에서만, "금지 근거"는 절대 안 씀
    cited = {eid for a in analysis.alternatives for eid in a.evidence_ids}
    assert cited <= set(review["eligible_decision_evidence_ids"])
    assert cited.isdisjoint(review["forbidden_decision_evidence_ids"])

    # 확률 없음, 신뢰 수준은 규칙 상한(medium) 이하
    assert all(a.probability is None for a in analysis.alternatives)
    assert all(a.confidence != ConfidenceLevel.HIGH for a in analysis.alternatives)

    # 실제 행동·결과는 사후 설명용으로 따로 기록 (결과 근거 ev_03은 미래 정보지만 여기선 허용)
    assert analysis.observed_action_label == "engage"
    assert analysis.observed_outcome_label == "fight_loss"
    assert analysis.observed_outcome_evidence_ids == review["outcome_only_evidence_ids"]

    # 이 판단을 리포트로 옮기면 검증기를 통과해야 한다
    assert validate_scene_report_evidence(_to_report(scene, analysis, by_id), by_id) == []


def test_s02_boundary_scene_holds_because_enemy_evidence_is_ineligible() -> None:
    review = _load("fixture_001_expected_review.json")["scenes"]["fixture_001_s02_boundary"]
    scene = _scene("fixture_001_s02_boundary")
    _, features, analysis, by_id = _run(scene, _video())

    # 아군 수는 E1에서 구함. 적 수는 E2(늦게 도착), E3(관전자만 봄)이 모두 탈락해 None.
    assert features.features["nearby_ally_count"] == 1
    assert features.features["nearby_enemy_count_observed"] is None
    reason = features.missing_reasons["nearby_enemy_count_observed"]
    assert "E2=available_after_decision" in reason
    assert "E3=disallowed_visibility:observer_only" in reason
    assert features.evidence_ids == review["eligible_decision_evidence_ids"]

    assert analysis.judgment_held is True
    assert analysis.hold_reason == review["expected_hold_reason"] == HOLD_NO_ENEMY_OBSERVATION
    assert analysis.alternatives == []
    assert validate_scene_report_evidence(_to_report(scene, analysis, by_id), by_id) == []


def test_s03_without_video_holds_with_vision_unavailable() -> None:
    review = _load("fixture_001_expected_review.json")["scenes"]["fixture_001_s03"]
    scene = _scene("fixture_001_s03")
    _, features, analysis, by_id = _run(scene, None)

    assert features.features["nearby_ally_count"] is None
    assert features.missing_reasons["nearby_ally_count"] == "video_missing"
    assert features.availability["vision"] is False

    assert analysis.judgment_held is True
    assert analysis.hold_reason == review["expected_hold_reason"] == HOLD_VISION_UNAVAILABLE
    assert validate_scene_report_evidence(_to_report(scene, analysis, by_id), by_id) == []


# ---------------------------------------------------------------------------
# 경계 상황
# ---------------------------------------------------------------------------


def _vision_with(evidence: list[Evidence], scene: Scene) -> VisionResult:
    return VisionResult(
        scene_id=scene.scene_id,
        artifact_id="video_fixture_01",
        capture_mode=CaptureMode.TEAM_FOG_REPLAY,
        calibration_id="minimap_1920x1080_ui100_v1",
        calibration_matched=True,
        frame_count=1,
        detections_by_time_ms={},
        evidence=evidence,
        is_mock=True,
    )


def _obs(eid: str, scene: Scene, observed_ms: int, payload: dict) -> Evidence:
    return Evidence(
        evidence_id=eid,
        match_id=scene.match_id,
        scene_id=scene.scene_id,
        type=EvidenceType.VISION_OBSERVATION,
        source={"artifact_id": "video_fixture_01", "video_time_ms": observed_ms},
        observed_at_ms=observed_ms,
        available_at_ms=observed_ms,
        visibility=Visibility.TEAM_VISIBLE,
        quality=ConfidenceLevel.HIGH,
        payload=payload,
    )


def test_stale_observation_is_not_used() -> None:
    scene = _scene("fixture_001_s01")
    old_ms = scene.decision_ms - MAX_OBSERVATION_AGE_MS - 1
    vision = _vision_with(
        [_obs("old", scene, old_ms, {"nearby_ally_count": 2, "nearby_enemy_count_observed": 4})],
        scene,
    )
    features = build_scene_features(scene, vision)
    assert features.features["nearby_enemy_count_observed"] is None
    assert "old=stale_over_" in features.missing_reasons["nearby_enemy_count_observed"]


def test_latest_eligible_observation_wins() -> None:
    scene = _scene("fixture_001_s01")
    d = scene.decision_ms
    vision = _vision_with(
        [
            _obs("earlier", scene, d - 3000, {"nearby_ally_count": 1, "nearby_enemy_count_observed": 1}),
            _obs("later", scene, d - 500, {"nearby_ally_count": 2, "nearby_enemy_count_observed": 3}),
        ],
        scene,
    )
    features = build_scene_features(scene, vision)
    assert features.features["nearby_enemy_count_observed"] == 3
    assert features.evidence_ids == ["later"]


def test_fewer_or_equal_observed_enemies_is_not_called_an_advantage() -> None:
    """보인 적 ≤ 아군이어도 안 보이는 적이 있을 수 있으니 판단 보류."""
    scene = _scene("fixture_001_s01")
    for ally, enemy in [(3, 2), (2, 2), (1, 0)]:
        vision = _vision_with(
            [_obs("e", scene, scene.decision_ms - 100,
                  {"nearby_ally_count": ally, "nearby_enemy_count_observed": enemy})],
            scene,
        )
        features = build_scene_features(scene, vision)
        analysis = analyze_scene(scene, features, {ev.evidence_id: ev for ev in vision.evidence})
        assert analysis.judgment_held is True, (ally, enemy)
        assert analysis.hold_reason == HOLD_ENEMY_COUNT_LOWER_BOUND
        assert analysis.alternatives == []


def test_zero_observed_enemies_is_a_value_not_missing() -> None:
    """적 0명 관측은 None(모름)이 아니라 0(관측값)으로 남아야 한다."""
    scene = _scene("fixture_001_s01")
    vision = _vision_with(
        [_obs("z", scene, scene.decision_ms - 100,
              {"nearby_ally_count": 1, "nearby_enemy_count_observed": 0})],
        scene,
    )
    features = build_scene_features(scene, vision)
    assert features.features["nearby_enemy_count_observed"] == 0
    assert "nearby_enemy_count_observed" not in features.missing_reasons


def test_observer_replay_blocks_enemy_count_and_holds() -> None:
    """관전 리플레이면 ev_01이 '관전자만 봄'으로 내려가서 특징이 비고 판단 보류."""
    scene = _scene("fixture_001_s01")
    _, features, analysis, _ = _run(scene, _video(CaptureMode.OBSERVER_REPLAY))
    assert features.features["nearby_enemy_count_observed"] is None
    assert "ev_01=disallowed_visibility:observer_only" in (
        features.missing_reasons["nearby_enemy_count_observed"]
    )
    assert analysis.judgment_held is True
    assert analysis.hold_reason == HOLD_NO_ENEMY_OBSERVATION


def test_calibration_mismatch_holds_with_reason() -> None:
    scene = _scene("fixture_001_s01")
    video = VideoArtifact.from_dict({**_video().to_dict(), "width": 2560, "height": 1440})
    _, features, analysis, _ = _run(scene, video)
    assert features.missing_reasons["nearby_ally_count"] == "calibration_mismatch"
    assert analysis.hold_reason == HOLD_VISION_UNAVAILABLE


def test_pipeline_is_deterministic() -> None:
    """같은 입력을 두 번 넣으면 결과가 완전히 같아야 한다 (재현성)."""
    scene = _scene("fixture_001_s01")
    first = _run(scene, _video())
    second = _run(scene, _video())
    assert first[1].to_dict() == second[1].to_dict()
    assert first[2].to_dict() == second[2].to_dict()
