"""사용자 앱(/app) 실행. Windows 에서는 scripts/windows/start_app.bat 를 더블클릭하면 된다.

이미 켜져 있으면 새로 켜지 않고 화면만 연다. 이 PC(127.0.0.1)에서만 열린다.
"""

import argparse
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

HOST, PORT = "127.0.0.1", 8790


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()
    url = f"http://{HOST}:{a.port}/app"

    if sys.stdout is None:  # 창 없는 실행(pythonw)
        home = Path(os.environ["LOCALAPPDATA"]) / "ChronosCoach"
        home.mkdir(parents=True, exist_ok=True)
        log = open(home / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = log

    with socket.socket() as s:
        s.settimeout(0.5)
        busy = s.connect_ex((HOST, a.port)) == 0
    if not busy:
        import uvicorn

        from chronos.api.main import create_app
        from chronos.api.studio import start_watch

        app = create_app()
        server = uvicorn.Server(
            uvicorn.Config(app, host=HOST, port=a.port, log_level="warning")
        )
        app.state.on_exit = lambda: setattr(server, "should_exit", True)
    if not a.no_browser:
        if busy:
            webbrowser.open(url)
        else:
            threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Chronos Coach: {url}" + (" (이미 켜져 있음)" if busy else ""))
    if not busy:
        start_watch(app)
        server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
