"""Vision ROI and calibration configuration loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from chronos.paths import project_path


class VisionConfigError(ValueError):
    """Raised when a vision calibration configuration is invalid."""


@dataclass(frozen=True)
class MinimapROI:
    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.x < 0 or self.y < 0 or self.width <= 0 or self.height <= 0:
            raise VisionConfigError(
                f"invalid minimap ROI bounds: x={self.x}, y={self.y}, "
                f"width={self.width}, height={self.height}"
            )

    @property
    def x2(self) -> int:
        return self.x + self.width

    @property
    def y2(self) -> int:
        return self.y + self.height


@dataclass(frozen=True)
class MinimapCalibrationConfig:
    calibration_id: str
    frame_width: int
    frame_height: int
    ui_scale: float
    ui_scale_tolerance: float
    origin: str
    x_axis: str
    y_axis: str
    minimap_roi: MinimapROI
    world_mapping_verified: bool = False

    def __post_init__(self) -> None:
        if not self.calibration_id.strip():
            raise VisionConfigError("calibration_id must be non-empty")
        if self.frame_width <= 0 or self.frame_height <= 0:
            raise VisionConfigError("frame_width and frame_height must be positive")
        if self.ui_scale <= 0 or self.ui_scale_tolerance < 0:
            raise VisionConfigError("ui_scale must be > 0 and tolerance >= 0")
        if self.origin != "top_left" or self.x_axis != "right" or self.y_axis != "down":
            raise VisionConfigError(
                "unsupported coordinate axis convention; expected top_left/right/down"
            )
        if self.minimap_roi.x2 > self.frame_width or self.minimap_roi.y2 > self.frame_height:
            raise VisionConfigError("minimap_roi exceeds configured frame dimensions")

    def matches_frame(
        self,
        *,
        frame_width: int,
        frame_height: int,
        ui_scale: float | None,
    ) -> tuple[bool, str | None]:
        """Verify whether a frame's resolution and UI scale match this calibration."""
        if frame_width != self.frame_width or frame_height != self.frame_height:
            return (
                False,
                (f"resolution_mismatch:expected_{self.frame_width}x{self.frame_height}"
                f"_got_{frame_width}x{frame_height}"),
            )
        if ui_scale is None:
            return False, "missing_ui_scale"
        if abs(ui_scale - self.ui_scale) > self.ui_scale_tolerance:
            return (
                False,
                f"ui_scale_mismatch:expected_{self.ui_scale}_got_{ui_scale}",
            )
        return True, None


def load_vision_calibration(path: str | Path) -> MinimapCalibrationConfig:
    """Load and validate a YAML vision calibration config."""
    config_path = project_path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        raw: dict[str, Any] = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise VisionConfigError(f"calibration file {config_path} must contain a mapping")
    roi_raw = raw.get("minimap_roi")
    if not isinstance(roi_raw, dict):
        raise VisionConfigError("minimap_roi mapping is required")
    roi = MinimapROI(
        x=int(roi_raw["x"]),
        y=int(roi_raw["y"]),
        width=int(roi_raw["width"]),
        height=int(roi_raw["height"]),
    )
    return MinimapCalibrationConfig(
        calibration_id=str(raw["calibration_id"]),
        frame_width=int(raw["frame_width"]),
        frame_height=int(raw["frame_height"]),
        ui_scale=float(raw["ui_scale"]),
        ui_scale_tolerance=float(raw.get("ui_scale_tolerance", 0.01)),
        origin=str(raw["origin"]),
        x_axis=str(raw["x_axis"]),
        y_axis=str(raw["y_axis"]),
        minimap_roi=roi,
        world_mapping_verified=bool(raw.get("world_mapping_verified", False)),
    )
