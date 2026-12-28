"""녹화 관제 웹 화면 실행 (개발 전용).

예:
    python scripts/record_web.py            # Windows + FFmpeg 6.0 이상: 실제 녹화
    python scripts/record_web.py --demo     # 가짜 게임·가짜 부품으로 화면 확인 (어느 OS 든)

실행하면 토큰이 들어간 주소(http://127.0.0.1:8765/?t=...)를 출력하고 브라우저로 연다.
그 주소를 아는 사람만 화면·조작을 쓸 수 있다. 기본은 이 PC 에서만 열린다.
Ctrl+C 로 끄면 녹화 중이던 세션은 '중지됨'으로 저장된다.

--background (Windows 실행기가 창 없는 pythonw 로 띄울 때):
- 출력은 %LOCALAPPDATA%/ChronosCoach/recorder.log 로 보낸다.
- 화면 주소(토큰 포함)를 같은 폴더 panel_url.txt 에 적는다 (이 PC 사용자 폴더, 저장소 밖).
- 이미 켜져 있을 때 다시 실행하면 새로 켜지 않고 그 주소로 화면만 다시 연다.
- 끌 때는 관제 화면의 '관제 종료' 버튼 (녹화 중이면 저장하고 끈다).
"""

from __future__ import annotations

import argparse
import contextlib
import secrets
import signal
import sys
import threading
import webbrowser
from pathlib import Path

from chronos.paths import artifact_root
from chronos.recording.inputs import LOL_WINDOW_TITLE

_CTRL_HANDLER = None  # ctypes 콜백은 지워지면 안 되므로 붙잡아 둔다


def _on_console_close(shutdown) -> None:
    """Windows: 터미널·창을 X 로 닫아도 녹화를 정상 마무리하고 끈다.

    X 로 닫으면 Python 은 신호(SIGBREAK)를 받지 못하고 몇 초 뒤 강제로 끝난다.
    그래서 Windows 콘솔 닫힘 알림(CTRL_CLOSE_EVENT)을 직접 받아, 그 몇 초 안에
    FFmpeg 에 종료를 보내 영상 파일을 마무리하고 세션을 '중지됨'으로 저장한다.
    """
    global _CTRL_HANDLER
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    done = threading.Event()

    def handler(event: int) -> bool:
        if event in (2, 5, 6):  # 창 닫힘, 로그오프, 시스템 종료
            if not done.is_set():
                done.set()
                # 어차피 꺼지는 중이라 실패해도 멈추지 않고 최대한 마무리만 한다
                with contextlib.suppress(Exception):
                    shutdown()
            return True
        return False  # Ctrl+C 등은 원래대로 (KeyboardInterrupt)

    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    _CTRL_HANDLER = proto(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER, True)


def _app_home() -> Path:
    import os

    base = os.getenv("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "ChronosCoach"


def _url_file(port: int) -> Path:
    return _app_home() / ("panel_url.txt" if port == 8765 else f"panel_url_{port}.txt")


def _to_log_file() -> None:
    """창 없는 실행(pythonw)에서는 print 할 곳이 없다 → 로그 파일로."""
    home = _app_home()
    home.mkdir(parents=True, exist_ok=True)
    f = open(home / "recorder.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stderr = f


def _port_busy(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1" if host == "0.0.0.0" else host, port)) == 0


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
    ap.add_argument(
        "--background", action="store_true", help="창 없이 실행 (출력은 로그 파일)"
    )
    args = ap.parse_args(argv)
    if args.background and sys.stdout is sys.__stdout__:
        _to_log_file()

    if sys.platform != "win32" and not args.demo:
        print("실제 녹화는 Windows 에서만 됩니다. 화면 확인은 --demo 로 실행하세요.")
        return 2
    if args.host not in ("127.0.0.1", "localhost"):
        print(
            f"주의: {args.host} 로 열면 같은 네트워크의 다른 기기도 접속을 시도할 수 있습니다 (토큰 필요)."
        )

    if _port_busy(args.host, args.port):
        saved = _url_file(args.port)
        if saved.is_file():
            # 이미 켜져 있음 → 새로 켜지 않고 화면만 다시 연다 (창 없는 관제는 주소를 잊기 쉬움)
            url = saved.read_text(encoding="utf-8").strip()
            print(
                f"  녹화 관제가 이미 켜져 있어 화면만 다시 엽니다: {url.split('?')[0]}"
            )
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        # 예전 녹화기가 아직 켜져 있으면 새로 켜지지 않고 바로 꺼지던 문제 → 이유를 알려준다
        print(
            f"\n  녹화기가 이미 켜져 있습니다 (포트 {args.port} 사용 중).\n"
            "  - 켜져 있는 녹화기 창(검은 창)에서 Ctrl+C 로 끄고 다시 실행하세요.\n"
            "  - 창을 못 찾겠으면 작업 관리자에서 python.exe 를 끝내세요.\n"
            f"  - 다른 포트로 따로 켜려면: --port {args.port + 1}\n"
        )
        return 3

    import uvicorn

    from chronos.recording.service import RecorderService
    from chronos.recording.web.app import create_app

    store = args.artifact_root or artifact_root()
    service = RecorderService(store, demo=args.demo, window_title=args.window_title)
    token = secrets.token_urlsafe(18)
    server: uvicorn.Server | None = None

    def request_exit() -> None:  # 화면의 '관제 종료' 버튼
        if server is not None:
            server.should_exit = True

    app = create_app(service, token, on_exit=request_exit)

    # 강제 종료(SIGTERM)·콘솔 창 닫기(SIGBREAK)도 Ctrl+C 처럼 정상 마무리되게 한다.
    # (uvicorn 은 끝난 뒤 받은 신호를 다시 보내므로, 기본 동작이면 마무리 코드가 안 돈다)
    def _as_interrupt(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _as_interrupt)
    _on_console_close(service.shutdown)
    service.start_watch()
    service.run_preflight()

    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}/?t={token}"
    url_file = _url_file(args.port)
    url_file.parent.mkdir(parents=True, exist_ok=True)
    url_file.write_text(url + "\n", encoding="utf-8")
    # 창 없는 실행은 로그 파일에 남으므로 토큰을 빼고 적는다 (전체 주소는 panel_url.txt)
    shown = url.split("?")[0] + " (토큰은 panel_url.txt)" if args.background else url
    print(
        f"\n  Chronos 녹화 관제{' (데모)' if args.demo else ''}\n  주소: {shown}\n  저장: {store / 'recordings'}\n  끄기: 화면의 '관제 종료' 버튼 또는 Ctrl+C\n"
    )
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    server = uvicorn.Server(
        uvicorn.Config(app, host=args.host, port=args.port, log_level="warning")
    )
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        service.shutdown()
        with contextlib.suppress(OSError):
            url_file.unlink()  # 꺼졌으면 다시 실행할 때 새로 켜게
        print("  녹화 관제 종료")
    return 0


if __name__ == "__main__":
    if "--background" in sys.argv[1:] or sys.stdout is None:
        # 창 없는 실행(pythonw): 시작하자마자 출력을 로그로 돌리고, 시작 중 오류도 남긴다
        _to_log_file()
        try:
            raise SystemExit(main())
        except Exception:
            import traceback

            traceback.print_exc()
            raise
    raise SystemExit(main())
