"""영상에서 프레임을 뽑아 PNG 와 목록(index.csv)으로 저장하는 명령.

예시 (저장소 루트 기준 경로, 시각은 '영상 기준 초'):
  # 특정 시각 몇 장
  python scripts/extract_frames.py data/raw/videos/a.mp4 --at 600 1262
  # 교전 순간 앞 5초 ~ 뒤 4초를 1초 간격으로
  python scripts/extract_frames.py data/raw/videos/a.mp4 --around 1269 --before 5 --after 4
  # 구간 전체를 10초 간격으로 + 미니맵 영역만 잘라 저장
  python scripts/extract_frames.py data/raw/videos/a.mp4 --range 0 600 --step 10 \
      --crop 1611 744 238 238

결과는 기본적으로 artifacts/frames/<영상이름>/ 에 저장된다 (gitignore 대상).
실제 경기 영상에는 다른 플레이어 정보가 있으므로 결과물을 커밋·공유하지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chronos.paths import artifact_root, project_path
from chronos.vision.frames import (
    iter_frames_at,
    probe_video,
    uniform_times_ms,
    window_times_ms,
)


def _sec_to_ms(s: float) -> int:
    return round(s * 1000)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="영상에서 프레임 추출 (영상 기준 초 단위)")
    p.add_argument("video", help="영상 경로 (저장소 기준 상대 경로 또는 절대 경로)")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--at", type=float, nargs="+", metavar="SEC", help="뽑을 시각들")
    how.add_argument("--around", type=float, metavar="SEC", help="이 순간 앞뒤 구간")
    how.add_argument(
        "--range", type=float, nargs=2, metavar=("START", "END"), help="구간"
    )
    p.add_argument(
        "--before", type=float, default=5.0, help="--around 앞 몇 초 (기본 5)"
    )
    p.add_argument(
        "--after", type=float, default=4.0, help="--around 뒤 몇 초 (기본 4)"
    )
    p.add_argument("--step", type=float, default=1.0, help="간격 초 (기본 1)")
    p.add_argument(
        "--crop",
        type=int,
        nargs=4,
        metavar=("X", "Y", "W", "H"),
        help="이 영역만 잘라 저장 (예: 미니맵). 화면 픽셀 기준",
    )
    p.add_argument("--out", help="저장 폴더 (기본 artifacts/frames/<영상이름>)")
    return p.parse_args(argv)


def build_times_ms(args: argparse.Namespace) -> list[int]:
    """명령 옵션 → 뽑을 영상 시각(ms) 목록."""
    step = _sec_to_ms(args.step)
    if args.at:
        return [_sec_to_ms(s) for s in args.at]
    if args.around is not None:
        return window_times_ms(
            _sec_to_ms(args.around),
            before_ms=_sec_to_ms(args.before),
            after_ms=_sec_to_ms(args.after),
            step_ms=step,
        )
    return uniform_times_ms(_sec_to_ms(args.range[0]), _sec_to_ms(args.range[1]), step)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    video = project_path(args.video)
    out = (
        project_path(args.out) if args.out else artifact_root() / "frames" / video.stem
    )
    out.mkdir(parents=True, exist_ok=True)

    info = probe_video(video)
    print(
        f"영상: {info.width}x{info.height}, {info.fps:.2f}fps, {info.duration_ms / 1000:.1f}초"
    )
    if args.crop:
        x, y, w, h = args.crop
        if x < 0 or y < 0 or x + w > info.width or y + h > info.height:
            print(f"오류: --crop 영역이 화면({info.width}x{info.height})을 벗어남")
            return 2

    rows, saved = [], 0
    for f in iter_frames_at(video, build_times_ms(args)):
        name = ""
        if f.ok:
            image = f.image
            if args.crop:
                image = image[y : y + h, x : x + w]
            name = f"t{f.requested_video_time_ms:08d}.png"
            cv2.imwrite(str(out / name), image)
            saved += 1
        rows.append(
            {
                "file": name,
                "requested_video_time_ms": f.requested_video_time_ms,
                "video_time_ms": "" if f.video_time_ms is None else f.video_time_ms,
                "frame_index": "" if f.frame_index is None else f.frame_index,
                "status": f.status,
            }
        )

    with (out / "index.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"저장: {saved}/{len(rows)}장 → {out}")
    skipped = [r for r in rows if r["status"] != "ok"]
    if skipped:
        print(f"못 뽑은 시각 {len(skipped)}개 (index.csv 의 status 참고)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
