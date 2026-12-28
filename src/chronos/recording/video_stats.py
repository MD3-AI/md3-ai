"""녹화 파일의 실제 길이·프레임 수·실효 fps (Role A).

게임 자체 녹화(리플레이 webm)는 머리글에 30fps 라고 적지만 실제로는 프레임 간격이 일정하지
않다 (2026-12-24 실측: 3분에 3818장 ≈ 21fps, 간격 34~80ms, 최대 746ms). 세션에는 머리글 값이
아니라 이 실측값을 적는다. ffprobe 가 있으면 패킷 시각만 읽어 빠르고, 없으면 OpenCV 로
순서대로 읽는다(느림).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from chronos.recording.ffmpeg_capture import find_ffmpeg


@dataclass(frozen=True)
class VideoStats:
    frames: int
    duration_ms: int  # 첫 프레임 ~ 마지막 프레임 + 보통 간격
    effective_fps: float
    max_gap_ms: int  # 가장 긴 프레임 간격 (화면이 멈춰 보이는 최대 시간)
    source: str  # ffprobe / opencv

    def to_video_fields(self) -> dict:
        return {
            "frames": self.frames,
            "duration_ms": self.duration_ms,
            "effective_fps": self.effective_fps,
        }


def stats_from_times(times_ms: list[float], source: str) -> VideoStats | None:
    ts = sorted(times_ms)
    if len(ts) < 2:
        return None
    gaps = [b - a for a, b in pairwise(ts)]
    gaps_sorted = sorted(gaps)
    typical = gaps_sorted[len(gaps_sorted) // 2]
    dur = ts[-1] - ts[0] + typical
    return VideoStats(
        frames=len(ts),
        duration_ms=round(dur),
        effective_fps=round(len(ts) / (dur / 1000), 2),
        max_gap_ms=round(max(gaps)),
        source=source,
    )


def _ffprobe() -> str | None:
    ff = find_ffmpeg()
    if ff:
        p = Path(ff)
        for name in ("ffprobe.exe", "ffprobe"):
            if (p.parent / name).is_file():
                return str(p.parent / name)
    return shutil.which("ffprobe")


def _times_ffprobe(video: Path, probe: str) -> list[float] | None:
    try:
        out = subprocess.run(
            [probe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "packet=pts_time", "-of", "json", str(video)],
            capture_output=True, text=True, timeout=300, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # 창 없는 관제에서 검은 창 안 띄움
        ).stdout  # fmt: skip
        pk = json.loads(out).get("packets", [])
        return [float(p["pts_time"]) * 1000 for p in pk if "pts_time" in p]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _times_opencv(video: Path) -> list[float]:
    import cv2

    cap = cv2.VideoCapture(str(video))
    ts: list[float] = []
    try:
        while cap.grab():
            ts.append(float(cap.get(cv2.CAP_PROP_POS_MSEC)))
    finally:
        cap.release()
    return ts


def measure(video: Path) -> VideoStats | None:
    probe = _ffprobe()
    if probe:
        ts = _times_ffprobe(video, probe)
        if ts:
            return stats_from_times(ts, "ffprobe")
    return stats_from_times(_times_opencv(video), "opencv")
