"""영상에서 원하는 시각의 프레임(정지 화면)을 꺼내는 도구 (Role A).

쉽게 말하면: "영상 600초 지점 화면 한 장 줘" 를 처리하는 모듈이다.

지키는 규칙
- 시간은 항상 영상 기준 밀리초(`video_time_ms`)로 받는다. 게임 시계(`game_time_ms`)를
  영상 시각으로 바꾸는 일(동기화)은 B 담당 preprocessing 의 SyncMap 이 한다. 여기서 섞지 않는다.
- 못 꺼낸 프레임은 예외로 멈추지 않고 `status` 로 표시한다 (설계서의 누락 값 유지 원칙).
  예: 영상 길이를 넘는 시각 → "out_of_range", 디코딩 실패 → "missing_frame".
- 요청한 시각과 실제로 꺼낸 프레임 시각은 다를 수 있다 (프레임 간격 때문).
  그래서 둘 다 기록한다. 30fps 영상이면 차이는 최대 약 17ms 다.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# 프레임 상태 값
FRAME_OK = "ok"
FRAME_OUT_OF_RANGE = "out_of_range"  # 영상 길이 밖(음수 포함)의 시각을 요청함
FRAME_MISSING = "missing_frame"  # 범위 안인데 디코딩에 실패함


class FrameReadError(RuntimeError):
    """영상 파일 자체를 열 수 없을 때만 쓰는 예외 (개별 프레임 실패는 status 로 표시)."""


@dataclass(frozen=True)
class VideoProbe:
    """영상 기본 정보. 녹화 설정이 보정값(해상도 등)과 맞는지 볼 때 쓴다."""

    width: int
    height: int
    fps: float
    frame_count: int
    duration_ms: int


@dataclass(frozen=True)
class ExtractedFrame:
    """꺼낸 프레임 한 장과 그 출처 정보."""

    requested_video_time_ms: int  # 요청한 영상 시각
    video_time_ms: int | None  # 실제로 꺼낸 프레임의 영상 시각 (못 꺼내면 None)
    frame_index: int | None  # 몇 번째 프레임인지 (0부터)
    status: str  # FRAME_OK / FRAME_OUT_OF_RANGE / FRAME_MISSING
    image: np.ndarray | None  # BGR 이미지 (못 꺼내면 None)

    @property
    def ok(self) -> bool:
        return self.status == FRAME_OK


def _open(path: str | Path) -> cv2.VideoCapture:
    """영상을 연다. 파일이 없거나 코덱을 못 읽으면 FrameReadError."""
    p = Path(path)
    if not p.is_file():
        raise FrameReadError(f"video_not_found:{p.name}")
    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        cap.release()
        raise FrameReadError(f"video_open_failed:{p.name}")
    return cap


def _probe_cap(cap: cv2.VideoCapture) -> VideoProbe:
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if fps <= 0 or count <= 0:
        # fps 나 길이를 모르면 시각 → 프레임 번호 계산을 할 수 없다
        raise FrameReadError(f"video_metadata_missing:fps={fps},frames={count}")
    return VideoProbe(
        width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
        height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        fps=fps,
        frame_count=count,
        duration_ms=round(count * 1000 / fps),
    )


def probe_video(path: str | Path) -> VideoProbe:
    """영상 해상도·fps·길이를 읽는다."""
    cap = _open(path)
    try:
        return _probe_cap(cap)
    finally:
        cap.release()


def time_to_frame_index(video_time_ms: int, fps: float) -> int:
    """영상 시각(ms) → 그 시각에 화면에 떠 있는 프레임 번호.

    프레임 k 는 k/fps 초부터 다음 프레임 전까지 보인다. 그래서 내림(floor)한다.
    예: 30fps 에서 1010ms → 30.3 → 30번 프레임 (1000ms 에 시작한 프레임).
    부동소수 오차로 정확히 경계인 값이 한 칸 내려가지 않게 아주 작은 값을 더한다.
    """
    return int(np.floor(video_time_ms * fps / 1000 + 1e-6))


def frame_index_to_time_ms(frame_index: int, fps: float) -> int:
    """프레임 번호 → 그 프레임이 시작되는 영상 시각(ms)."""
    return round(frame_index * 1000 / fps)


def iter_frames_at(
    path: str | Path, times_ms: Iterable[int]
) -> Iterator[ExtractedFrame]:
    """요청한 영상 시각마다 프레임을 하나씩 돌려준다 (요청 순서 그대로).

    메모리를 아끼려고 한 장씩 내보낸다. 시각 수백 개 정도를 가정한 단순 구현으로,
    시각마다 해당 프레임으로 이동(seek)한다.
    """
    cap = _open(path)
    try:
        probe = _probe_cap(cap)
        for t in times_ms:
            t = int(t)
            idx = time_to_frame_index(t, probe.fps)
            if t < 0 or idx >= probe.frame_count:
                yield ExtractedFrame(t, None, None, FRAME_OUT_OF_RANGE, None)
                continue
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, image = cap.read()
            if not ok or image is None:
                yield ExtractedFrame(t, None, idx, FRAME_MISSING, None)
                continue
            yield ExtractedFrame(
                t, frame_index_to_time_ms(idx, probe.fps), idx, FRAME_OK, image
            )
    finally:
        cap.release()


def read_frames_at(path: str | Path, times_ms: Iterable[int]) -> list[ExtractedFrame]:
    """iter_frames_at 의 결과를 리스트로 받는다 (적은 수의 프레임용)."""
    return list(iter_frames_at(path, times_ms))


# ── 어떤 시각들을 뽑을지 정하는 도우미 ──


def uniform_times_ms(start_ms: int, end_ms: int, step_ms: int) -> list[int]:
    """start 부터 end 까지(end 포함) step 간격 시각 목록. 예: 0, 1000, 2000 ..."""
    if step_ms <= 0:
        raise ValueError("step_ms must be positive")
    if end_ms < start_ms:
        raise ValueError("end_ms must be >= start_ms")
    return list(range(start_ms, end_ms + 1, step_ms))


def window_times_ms(
    center_ms: int, *, before_ms: int, after_ms: int, step_ms: int
) -> list[int]:
    """어떤 순간(예: 교전 시작) 앞뒤 구간의 시각 목록. 0 미만은 뺀다.

    예: center=10000, before=5000, after=4000, step=1000 → 5000 ~ 14000 (10장)
    """
    if before_ms < 0 or after_ms < 0:
        raise ValueError("before_ms and after_ms must be >= 0")
    start = max(0, center_ms - before_ms)
    return uniform_times_ms(start, center_ms + after_ms, step_ms)
