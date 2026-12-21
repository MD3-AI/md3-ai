"""Synthetic abstract minimap generator, OpenCV baseline detector, and fixture extractor.

All generated images use pure geometric primitives (grid + solid circles) with zero
Riot/game assets. This module validates ROI cropping, coordinate conversions,
visibility handling, and VisionExtractor contracts offline.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from chronos.paths import project_path
from chronos.schemas import (
    CaptureMode,
    ConfidenceLevel,
    Evidence,
    EvidenceType,
    Scene,
    SyncMap,
    VideoArtifact,
    Visibility,
    VisionDetection,
    VisionResult,
    cap_vision_evidence_visibility,
    default_visibility_for_capture_mode,
)
from chronos.vision.config import MinimapCalibrationConfig
from chronos.vision.coordinates import (
    CalibrationMismatchError,
    crop_minimap_roi,
    minimap_normalized_to_screen_px,
    screen_px_to_minimap_normalized,
)

# BGR colors used strictly for self-authored abstract synthetic circles.
ALLY_BGR = (230, 140, 20)
ENEMY_BGR = (30, 40, 230)


@dataclass(frozen=True)
class SyntheticMarker:
    label: str  # "ally_icon" or "enemy_icon"
    center_norm: tuple[float, float]
    radius_px: int = 8


def render_synthetic_minimap_frame(
    markers: list[SyntheticMarker],
    *,
    calibration: MinimapCalibrationConfig,
) -> np.ndarray:
    """Render a deterministic abstract BGR frame containing a synthetic minimap ROI."""
    frame = np.full(
        (calibration.frame_height, calibration.frame_width, 3),
        fill_value=18,
        dtype=np.uint8,
    )
    roi = calibration.minimap_roi

    # Draw neutral dark-green abstract map canvas and grid inside ROI.
    cv2.rectangle(frame, (roi.x, roi.y), (roi.x2 - 1, roi.y2 - 1), (28, 42, 32), thickness=-1)
    for frac in (0.25, 0.5, 0.75):
        gx = roi.x + int(round(roi.width * frac))
        gy = roi.y + int(round(roi.height * frac))
        cv2.line(frame, (gx, roi.y), (gx, roi.y2 - 1), (45, 58, 48), thickness=1)
        cv2.line(frame, (roi.x, gy), (roi.x2 - 1, gy), (45, 58, 48), thickness=1)

    for marker in markers:
        px_res = minimap_normalized_to_screen_px(
            marker.center_norm[0],
            marker.center_norm[1],
            calibration=calibration,
        )
        if not px_res.ok or px_res.location is None or px_res.location.x is None or px_res.location.y is None:
            raise ValueError(f"invalid synthetic marker coordinate: {marker.center_norm}")
        cx = int(round(px_res.location.x))
        cy = int(round(px_res.location.y))
        color = ALLY_BGR if marker.label == "ally_icon" else ENEMY_BGR
        cv2.circle(frame, (cx, cy), marker.radius_px, color, thickness=-1)

    return frame


def detect_synthetic_markers_opencv(
    frame: np.ndarray,
    *,
    calibration: MinimapCalibrationConfig,
    ui_scale: float | None,
    capture_mode: CaptureMode = CaptureMode.SYNTHETIC,
    min_area_px: int = 30,
) -> tuple[list[VisionDetection], list[str]]:
    """Detect abstract blue ally / red enemy circles inside the minimap ROI using OpenCV.

    NOTE: This is an offline Week 1 baseline for self-authored abstract synthetic
    frames only; it is NOT validated on real League of Legends recordings.
    """
    warnings: list[str] = []
    try:
        roi_img = crop_minimap_roi(frame, calibration=calibration, ui_scale=ui_scale)
    except CalibrationMismatchError as exc:
        warnings.append(f"calibration_hold:{exc}")
        return [], warnings

    hsv = cv2.cvtColor(roi_img, cv2.COLOR_BGR2HSV)
    # Blue range for ally_icon, red range (two HSV hue wraps) for enemy_icon.
    blue_mask = cv2.inRange(hsv, np.array([95, 120, 120]), np.array([130, 255, 255]))
    red_mask_1 = cv2.inRange(hsv, np.array([0, 120, 120]), np.array([12, 255, 255]))
    red_mask_2 = cv2.inRange(hsv, np.array([168, 120, 120]), np.array([179, 255, 255]))
    red_mask = cv2.bitwise_or(red_mask_1, red_mask_2)

    roi = calibration.minimap_roi
    height, width = int(frame.shape[0]), int(frame.shape[1])
    detections: list[VisionDetection] = []

    for label, mask, is_enemy in (
        ("ally_icon", blue_mask, False),
        ("enemy_icon", red_mask, True),
    ):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < min_area_px:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            # 탐지 점수: "찾은 모양이 원과 얼마나 비슷한가" (0~1).
            #   찾은 영역 넓이 ÷ 그 영역을 감싸는 가장 작은 원의 넓이.
            #   완전한 원이면 1에 가깝고, 찌그러지거나 겹치면 작아진다.
            # 주의: 실제로 맞을 확률이 아니다. 검증된 확률처럼 해석하면 안 된다.
            #       예전에는 1.0으로 고정돼 있어서 아무 정보가 없었다.
            (_, _), enclosing_r = cv2.minEnclosingCircle(contour)
            enclosing_area = float(np.pi * enclosing_r * enclosing_r)
            shape_score = min(1.0, area / enclosing_area) if enclosing_area > 0 else 0.0
            moments = cv2.moments(contour)
            if moments["m00"] <= 0:
                continue
            local_cx = moments["m10"] / moments["m00"]
            local_cy = moments["m01"] / moments["m00"]
            full_cx = roi.x + local_cx
            full_cy = roi.y + local_cy
            conv = screen_px_to_minimap_normalized(
                full_cx,
                full_cy,
                frame_width=width,
                frame_height=height,
                ui_scale=ui_scale,
                calibration=calibration,
            )
            center_norm = (
                (conv.location.x, conv.location.y)
                if conv.ok and conv.location and conv.location.x is not None and conv.location.y is not None
                else None
            )
            visibility = (
                Visibility.TEAM_VISIBLE
                if capture_mode == CaptureMode.SYNTHETIC
                else default_visibility_for_capture_mode(capture_mode, is_enemy=is_enemy)
            )
            detections.append(
                VisionDetection(
                    label=label,
                    confidence=round(shape_score, 3),
                    bbox_px=(
                        float(roi.x + x),
                        float(roi.y + y),
                        float(roi.x + x + w),
                        float(roi.y + y + h),
                    ),
                    center_px=(round(full_cx, 2), round(full_cy, 2)),
                    center_norm=center_norm,
                    visibility=visibility,
                )
            )

    detections.sort(key=lambda d: (d.label, d.center_px[0], d.center_px[1]))
    return detections, warnings


class FixtureVisionExtractor:
    """Mock/fixture VisionExtractor that loads pre-authored synthetic observations."""

    def __init__(
        self,
        fixture_path: str | Path,
        calibration: MinimapCalibrationConfig,
    ) -> None:
        self._fixture_path = project_path(fixture_path)
        self._calibration = calibration
        with self._fixture_path.open("r", encoding="utf-8") as handle:
            self._data: dict[str, Any] = json.load(handle)

    def extract(
        self,
        scene: Scene,
        video: VideoArtifact | None,
        sync: SyncMap | None,
    ) -> VisionResult:
        warnings: list[str] = []
        if video is None:
            warnings.append("video_missing:vision_skipped")
            return VisionResult(
                scene_id=scene.scene_id,
                artifact_id=None,
                capture_mode=CaptureMode.UNKNOWN,
                calibration_id=self._calibration.calibration_id,
                calibration_matched=False,
                frame_count=0,
                detections_by_time_ms={},
                evidence=[],
                warnings=warnings,
                is_mock=True,
            )

        matched, mismatch_reason = self._calibration.matches_frame(
            frame_width=video.width or 0,
            frame_height=video.height or 0,
            ui_scale=video.ui_scale,
        )
        if not matched:
            warnings.append(f"calibration_hold:{mismatch_reason}")
            return VisionResult(
                scene_id=scene.scene_id,
                artifact_id=video.artifact_id,
                capture_mode=video.capture_mode,
                calibration_id=self._calibration.calibration_id,
                calibration_matched=False,
                frame_count=0,
                detections_by_time_ms={},
                evidence=[],
                warnings=warnings,
                is_mock=True,
            )

        scene_entries = self._data.get("scenes", {})
        scene_payload = scene_entries.get(scene.scene_id)
        if scene_payload is None:
            warnings.append(f"fixture_scene_not_found:{scene.scene_id}")
            return VisionResult(
                scene_id=scene.scene_id,
                artifact_id=video.artifact_id,
                capture_mode=video.capture_mode,
                calibration_id=self._calibration.calibration_id,
                calibration_matched=True,
                frame_count=0,
                detections_by_time_ms={},
                evidence=[],
                warnings=warnings,
                is_mock=True,
            )

        detections_by_time: dict[int, list[VisionDetection]] = {}
        for ts_str, det_list in scene_payload.get("detections_by_time_ms", {}).items():
            ts = int(ts_str)
            parsed: list[VisionDetection] = []
            for item in det_list:
                is_enemy = item["label"] == "enemy_icon"
                raw_vis = item.get("visibility")
                if video.capture_mode == CaptureMode.OBSERVER_REPLAY and is_enemy:
                    visibility = Visibility.OBSERVER_ONLY
                elif raw_vis is not None:
                    visibility = Visibility(raw_vis)
                else:
                    visibility = default_visibility_for_capture_mode(
                        video.capture_mode, is_enemy=is_enemy
                    )
                parsed.append(
                    VisionDetection(
                        label=item["label"],
                        confidence=float(item["confidence"]),
                        bbox_px=tuple(float(v) for v in item["bbox_px"]),
                        center_px=tuple(float(v) for v in item["center_px"]),
                        center_norm=(
                            tuple(float(v) for v in item["center_norm"])
                            if item.get("center_norm") is not None
                            else None
                        ),
                        track_id=item.get("track_id"),
                        participant_id=item.get("participant_id"),
                        visibility=visibility,
                    )
                )
            detections_by_time[ts] = parsed

        evidence_items: list[Evidence] = []
        for ev in scene_payload.get("evidence", []):
            ev_type = EvidenceType(ev["type"])
            visibility = Visibility(ev["visibility"])
            if ev_type == EvidenceType.VISION_OBSERVATION:
                # 영상에서 나온 근거만 해당. (API 이벤트 근거는 영상과 상관없으니 그대로 둔다.)
                # fixture에 "팀이 봤음"이라고 적혀 있어도, 관전 모드 영상이면 믿지 않고
                # "관전자만 봄"으로 내린다. 그래야 대안 판단 근거에서 자동으로 빠진다.
                # 위 탐지 박스(detections)에도 같은 처리를 하는데, 예전엔 여기 근거에는
                # 빠져 있어서 적 정보가 판단 근거로 새어 들어갔다.
                capped = cap_vision_evidence_visibility(visibility, video.capture_mode)
                if capped != visibility:
                    warnings.append(
                        f"visibility_capped:{ev['evidence_id']}:"
                        f"{visibility.value}->{capped.value}"
                    )
                visibility = capped
            evidence_items.append(
                Evidence(
                    evidence_id=ev["evidence_id"],
                    match_id=scene.match_id,
                    scene_id=scene.scene_id,
                    type=ev_type,
                    source=dict(ev["source"]),
                    observed_at_ms=int(ev["observed_at_ms"]),
                    available_at_ms=int(ev["available_at_ms"]),
                    visibility=visibility,
                    quality=ConfidenceLevel(ev["quality"]),
                    payload=dict(ev["payload"]),
                    parent_evidence_ids=list(ev.get("parent_evidence_ids", [])),
                )
            )

        if sync is None:
            warnings.append("sync_map_missing:using_fixture_timestamps")

        return VisionResult(
            scene_id=scene.scene_id,
            artifact_id=video.artifact_id,
            capture_mode=video.capture_mode,
            calibration_id=self._calibration.calibration_id,
            calibration_matched=True,
            frame_count=len(detections_by_time),
            detections_by_time_ms=detections_by_time,
            evidence=evidence_items,
            warnings=warnings,
            is_mock=True,
        )
