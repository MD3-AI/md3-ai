"""개발용 녹화 실행 (명령줄). Windows + FFmpeg 6.0 이상 PC 에서만 실제로 동작한다.

예:
    python scripts/record_session.py --seconds 60            # 60초 녹화
    python scripts/record_session.py                         # Ctrl+C 로 멈춤
    python scripts/record_session.py --encoder libx264       # GPU 없을 때

결과: <ARTIFACT_ROOT>/recordings/<session_id>/ (로컬 전용, 커밋·공유 금지)
끝나면 형식 검사(check_session_dir) 결과를 출력한다.

게임 중 화면에는 아무것도 띄우지 않는다. 분석은 하지 않고 저장만 한다.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from chronos.paths import artifact_root
from chronos.recording.core import RecorderConfig, RecordingCore
from chronos.recording.ffmpeg_capture import CaptureConfig, FfmpegCapture
from chronos.recording.inputs import LOL_WINDOW_TITLE, WindowsInputSource
from chronos.recording.live_client import fetch_live_client
from chronos.recording.session_format import check_session_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--seconds", type=float, default=None, help="녹화 길이 (없으면 Ctrl+C)"
    )
    ap.add_argument(
        "--encoder", default="h264_nvenc", choices=["h264_nvenc", "h264_qsv", "libx264"]
    )
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--monitor", type=int, default=0, help="ddagrab output_idx")
    ap.add_argument("--no-inputs", action="store_true", help="입력 기록 끄기")
    ap.add_argument("--no-events", action="store_true", help="Live Client 기록 끄기")
    ap.add_argument("--window-title", default=LOL_WINDOW_TITLE)
    ap.add_argument("--artifact-root", type=Path, default=None)
    args = ap.parse_args(argv)

    if sys.platform != "win32":
        print("Windows 에서만 실제 녹화가 됩니다 (FFmpeg ddagrab, Windows 입력 API).")
        return 2

    root = args.artifact_root or artifact_root()
    cfg = RecorderConfig(
        width=args.width,
        height=args.height,
        fps=args.fps,
        encoder=args.encoder,
        output_idx=args.monitor,
        inputs_enabled=not args.no_inputs,
        game_events_enabled=not args.no_events,
    )
    cap_cfg = CaptureConfig(
        fps=cfg.fps, encoder=cfg.encoder, output_idx=cfg.output_idx, region=cfg.region
    )
    core = RecordingCore(
        artifact_root=root,
        config=cfg,
        capture_factory=lambda out, log, clock: FfmpegCapture(cap_cfg, out, log, clock),
        input_source=None
        if args.no_inputs
        else WindowsInputSource(cfg.keys_allowlist, window_title=args.window_title),
        live_fetch=None if args.no_events else fetch_live_client,
    )
    session_dir = core.start()
    print(f"녹화 시작: {session_dir}")
    aborted = False
    try:
        if args.seconds:
            time.sleep(args.seconds)
        else:
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        aborted = args.seconds is not None
    session = core.stop(aborted=aborted)
    print(
        f"녹화 종료: status={session.status.value}, 길이≈{session.video.duration_ms} ms"
    )
    for w in session.warnings:
        print("  경고:", w)
    problems = check_session_dir(session_dir, root)
    print("형식 검사:", "통과" if not problems else f"문제 {len(problems)}개")
    for p in problems:
        print("  -", p)
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
