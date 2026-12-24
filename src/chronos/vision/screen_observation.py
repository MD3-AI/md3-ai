"""판단 시점 직전 본 화면에서 나·아군·적 체력바 수를 관측한다.

- 판단 시점 이후 프레임은 읽어도 쓰지 않는다. 시각 연결 오차만큼 더 앞에서 멈춘다.
- 숫자는 "화면에 보인" 수다. 화면 밖이나 시야 밖 챔피언은 모르므로 전체 인원이 아니다.
- 한 프레임의 오검출에 흔들리지 않게 여러 프레임의 가운데 값(짝수면 작은 쪽)을 쓴다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from statistics import median_low

import cv2
import numpy as np

from chronos.preprocessing.synchronizer import SyncResult
from chronos.schemas import (
    CaptureMode,
    ConfidenceLevel,
    Evidence,
    EvidenceType,
    Scene,
    SyncStatus,
    VideoStatus,
    Visibility,
    VisionDetection,
    VisionResult,
)
from chronos.vision.yolo_health_bars import ScreenBarDetector

WINDOW_MS = 2_000  # 판단 전 이만큼을 본다
STEP_MS = 400
MIN_FRAMES = 3
SEEK_MARGIN_MS = 1_000

SCREEN_COUNTS = ("screen_ally_count", "screen_enemy_count")


def read_past_frames(
    video: Path, times_ms: Sequence[int]
) -> Iterator[tuple[int, np.ndarray]]:
    """요청 시각마다 그때 떠 있던 화면. 실제 프레임 시각은 요청 시각을 넘지 않는다.

    녹화 영상은 프레임 간격이 일정하지 않아 프레임 번호 대신 기록된 시각을 읽는다.
    """
    cap = cv2.VideoCapture(str(video))
    try:
        if not times_ms or not cap.isOpened():
            return
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0, times_ms[0] - SEEK_MARGIN_MS))
        shown: tuple[float, np.ndarray] | None = None
        pending = list(times_ms)
        while pending:
            ok, frame = cap.read()
            t = float(cap.get(cv2.CAP_PROP_POS_MSEC))
            while pending and (not ok or t > pending[0]):
                due = pending.pop(0)
                # 영상이 끝났거나 오래 멈춘 화면은 그 시각의 관측으로 보지 않는다
                if shown and due - shown[0] <= STEP_MS:
                    yield due, shown[1]
            if not ok:
                return
            shown = (t, frame)
    finally:
        cap.release()


def observe_screen(
    scene: Scene,
    sync: SyncResult,
    detector: ScreenBarDetector,
    artifact_id: str,
    video: Path,
    *,
    frames: Iterable[tuple[int, np.ndarray]] | None = None,
) -> VisionResult:
    """장면 하나의 화면 관측. 쓸 수 없는 영상이면 이유를 남기고 빈 결과를 준다."""

    def result(warnings, detections=None, evidence=()):
        return VisionResult(
            scene_id=scene.scene_id,
            artifact_id=artifact_id,
            capture_mode=CaptureMode.POV_RECORDING,
            calibration_id=None,
            calibration_matched=True,
            frame_count=len(detections or {}),
            detections_by_time_ms=detections or {},
            evidence=list(evidence),
            warnings=warnings,
        )

    if scene.video_status is not VideoStatus.AVAILABLE:
        return result(["video_missing"])
    if scene.sync_status is not SyncStatus.ALIGNED:
        return result(["video_time_unverified"])

    margin = math.ceil(sync.max_error_ms or 0)
    last = scene.decision_ms - margin
    game_times = [
        t for t in range(last - WINDOW_MS, last + 1, STEP_MS) if sync.video_ms(t)
    ]
    by_video = {sync.video_ms(t): t for t in game_times}
    if frames is None:
        frames = read_past_frames(video, sorted(by_video))

    detections: dict[int, list[VisionDetection]] = {}
    evidence: list[Evidence] = []
    base = {
        "match_id": scene.match_id,
        "scene_id": scene.scene_id,
        "visibility": Visibility.PLAYER_VISIBLE,
    }
    for video_ms, image in frames:
        game_ms = by_video[video_ms]
        bars = detector.detect(image)
        detections[game_ms] = [
            VisionDetection(
                label=f"{b.side}_hp_bar",
                confidence=b.confidence,
                bbox_px=b.box,
                center_px=((b.box[0] + b.box[2]) / 2, (b.box[1] + b.box[3]) / 2),
                visibility=Visibility.PLAYER_VISIBLE,
            )
            for b in bars
        ]
        sides = [b.side for b in bars]
        evidence.append(
            Evidence(
                evidence_id=f"{scene.scene_id}:screen:{game_ms}",
                type=EvidenceType.VISION_OBSERVATION,
                source={
                    "artifact_id": artifact_id,
                    "video_time_ms": video_ms,
                    "detector": detector.name,
                },
                observed_at_ms=game_ms,
                available_at_ms=game_ms,
                quality=ConfidenceLevel.MEDIUM,
                payload={
                    "self_on_screen": "self" in sides,
                    "frame_ally_count": sides.count("ally"),
                    "frame_enemy_count": sides.count("enemy"),
                },
                **base,
            )
        )
    if len(evidence) < MIN_FRAMES:
        return result([f"frames_below_{MIN_FRAMES}"], detections, evidence)

    seen = [ev.payload for ev in evidence]
    if sum(p["self_on_screen"] for p in seen) * 2 <= len(seen):
        # 카메라가 다른 곳을 보고 있으면 화면 속 인원은 내 주변이 아니다
        return result(["self_not_on_screen"], detections, evidence)
    counts = {
        # 본인 포함
        "screen_ally_count": 1 + median_low(p["frame_ally_count"] for p in seen),
        "screen_enemy_count": median_low(p["frame_enemy_count"] for p in seen),
    }
    evidence.append(
        Evidence(
            evidence_id=f"{scene.scene_id}:screen:summary",
            type=EvidenceType.DERIVED_FEATURE,
            source={"artifact_id": artifact_id, "method": "median_low"},
            observed_at_ms=evidence[-1].observed_at_ms,
            available_at_ms=evidence[-1].available_at_ms,
            # 다른 경기에서 검증하기 전이라 낮게 둔다
            quality=ConfidenceLevel.LOW,
            payload=counts,
            parent_evidence_ids=[ev.evidence_id for ev in evidence],
            **base,
        )
    )
    return result([], detections, evidence)
