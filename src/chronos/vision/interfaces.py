"""Typed interface for swappable vision extractors (Role A)."""

from __future__ import annotations

from typing import Protocol

from chronos.schemas import Scene, SyncMap, VideoArtifact, VisionResult


class VisionExtractor(Protocol):
    """Contract shared by fixture mocks, OpenCV baselines, and learned detectors."""

    def extract(
        self,
        scene: Scene,
        video: VideoArtifact | None,
        sync: SyncMap | None,
    ) -> VisionResult:
        """Extract vision detections and provenance-tracked Evidence for a scene."""
        ...
