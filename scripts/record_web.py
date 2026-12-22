"""녹화 관제 웹 화면 실행 (개발 전용).

예:
    python scripts/record_web.py            # Windows + FFmpeg 6.0 이상: 실제 녹화
    python scripts/record_web.py --demo     # 가짜 게임·가짜 부품으로 화면 확인 (어느 OS 든)

실행하면 토큰이 들어간 주소(http://127.0.0.1:8765/?t=...)를 출력하고 브라우저로 연다.
그 주소를 아는 사람만 화면·조작을 쓸 수 있다. 기본은 이 PC 에서만 열린다.
Ctrl+C 로 끄면 녹화 중이던 세션은 '중지됨'으로 저장된다.
"""

from __future__ import annotations

import argparse
import secrets
import signal
import sys
import threading
import webbrowser
from pathlib import Path

from chronos.paths import artifact_root
from chronos.recording.inputs import LOL_WINDOW_TITLE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화 관제 웹 화면 (개발 전용)")
    ap.add_argument(
        "--demo", action="store_true", help="가짜 게임·가짜 부품으로 화면 확인"
    )
    ap.add_argument("--host", default="127.0.0.1", help="기본 127.0.0.1 (이 PC 만)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument(
        "--no-browser", action="store_true", help="브라우저 자동으로 열지 않기"
    )
    ap.add_argument("--artifact-root", type=Path, default=None)
    ap.add_argument("--window-title", default=LOL_WINDOW_TITLE)
    args = ap.parse_args(argv)

    if sys.platform != "win32" and not args.demo:
        print("실제 녹화는 Windows 에서만 됩니다. 화면 확인은 --demo 로 실행하세요.")
        return 2
    if args.host not in ("127.0.0.1", "localhost"):
        print(
            f"주의: {args.host} 로 열면 같은 네트워크의 다른 기기도 접속을 시도할 수 있습니다 (토큰 필요)."
        )

    import uvicorn

    from chronos.recording.service import RecorderService
    from chronos.recording.web.app import create_app

    store = args.artifact_root or artifact_root()
    service = RecorderService(store, demo=args.demo, window_title=args.window_title)
    token = secrets.token_urlsafe(18)
    app = create_app(service, token)

    # 강제 종료(SIGTERM)·콘솔 창 닫기(SIGBREAK)도 Ctrl+C 처럼 정상 마무리되게 한다.
    # (uvicorn 은 끝난 뒤 받은 신호를 다시 보내므로, 기본 동작이면 마무리 코드가 안 돈다)
    def _as_interrupt(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _as_interrupt)
    service.start_watch()
    service.run_preflight()

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}/?t={token}"
    print(
        f"\n  Chronos 녹화 관제{' (데모)' if args.demo else ''}\n  주소: {url}\n  저장: {store / 'recordings'}\n  끄기: Ctrl+C\n"
    )
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        service.shutdown()
        print("  녹화 관제 종료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
