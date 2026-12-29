"""첫 화면 배경 영상 만들기. 본인 시점 녹화에서 교전 순간을 잘라 이어 붙인다.

채팅·킬 알림·미니맵 자리는 잘라내고, 체력바 위 닉네임은 체력바 모델로 찾아 흐린다.
모델이 놓친 닉네임은 남을 수 있으므로 결과도 공유·배포하지 않는다 (artifacts 에만 저장).

    python scripts/make_home_video.py <녹화 폴더> --me 로크 --weights hp_bars.onnx
"""

import argparse
import subprocess
from pathlib import Path

import cv2
import numpy as np

from chronos.paths import artifact_root
from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.highlights import find_highlights, pick_top, read_moments
from chronos.recording.timeline import SessionTimeline
from chronos.vision.onnx_health_bars import OnnxScreenBarDetector

CROP = (0.18, 0.055, 0.82, 0.60)  # 남길 자리 (왼쪽, 위, 오른쪽, 아래 화면 비율)
BEFORE_MS, AFTER_MS = 3000, 1500  # 첫 킬 앞뒤로 담을 길이
KEEP_FRAMES = 5  # 한두 프레임 놓쳐도 앞뒤에서 찾은 자리를 함께 흐린다
FADE_FRAMES = 8


def name_box(box, width: int, height: int) -> tuple[int, int, int, int]:
    """체력바 틀 → 바로 위 닉네임 자리. 긴 이름까지 덮도록 좌우를 넓힌다."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return (
        max(0, round(x1 - w * 0.35)),
        max(0, round(y1 - h * 1.7)),
        min(width, round(x2 + w * 0.35)),
        min(height, round(y1 + h * 0.1)),
    )


def hide_names(frame: np.ndarray, boxes) -> None:
    for x1, y1, x2, y2 in boxes:
        if x2 > x1 and y2 > y1:
            part = frame[y1:y2, x1:x2]
            frame[y1:y2, x1:x2] = cv2.GaussianBlur(part, (0, 0), 11)


def read_clip(video: Path, start_ms: float, length_ms: float) -> tuple[list, float]:
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0, start_ms))
    frames = []
    for _ in range(round(length_ms / 1000 * fps)):
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    return frames, fps


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("session", type=Path, help="본인 시점 녹화 폴더")
    p.add_argument("--me", required=True, help="본인 챔피언 이름")
    p.add_argument("--weights", type=Path, required=True, help="체력바 모델 (.onnx)")
    p.add_argument("--top", type=int, default=4, help="장면 수 (기본 4)")
    a = p.parse_args(argv)

    kills, objectives, _ = read_moments(a.session)
    line = SessionTimeline.load(a.session)
    starts = [
        line.video_ms(h.kills[0].time_ms - BEFORE_MS)
        for h in pick_top(find_highlights(kills, objectives, a.me), a.top)
    ]
    starts = [s for s in starts if s is not None]
    ffmpeg = find_ffmpeg()
    if not starts or ffmpeg is None:
        print("쓸 교전이 없거나 FFmpeg 를 찾지 못함")
        return 1

    detector = OnnxScreenBarDetector(a.weights, min_confidence=0.2)
    out = artifact_root() / "ui" / "home.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    video = next(a.session.glob("video.*"))
    writer = None
    for n, start in enumerate(starts, 1):
        frames, fps = read_clip(video, start, BEFORE_MS + AFTER_MS)
        found = []
        for f in frames:
            h, w = f.shape[:2]
            found.append([name_box(b.box, w, h) for b in detector.detect(f)])
        for i, frame in enumerate(frames):
            near = found[max(0, i - KEEP_FRAMES) : i + KEEP_FRAMES + 1]
            hide_names(frame, [b for boxes in near for b in boxes])
            h, w = frame.shape[:2]
            x1, y1, x2, y2 = (int(v * s) // 2 * 2 for v, s in zip(CROP, (w, h, w, h)))
            part = frame[y1:y2, x1:x2]
            light = min(1.0, (i + 1) / FADE_FRAMES, (len(frames) - i) / FADE_FRAMES)
            part = (part * light).astype(np.uint8) if light < 1 else part.copy()
            if writer is None:
                size = f"{part.shape[1]}x{part.shape[0]}"
                cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo"]
                cmd += ["-pix_fmt", "bgr24", "-s", size, "-r", str(fps), "-i", "-"]
                cmd += ["-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p"]
                cmd += ["-movflags", "+faststart", str(out)]
                writer = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            writer.stdin.write(part.tobytes())
        print(f"장면 {n}/{len(starts)}: {len(frames)}프레임")
    if writer is None:
        print("영상을 읽지 못함")
        return 1
    writer.stdin.close()
    if writer.wait():
        return 1
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
