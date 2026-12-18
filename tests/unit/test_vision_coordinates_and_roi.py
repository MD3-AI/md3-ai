"""Unit tests for vision ROI calibration, coordinate transforms, and synthetic extractors."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from chronos.schemas import (
    CaptureMode,
    CoordinateSpace,
    Scene,
    VideoArtifact,
    Visibility,
    check_decision_evidence_eligibility,
)
from chronos.vision import (
    CalibrationMismatchError,
    FixtureVisionExtractor,
    SyntheticMarker,
    crop_minimap_roi,
    detect_synthetic_markers_opencv,
    load_vision_calibration,
    minimap_normalized_to_screen_px,
    render_synthetic_minimap_frame,
    screen_px_to_minimap_normalized,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CALIBRATION_PATH = REPO_ROOT / "configs" / "vision" / "minimap_1080p_default.yaml"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def test_load_default_1080p_calibration_config() -> None:
    cal = load_vision_calibration(CALIBRATION_PATH)
    assert cal.calibration_id == "minimap_1920x1080_ui100_v1"
    assert cal.frame_width == 1920
    assert cal.frame_height == 1080
    assert cal.ui_scale == 1.0
    assert cal.world_mapping_verified is False
    assert (cal.minimap_roi.x, cal.minimap_roi.y, cal.minimap_roi.width, cal.minimap_roi.height) == (
        1620,
        780,
        280,
        280,
    )


def test_coordinate_roundtrip_and_calibration_mismatch_holds() -> None:
    cal = load_vision_calibration(CALIBRATION_PATH)

    px = minimap_normalized_to_screen_px(0.5, 0.25, calibration=cal, zone="mid")
    assert px.ok and px.location is not None
    assert px.location.space == CoordinateSpace.SCREEN_PX
    assert px.location.x == pytest.approx(1760.0)
    assert px.location.y == pytest.approx(850.0)

    back = screen_px_to_minimap_normalized(
        px.location.x,
        px.location.y,
        frame_width=1920,
        frame_height=1080,
        ui_scale=1.0,
        calibration=cal,
        zone="mid",
    )
    assert back.ok and back.location is not None
    assert back.location.space == CoordinateSpace.MINIMAP_NORMALIZED
    assert back.location.x == pytest.approx(0.5, abs=1e-5)
    assert back.location.y == pytest.approx(0.25, abs=1e-5)

    # Resolution mismatch -> hold coordinate conversion.
    wrong_res = screen_px_to_minimap_normalized(
        1760.0,
        850.0,
        frame_width=1280,
        frame_height=720,
        ui_scale=1.0,
        calibration=cal,
    )
    assert not wrong_res.ok
    assert wrong_res.status == "calibration_mismatch"
    assert wrong_res.location is None

    # UI scale mismatch -> hold coordinate conversion.
    wrong_scale = screen_px_to_minimap_normalized(
        1760.0,
        850.0,
        frame_width=1920,
        frame_height=1080,
        ui_scale=0.8,
        calibration=cal,
    )
    assert not wrong_scale.ok
    assert wrong_scale.status == "calibration_mismatch"

    # Missing UI scale -> hold coordinate conversion.
    missing_scale = screen_px_to_minimap_normalized(
        1760.0,
        850.0,
        frame_width=1920,
        frame_height=1080,
        ui_scale=None,
        calibration=cal,
    )
    assert not missing_scale.ok
    assert missing_scale.reason == "missing_ui_scale"

    # Point outside minimap ROI -> out_of_roi.
    outside = screen_px_to_minimap_normalized(
        100.0,
        100.0,
        frame_width=1920,
        frame_height=1080,
        ui_scale=1.0,
        calibration=cal,
    )
    assert not outside.ok
    assert outside.status == "out_of_roi"


def test_crop_minimap_roi_and_synthetic_opencv_detection() -> None:
    cal = load_vision_calibration(CALIBRATION_PATH)
    markers = [
        SyntheticMarker(label="ally_icon", center_norm=(0.25, 0.30)),
        SyntheticMarker(label="ally_icon", center_norm=(0.45, 0.65)),
        SyntheticMarker(label="enemy_icon", center_norm=(0.70, 0.25)),
        SyntheticMarker(label="enemy_icon", center_norm=(0.80, 0.75)),
    ]
    frame = render_synthetic_minimap_frame(markers, calibration=cal)
    assert frame.shape == (1080, 1920, 3)

    roi_crop = crop_minimap_roi(frame, calibration=cal, ui_scale=1.0)
    assert roi_crop.shape == (280, 280, 3)

    with pytest.raises(CalibrationMismatchError, match="ui_scale_mismatch"):
        crop_minimap_roi(frame, calibration=cal, ui_scale=0.75)

    wrong_size_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    with pytest.raises(CalibrationMismatchError, match="resolution_mismatch"):
        crop_minimap_roi(wrong_size_frame, calibration=cal, ui_scale=1.0)

    detections, warnings = detect_synthetic_markers_opencv(
        frame,
        calibration=cal,
        ui_scale=1.0,
        capture_mode=CaptureMode.SYNTHETIC,
    )
    assert warnings == []
    assert len(detections) == 4
    allies = [d for d in detections if d.label == "ally_icon"]
    enemies = [d for d in detections if d.label == "enemy_icon"]
    assert len(allies) == 2
    assert len(enemies) == 2

    # Check normalized coordinates match rendered ground-truth within 0.01 (~2.8 px).
    expected_allies = sorted([m.center_norm for m in markers if m.label == "ally_icon"])
    actual_allies = sorted([d.center_norm for d in allies if d.center_norm is not None])
    for (ex, ey), (ax, ay) in zip(expected_allies, actual_allies, strict=True):
        assert ax == pytest.approx(ex, abs=0.01)
        assert ay == pytest.approx(ey, abs=0.01)

    # Observer replay mode must force enemy detections to OBSERVER_ONLY (ADR-001).
    obs_detections, _ = detect_synthetic_markers_opencv(
        frame,
        calibration=cal,
        ui_scale=1.0,
        capture_mode=CaptureMode.OBSERVER_REPLAY,
    )
    obs_enemies = [d for d in obs_detections if d.label == "enemy_icon"]
    assert len(obs_enemies) == 2
    assert all(d.visibility == Visibility.OBSERVER_ONLY for d in obs_enemies)


def test_fixture_vision_extractor_contract_and_guards() -> None:
    cal = load_vision_calibration(CALIBRATION_PATH)
    with (FIXTURES_DIR / "fixture_001_match.json").open("r", encoding="utf-8") as handle:
        match_raw = json.load(handle)

    scene_s01 = Scene.from_dict(match_raw["scenes"][0])
    video = VideoArtifact.from_dict(match_raw["video_artifact"])

    extractor = FixtureVisionExtractor(FIXTURES_DIR / "fixture_001_vision_sample.json", cal)
    res = extractor.extract(scene=scene_s01, video=video, sync=None)
    assert res.is_mock is True
    assert res.calibration_matched is True
    assert res.frame_count == 1
    assert len(res.detections_by_time_ms[1199500]) == 6
    assert len(res.evidence) == 3

    # Missing video returns graceful empty result with warning (API-only fallback path).
    res_no_video = extractor.extract(scene=scene_s01, video=None, sync=None)
    assert res_no_video.calibration_matched is False
    assert res_no_video.frame_count == 0
    assert any("video_missing" in w for w in res_no_video.warnings)

    # Observer replay forces enemy visibility to OBSERVER_ONLY even on mock fixture.
    observer_video = VideoArtifact(
        artifact_id=video.artifact_id,
        match_id=video.match_id,
        relative_path=video.relative_path,
        sha256=video.sha256,
        capture_mode=CaptureMode.OBSERVER_REPLAY,
        width=1920,
        height=1080,
        ui_scale=1.0,
    )
    res_obs = extractor.extract(scene=scene_s01, video=observer_video, sync=None)
    enemy_dets = [
        d for d in res_obs.detections_by_time_ms[1199500] if d.label == "enemy_icon"
    ]
    assert len(enemy_dets) == 4
    assert all(d.visibility == Visibility.OBSERVER_ONLY for d in enemy_dets)

    # Regression: vision Evidence (which aggregates enemy counts) must also be capped,
    # otherwise observer-only enemy information leaks into decision evidence.
    obs_evidence = {ev.evidence_id: ev for ev in res_obs.evidence}
    assert obs_evidence["ev_01"].visibility == Visibility.OBSERVER_ONLY
    ok, reason = check_decision_evidence_eligibility(
        obs_evidence["ev_01"], scene_s01.decision_ms, obs_evidence
    )
    assert (ok, reason) == (False, "disallowed_visibility:observer_only")
    assert any(w.startswith("visibility_capped:ev_01:") for w in res_obs.warnings)
    # Non-vision evidence (API events) is not affected by the capture mode.
    assert obs_evidence["ev_02"].visibility == Visibility.TEAM_VISIBLE

    # Unknown capture mode cannot verify visibility at all.
    unknown_video = VideoArtifact(
        artifact_id=video.artifact_id,
        match_id=video.match_id,
        relative_path=video.relative_path,
        sha256=video.sha256,
        capture_mode=CaptureMode.UNKNOWN,
        width=1920,
        height=1080,
        ui_scale=1.0,
    )
    res_unknown = extractor.extract(scene=scene_s01, video=unknown_video, sync=None)
    unknown_ev = {ev.evidence_id: ev for ev in res_unknown.evidence}
    assert unknown_ev["ev_01"].visibility == Visibility.UNKNOWN

    # Team-fog capture keeps the declared label.
    team_ev = {ev.evidence_id: ev for ev in res.evidence}
    assert team_ev["ev_01"].visibility == Visibility.TEAM_VISIBLE
