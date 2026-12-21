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
from chronos.vision.frames import (
    ExtractedFrame,
    FrameReadError,
    VideoProbe,
    iter_frames_at,
    probe_video,
    read_frames_at,
    uniform_times_ms,
    window_times_ms,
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
    "ExtractedFrame",
    "FixtureVisionExtractor",
    "FrameReadError",
    "MinimapCalibrationConfig",
    "MinimapROI",
    "SyntheticMarker",
    "VideoProbe",
    "VisionConfigError",
    "VisionExtractor",
    "crop_minimap_roi",
    "detect_synthetic_markers_opencv",
    "iter_frames_at",
    "load_vision_calibration",
    "minimap_normalized_to_screen_px",
    "probe_video",
    "read_frames_at",
    "render_synthetic_minimap_frame",
    "screen_px_to_minimap_normalized",
    "uniform_times_ms",
    "window_times_ms",
]
