"""녹화 방식 비교 시험 (Windows, 개발 전용).

게임(연습 모드 권장)을 하는 동안 실행하면 여러 녹화 방식을 차례로 몇 초씩 돌려
'실제로 몇 fps 를 찍었는지'와 '가장 길게 멈춘 시간'을 잰다. 영상은 저장하지 않는다 (출력은 null).
게임에는 아무것도 하지 않는다: 화면을 읽기만 한다 (주입·메모리 읽기 없음).

예 (Windows, 저장소 폴더에서):
    scripts\\windows\\start_recorder.bat 와 같은 가상환경 python 으로
    python scripts\\windows\\bench_capture.py --seconds 15 --wait 10

방식:
    A  dda_qsv         화면 복제(ddagrab) → CPU 로 복사 → Intel 인코더 (12-23 이전 기본)
    B  dda_qsv_lp      A + Intel 저전력 모드 (게임 연산 장치 대신 인코딩 전용 회로)
    C  dda_x264        화면 복제 → CPU 인코딩 (x264 veryfast, 인코딩에 그래픽 안 씀)
    D  gfx_qsv_lp      Windows Graphics Capture(게임 창만) → 복사 → 저전력 Intel
    E  gfx_x264        녹화기의 CPU 설정 그대로 (게임 창 → 복사 → CPU 인코딩)
    F  gfx720_qsv_lp   게임 창을 캡처하면서 720p 로 축소 → 복사(양 절반 이하) → 저전력 Intel
    G  gfx720_x264     게임 창 720p 캡처 → 복사 → CPU 인코딩
    H  gfx_hwmap_lp    녹화기의 Intel 설정 그대로 (게임 창 → 복사 없이 저전력 Intel)
E·H 는 build_command 에서 가져오므로 녹화기 설정을 바꾸면 같이 바뀐다.

참고 (12-23 확인):
- 그래픽 우선순위 올리기(OBS 방식, D3DKMTSetProcessSchedulingPriorityClass)는 자기 프로세스에만 되고
  FFmpeg 같은 다른 프로세스에는 '잘못된 매개변수'로 거부됐다.
- ddagrab 뒤 scale_d3d11 축소는 이 FFmpeg(9.1 gyan)에서 인코더 시작 실패. 축소는 gfxcapture 옵션으로 한다.
- gfxcapture 는 화면이 바뀔 때만 프레임을 줘서, 가만히 있는 바탕화면에선 fps 가 낮게 나온다 (게임 중엔 해당 없음).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from chronos.recording.ffmpeg_capture import (
    CaptureConfig,
    build_command,
    find_ffmpeg,
    parse_ffmpeg_stats,
)

GAME_EXE = r"League of Legends\.exe"


def recorder_args(encoder: str, fps: int) -> list[str]:
    """녹화기가 실제로 쓰는 입력·필터·인코더 인자 (출력 파일 설정은 뺀다)."""
    cmd = build_command("ffmpeg", CaptureConfig(fps=fps, encoder=encoder), Path("x"))
    return cmd[cmd.index("-f") : cmd.index("-an")]


def longest_gap_ms(times: list[float], seconds: float) -> int | None:
    """새 프레임 없이 가장 오래 멈춘 시간. 끝까지 멈춰 있던 구간도 센다."""
    if not times:
        return None
    return round(
        max(b - a for a, b in pairwise([*times, max(seconds, times[-1])])) * 1000
    )


def variants(fps: int) -> dict[str, list[str]]:
    """이름 → FFmpeg 입력·필터·인코더 인자."""
    # dup_frames=0: 새 화면이 없을 때 같은 화면을 반복해 fps 가 높게 나오지 않게 한다
    dda_opts = f"output_idx=0:framerate={fps}:draw_mouse=1:dup_frames=0"
    dda = ["-f", "lavfi", "-i", f"ddagrab={dda_opts}"]
    gfx_opts = f"window_exe={GAME_EXE}:max_framerate={fps}:capture_cursor=1"
    gfx = ["-f", "lavfi", "-i", f"gfxcapture={gfx_opts}"]
    # 캡처하면서 그래픽 안에서 720p 로 줄인다 (CPU 로 복사하는 양이 1080p 의 약 44%)
    gfx720 = [
        "-f",
        "lavfi",
        "-i",
        f"gfxcapture={gfx_opts}:width=1280:height=720:resize_mode=scale",
    ]
    dl = "hwdownload,format=bgra,format=nv12"
    dl420 = "hwdownload,format=bgra,format=yuv420p"
    qsv = ["-c:v", "h264_qsv", "-global_quality", "23"]
    qsv_lp = [*qsv, "-low_power", "1"]
    x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    return {
        "A dda_qsv": [*dda, "-vf", dl, *qsv],
        "B dda_qsv_lp": [*dda, "-vf", dl, *qsv_lp],
        "C dda_x264": [*dda, "-vf", dl420, *x264],
        "D gfx_qsv_lp": [*gfx, "-vf", dl, *qsv_lp],
        "E gfx_x264": recorder_args("libx264", fps),
        "F gfx720_qsv_lp": [*gfx720, "-vf", dl, *qsv_lp],
        "G gfx720_x264": [*gfx720, "-vf", dl420, *x264],
        "H gfx_hwmap_lp": recorder_args("h264_qsv", fps),
    }


def run_one(ffmpeg: str, args: list[str], seconds: int) -> dict:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-stats", *args]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory() as tmp:
        # 프레임마다 시각만 적게 한다 (화면 내용은 저장하지 않음)
        times_file = Path(tmp) / "times.txt"
        cmd += ["-stats_enc_pre:v", str(times_file), "-stats_enc_pre_fmt:v", "{t}"]
        cmd += ["-fps_mode", "passthrough", "-t", str(seconds), "-an"]
        cmd += ["-f", "null", "-"]
        t0 = time.monotonic()
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags
        )
        try:
            _, err = proc.communicate(timeout=seconds + 30)
        except subprocess.TimeoutExpired:
            proc.kill()  # 멈춘 방식 하나 때문에 나머지 시험까지 끝나지 않게
            _, err = proc.communicate()
        wall = time.monotonic() - t0
        raw = times_file.read_text(encoding="utf-8") if times_file.exists() else ""
    times = [float(x) for x in raw.split()]
    text = err.decode("utf-8", "replace")
    st = parse_ffmpeg_stats(text)
    dur = (st.get("duration_ms") or 0) / 1000
    errors = [ln for ln in text.splitlines() if "rror" in ln][:2]
    return {
        "exit": proc.returncode,
        "frames": st.get("frames"),
        "fps": round(st["frames"] / dur, 1) if st.get("frames") and dur else None,
        "longest_gap_ms": longest_gap_ms(times, dur),
        "speed": (st.get("speed_x1000") or 0) / 1000 or None,
        "dropped": st.get("dropped"),
        "wall_s": round(wall, 1),
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화 방식 비교 시험 (영상 저장 안 함)")
    ap.add_argument("--seconds", type=int, default=15, help="방식마다 시험 시간(초)")
    ap.add_argument(
        "--wait", type=int, default=10, help="시작 전 대기(게임으로 돌아갈 시간)"
    )
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--only", nargs="*", help="이 글자로 시작하는 방식만 (예: A C)")
    ap.add_argument("--out", type=Path, default=None, help="결과 JSON 저장 위치")
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        print("Windows 에서만 됩니다.")
        return 2
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print("FFmpeg 를 찾지 못했습니다.")
        return 2
    todo = {
        k: v
        for k, v in variants(args.fps).items()
        if not args.only or k.split()[0] in args.only
    }
    total = len(todo) * (args.seconds + 3)
    print(
        f"{args.wait}초 뒤 시작합니다. 게임으로 돌아가 평소처럼 움직이세요. (약 {total}초)"
    )
    time.sleep(args.wait)
    results = {}
    for name, fargs in todo.items():
        r = run_one(ffmpeg, fargs, args.seconds)
        results[name] = r
        print(f"{name:18s} fps={r['fps']}  최장멈춤={r['longest_gap_ms']}ms  속도={r['speed']}  버림={r['dropped']}  "
              f"exit={r['exit']} {r['errors'] or ''}")  # fmt: skip
        time.sleep(2)
    print("\n결과 (목표", args.fps, "fps, 높을수록 좋음):")
    for name, r in sorted(results.items(), key=lambda kv: -(kv[1]["fps"] or 0)):
        print(f"  {name:18s} {r['fps']}fps  최장 멈춤 {r['longest_gap_ms']}ms")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
