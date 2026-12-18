"""Explicit coordinate transformations and ROI cropping with calibration guards.

Per docs/CHRONOS_COACH_DESIGN.md Section 3.1 and docs/MVP_PLAN.md:
- Keep `world`, `minimap_normalized`, and `screen_px` strictly separate.
- Hold coordinate conversion whenever resolution or UI scale calibration does not match.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from chronos.schemas import CoordinateSpace, Location
from chronos.vision.config import MinimapCalibrationConfig


class CalibrationMismatchError(ValueError):
    """Raised when frame metadata does not match the active vision calibration."""


@dataclass(frozen=True)
class CoordinateConversionResult:
    location: Location | None
    status: str
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.location is not None and self.status == "ok"


def screen_px_to_minimap_normalized(
    x_px: float,
    y_px: float,
    *,
    frame_width: int,
    frame_height: int,
    ui_scale: float | None,
    calibration: MinimapCalibrationConfig,
    zone: str | None = None,
) -> CoordinateConversionResult:
    """Convert full-frame screen pixel coordinates into normalized minimap coordinates."""
    matched, reason = calibration.matches_frame(
        frame_width=frame_width,
        frame_height=frame_height,
        ui_scale=ui_scale,
    )
    if not matched:
        return CoordinateConversionResult(
            location=None,
            status="calibration_mismatch",
            reason=reason,
        )

    roi = calibration.minimap_roi
    if not (roi.x <= x_px <= roi.x2 and roi.y <= y_px <= roi.y2):
        return CoordinateConversionResult(
            location=None,
            status="out_of_roi",
            reason="point_outside_minimap_roi",
        )

    x_norm = (x_px - roi.x) / float(roi.width)
    y_norm = (y_px - roi.y) / float(roi.height)
    location = Location(
        space=CoordinateSpace.MINIMAP_NORMALIZED,
        x=round(x_norm, 6),
        y=round(y_norm, 6),
        zone=zone,
        calibration_id=calibration.calibration_id,
    )
    return CoordinateConversionResult(location=location, status="ok", reason=None)


def minimap_normalized_to_screen_px(
    x_norm: float,
    y_norm: float,
    *,
    calibration: MinimapCalibrationConfig,
    zone: str | None = None,
) -> CoordinateConversionResult:
    """Convert normalized [0, 1] minimap coordinates into full-frame pixel coordinates."""
    if not (0.0 <= x_norm <= 1.0 and 0.0 <= y_norm <= 1.0):
        return CoordinateConversionResult(
            location=None,
            status="out_of_range",
            reason="normalized_coords_outside_unit_square",
        )

    roi = calibration.minimap_roi
    x_px = roi.x + x_norm * float(roi.width)
    y_px = roi.y + y_norm * float(roi.height)
    location = Location(
        space=CoordinateSpace.SCREEN_PX,
        x=round(x_px, 3),
        y=round(y_px, 3),
        zone=zone,
        calibration_id=calibration.calibration_id,
    )
    return CoordinateConversionResult(location=location, status="ok", reason=None)


def crop_minimap_roi(
    frame: np.ndarray,
    *,
    calibration: MinimapCalibrationConfig,
    ui_scale: float | None,
) -> np.ndarray:
    """Crop the calibrated minimap ROI after validating frame dimensions and UI scale."""
    if frame.ndim not in (2, 3):
        raise CalibrationMismatchError(f"expected 2D/3D image array, got shape {frame.shape}")
    height, width = int(frame.shape[0]), int(frame.shape[1])
    matched, reason = calibration.matches_frame(
        frame_width=width,
        frame_height=height,
        ui_scale=ui_scale,
    )
    if not matched:
        raise CalibrationMismatchError(reason or "calibration_mismatch")

    roi = calibration.minimap_roi
    return frame[roi.y : roi.y2, roi.x : roi.x2].copy()
