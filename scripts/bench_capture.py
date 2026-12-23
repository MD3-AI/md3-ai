"""녹화 설정 비교 벤치 (Windows, 개발 전용).

게임을 켜고 플레이하는 동안 실행하면, 설정 몇 가지로 차례대로 N초씩 화면을 녹화한 뒤
영상의 프레임 간격을 재서 표로 보여준다. "끊김"을 감이 아니라 숫자로 비교하려는 것.

    python scripts/bench_capture.py              # 기본: 20초씩, 전체 후보
    python scripts/bench_capture.py --seconds 30 --only qsv_now,wgc_win_lp

재는 것 (영상 파일 기준):
- real_fps  : 화면이 실제로 바뀐 프레임의 초당 수 (목표 30). 같은 화면 복사본은 안 셈
- freeze_ms : 같은 화면이 이어진 가장 긴 시간 (=눈에 보이는 멈춤)
- holes     : 타임스탬프 간격이 50ms 넘게 빈 횟수
게임 쪽 체감(게임이 느려졌는지)은 숫자로 못 재므로 각 구간마다 직접 느껴보고 메모할 것.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from itertools import pairwise
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from chronos.recording.ffmpeg_capture import find_ffmpeg

QSV_IN = "hwmap=derive_device=qsv,format=qsv"
QSV_FAST = [
    "-c:v",
    "h264_qsv",
    "-preset",
    "veryfast",
    "-bf",
    "0",
    "-global_quality",
    "23",
]

# 캡처 입력. ddagrab = 데스크톱 복제(DDA), gfxcapture = Windows Graphics Capture(WGC, OBS 의 게임/창 캡처와 같은 방식)
DDA = "ddagrab=output_idx=0:framerate={fps}:draw_mouse=1"
WGC_MON = "gfxcapture=monitor_idx=0:max_framerate={fps}"
WGC_WIN = "gfxcapture=window_exe='(?i)League of Legends\\.exe':max_framerate={fps}"

# 이름: (설명, fps, 출력 인자[, 입력]) — 입력을 안 적으면 DDA
VARIANTS: dict[str, tuple] = {
    "wgc_win_lp": (
        "녹화기와 같은 인코더 설정: WGC 게임 창, 1080p30, 저전력",
        30,
        ["-vf", QSV_IN, *QSV_FAST, "-low_power", "1"],
        WGC_WIN,
    ),
    "wgc_mon": (
        "WGC 모니터 캡처, 1080p30, B-프레임 끔",
        30,
        ["-vf", QSV_IN, *QSV_FAST],
        WGC_MON,
    ),
    "wgc_win": (
        "WGC 게임 창만 캡처, 1080p30, B-프레임 끔",
        30,
        ["-vf", QSV_IN, *QSV_FAST],
        WGC_WIN,
    ),
    "wgc_win_720": (
        "WGC 게임 창만 캡처, 720p30 (GPU 축소)",
        30,
        ["-vf", QSV_IN + ",scale_qsv=w=1280:h=720", *QSV_FAST],
        WGC_WIN,
    ),
    "qsv_now": (
        "예전 설정 (ddagrab, 1080p30, qsv 기본값)",
        30,
        ["-vf", QSV_IN, "-c:v", "h264_qsv", "-global_quality", "23"],
    ),
    "qsv_fast": (
        "1080p30, B-프레임 끔 + veryfast",
        30,
        [
            "-vf",
            QSV_IN,
            "-c:v",
            "h264_qsv",
            "-preset",
            "veryfast",
            "-bf",
            "0",
            "-global_quality",
            "23",
        ],
    ),
    "qsv_720": (
        "720p30 (GPU에서 축소), B-프레임 끔 + veryfast",
        30,
        [
            "-vf",
            QSV_IN + ",scale_qsv=w=1280:h=720",
            "-c:v",
            "h264_qsv",
            "-preset",
            "veryfast",
            "-bf",
            "0",
            "-global_quality",
            "23",
        ],
    ),
    "qsv_720_lp": (
        "720p30, 저전력 인코더(low_power) + B-프레임 끔",
        30,
        [
            "-vf",
            QSV_IN + ",scale_qsv=w=1280:h=720",
            "-c:v",
            "h264_qsv",
            "-preset",
            "veryfast",
            "-bf",
            "0",
            "-low_power",
            "1",
            "-global_quality",
            "23",
        ],
    ),
    "x264_720": (
        "720p30, CPU 인코딩 (GPU 부담 최소, CPU 부담 증가)",
        30,
        [
            "-vf",
            "hwdownload,format=bgra,scale=1280:720,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-tune",
            "zerolatency",
            "-crf",
            "23",
        ],
    ),
}


def run_variant(ffmpeg: str, name: str, seconds: int, out_dir: Path) -> dict:
    desc, fps, out_args, *rest = VARIANTS[name]
    src = (rest[0] if rest else DDA).format(fps=fps)
    video = out_dir / f"{name}.mp4"
    log = out_dir / f"{name}.log"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "info",
        "-y",
        "-f",
        "lavfi",
        "-i",
        src,
        *out_args,
        "-fps_mode",
        "cfr",
        "-r",
        str(fps),
        "-t",
        str(seconds),
        "-an",
        str(video),
    ]
    print(f"\n▶ {name}: {desc}  ({seconds}초 녹화 중… 게임을 계속 플레이하세요)")
    t0 = time.monotonic()
    with log.open("wb") as f:
        rc = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=f,
            check=False,  # 실패한 후보도 표에 남긴다
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).returncode
    took = time.monotonic() - t0
    res: dict = {"name": name, "desc": desc, "exit": rc, "wall_s": round(took, 1)}
    if rc != 0 or not video.exists():
        res["error"] = "실패 (로그 확인: " + str(log) + ")"
        print("  ✗", res["error"])
        return res
    res.update(analyze(ffmpeg, video, fps))
    print(
        f"  실제 {res['real_fps']}fps (화면이 바뀐 프레임) · 최장 멈춤 {res['freeze_ms']}ms · 시간값 구멍 {res['holes']}회"
    )
    return res


def analyze(ffmpeg: str, video: Path, fps: int) -> dict:
    ffprobe = str(
        Path(ffmpeg).with_name("ffprobe.exe" if ffmpeg.endswith(".exe") else "ffprobe")
    )
    out = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "packet=pts_time",
            "-of",
            "csv=p=0",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    pts = sorted(
        float(x.strip().rstrip(","))
        for x in out.split()
        if x.strip() not in ("", "N/A")
    )
    gaps = [b - a for a, b in pairwise(pts)]
    span = (pts[-1] - pts[0]) if len(pts) > 1 else 0.0
    holes = [g for g in gaps if g > 0.05]
    # 내용 기준: 직전 프레임과 완전히 같은(=복사해 채운) 프레임은 빼고 센다.
    # 타임스탬프가 고르게 30fps 여도 같은 화면이 반복되면 끊겨 보이기 때문.
    diff = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(video),
            "-vf",
            "tblend=all_mode=difference,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stderr
    yavg = [float(m) for m in re.findall(r"YAVG=([0-9.]+)", diff)]
    changed = [i for i, y in enumerate(yavg) if y > 0.001]
    still = 0  # 같은 화면이 이어진 가장 긴 구간 (프레임 수)
    prev = -1
    for i in changed + [len(yavg)]:
        still = max(still, i - prev - 1)
        prev = i
    return {
        "frames": len(pts),
        "avg_fps": round((len(pts) - 1) / span, 1) if span else 0.0,
        "real_fps": round(len(changed) / span, 1) if span else 0.0,
        "freeze_ms": round(still * 1000 / fps),
        "holes": len(holes),
        "max_ms": round(max(gaps, default=0) * 1000),
        "lost_s": round(sum(holes), 1),
        "size_mb": round(video.stat().st_size / 1e6, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--only", help="쉼표로 구분한 후보 이름: " + ",".join(VARIANTS))
    ap.add_argument(
        "--delay",
        type=int,
        default=10,
        help="시작 전 대기(초): 게임 창으로 넘어갈 시간",
    )
    args = ap.parse_args()

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("FFmpeg 를 찾지 못했습니다 (CHRONOS_FFMPEG 또는 PATH)")
        return 1
    names = args.only.split(",") if args.only else list(VARIANTS)
    bad = [n for n in names if n not in VARIANTS]
    if bad:
        print("모르는 후보:", bad)
        return 1

    out_dir = REPO / "artifacts" / "bench" / datetime.now().strftime("%Y%m%dT%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"후보 {len(names)}개 × {args.seconds}초. 저장: {out_dir}")
    print(
        f"{args.delay}초 뒤 시작합니다. 지금 게임 창으로 가서 플레이하세요 (한타·이동 많은 장면이면 더 좋음)."
    )
    time.sleep(args.delay)

    results = []
    for n in names:
        results.append(run_variant(ffmpeg, n, args.seconds, out_dir))
        time.sleep(2)  # 다음 녹화 전 GPU 가 숨 돌릴 틈

    (out_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n" + "=" * 78)
    print(f"{'후보':<13}{'실제fps':>8}{'최장멈춤ms':>11}{'구멍':>6}{'MB':>7}  설명")
    for r in results:
        if "error" in r:
            print(f"{r['name']:<13}{'실패':>8}  {r['desc']}")
        else:
            print(
                f"{r['name']:<13}{r['real_fps']:>8}{r['freeze_ms']:>11}{r['holes']:>6}{r['size_mb']:>7}  {r['desc']}"
            )
    print(f"\n결과: {out_dir / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
