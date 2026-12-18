"""Vision calibration, coordinate conversion, interfaces, and synthetic baseline."""

from chronos.vision.config import (
    MinimapCalibrationConfig,
    MinimapROI,
    VisionConfigError,
    load_vision_calibration,
)
from chronos.vision.coordinates import (
    CalibrationMismatchError,
    CoordinateConversionResult,
    crop_minimap_roi,
    minimap_normalized_to_screen_px,
    screen_px_to_minimap_normalized,
)
from chronos.vision.interfaces import VisionExtractor
from chronos.vision.synthetic import (
    FixtureVisionExtractor,
    SyntheticMarker,
    detect_synthetic_markers_opencv,
    render_synthetic_minimap_frame,
)

__all__ = [
    "CalibrationMismatchError",
    "CoordinateConversionResult",
    "FixtureVisionExtractor",
    "MinimapCalibrationConfig",
    "MinimapROI",
    "SyntheticMarker",
    "VisionConfigError",
    "VisionExtractor",
    "crop_minimap_roi",
    "detect_synthetic_markers_opencv",
    "load_vision_calibration",
    "minimap_normalized_to_screen_px",
    "render_synthetic_minimap_frame",
    "screen_px_to_minimap_normalized",
]
