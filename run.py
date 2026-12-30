"""Chronos Coach 개발 메뉴. VS Code에서 chronos312를 선택하고 실행한다."""

import argparse
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

from setup_env import NAME, PACKAGES, ROOT, VERSION

MENU = {
    "doctor": "개발환경 점검",
    "demo": "합성 경기 분석 및 결과 저장",
    "server": "로컬 API 서버 실행",
    "status": "DB 저장 현황",
    "init": "DB 테이블 생성",
    "import": "합성 경기 등록",
    "test": "전체 테스트 (임시 DB)",
    "lint": "백엔드 코드 검사",
    "trial": "새 임시 DB에서 합성 분석 (종료 시 폐기)",
    "grade": "조언 채점 화면 열기",
}


def doctor():
    print(f"저장소  {ROOT}\nPython  {sys.executable}\n환경    {Path(sys.prefix).name}")
    print(
        f"시스템  {platform.system()} {platform.machine()} / CPU {os.cpu_count()} 스레드"
    )
    print("FFmpeg CLI", shutil.which("ffmpeg") or "미확인 (선택)")
    print("NVIDIA 도구", shutil.which("nvidia-smi") or "미확인 (선택)")
    checks = [("Python", platform.python_version(), VERSION)]
    for spec in PACKAGES:
        name, expected = spec.split("==")
        try:
            actual = version(name)
        except PackageNotFoundError:
            actual = "미설치"
        checks.append((name, actual, expected))
    ok = True
    for name, actual, expected in checks:
        if actual != expected:
            ok = False
            print(f"[확인] {name} {actual} (필요 버전 {expected})")
        else:
            print(f"[OK] {name} {actual}")
    if not ok:
        print(f"VS Code에서 {NAME} 선택 후 필요한 경우 setup_env.py를 실행하세요.")
        return 1
    from chronos.collectors.fixture import load_fixture
    from chronos.storage.database import database_url, sqlite_url
    from chronos.vision import load_vision_calibration

    load_fixture()
    load_vision_calibration("configs/vision/minimap_1080p_default.yaml")
    print("[OK] 합성 경기 및 미니맵 설정")
    url = sqlite_url(database_url())
    if url.database and url.database != ":memory:" and not url.query.get("uri"):
        db = Path(url.database)
        if db.is_file():
            from contextlib import closing

            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    print("[확인] DB 무결성 오류")
                    return 1
            print("[OK] SQLite", db)
        else:
            print("[안내] DB 미생성. demo 또는 init 실행 시 생성됩니다.")
    return subprocess.call([sys.executable, "-m", "pip", "check"])


def database_task(command, url=None):
    from sqlalchemy import func, select

    from chronos.agents.coach import CoachingCard
    from chronos.collectors.fixture import load_fixture
    from chronos.pipeline.offline import run_analysis
    from chronos.storage.database import (
        database_url,
        metadata,
        open_db,
        reports,
        runs,
        save_match,
    )

    if command == "trial":
        with TemporaryDirectory(prefix="chronos-trial-") as tmp:
            return database_task("demo", f"sqlite:///{Path(tmp) / 'trial.db'}")
    engine = open_db(url or database_url(), initialize=command != "status")
    try:
        print("SQLite", engine.url.database)
        if command == "init":
            print(f"테이블 {len(metadata.tables)}개 준비 완료")
            return
        if command == "status":
            from sqlalchemy import inspect

            existing = set(inspect(engine).get_table_names())
            with engine.connect() as db:
                for name, table in metadata.tables.items():
                    if name not in existing:
                        print(f"{name:18} 미생성")
                        continue
                    print(
                        f"{name:18} {db.scalar(select(func.count()).select_from(table))}건"
                    )
            return
        mid = save_match(engine, load_fixture())
        print("경기 ID", mid)
        if command == "import":
            return
        rid = run_analysis(engine, mid, persist_log=url is None)
        with engine.connect() as db:
            state = db.scalar(select(runs.c.data).where(runs.c.run_id == rid))
            report = db.scalar(select(reports.c.data).where(reports.c.run_id == rid))
        print("실행 ID", rid, "상태", state["status"])
        print("합성 경기 연습 · 인원은 관측 기준이며 결과를 보장하지 않습니다.")
        notes = {note["scene_id"]: note for note in state["explanations"]}
        for card in state["coaching"]:
            print(CoachingCard.model_validate(card).render())
            note = notes[card["scene_id"]]
            if note["source"] == "llm":
                print("  AI 설명 (" + note["model"] + ", 검사 통과)")
                print("     " + note["summary"])
                for choice in note["choices"]:
                    print("     - " + choice["explanation"])
            elif note["warning"]:
                print("  [주의] AI 설명을 쓰지 않고 기본 문장만 표시합니다.")
        for warning in dict.fromkeys(report["warnings"]):
            print("[주의]", warning)
    finally:
        engine.dispose()


def grading_ready(host: str, port: int) -> bool:
    from http.client import HTTPConnection, HTTPException

    connection = HTTPConnection(host, port, timeout=1)
    try:
        connection.request("GET", "/grading")
        response = connection.getresponse()
        return response.status == 200 and b"Chronos Coach" in response.read(1024)
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def open_grading(host: str, port: int) -> None:
    import webbrowser

    url = f"http://{host}:{port}/grading"
    print(url, flush=True)
    webbrowser.open(url)


def wait_for_grading(host: str, port: int) -> None:
    from time import sleep

    for _ in range(80):
        if grading_ready(host, port):
            open_grading(host, port)
            return
        sleep(0.25)
    print(f"채점 서버 시작 지연. 브라우저에서 http://{host}:{port}/grading 을 열어 주세요.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=MENU, nargs="?")
    parser.add_argument("--riot", action="store_true", help="서버 시작 시 Riot 키 입력")
    args = parser.parse_args()
    command = args.command
    if args.riot and command != "server":
        parser.error("--riot는 server 명령에서만 사용할 수 있습니다.")
    if not command:
        print("\nChronos Coach | 개발 메뉴")
        options = {str(i): name for i, name in enumerate(MENU, 1)}
        for i, name in options.items():
            print(f"  {i}. {MENU[name]} ({name})")
        while True:
            try:
                choice = input("번호 또는 명령어 입력 (0 종료) > ").strip().lower()
            except EOFError:
                return 0
            if choice in {"0", "q", "exit"}:
                return 0
            command = options.get(choice, choice)
            if command in MENU:
                break
            print(
                f"1~{len(options)} 중 한 번호 또는 명령어를 입력하세요. 예: 1 또는 doctor"
            )
    if command == "doctor":
        return doctor()
    if command in {"server", "grade"}:
        from chronos.api.settings import settings

        if args.riot:
            from getpass import getpass

            key = getpass("Riot API Key: ").strip()
            if not key:
                parser.error("Riot API 키가 비어 있습니다.")
            os.environ.update(RIOT_API_KEY=key, RIOT_API_ENABLED="true")
        config = settings()
        if command == "grade":
            from threading import Thread

            if grading_ready(config.host, config.port):
                open_grading(config.host, config.port)
                return 0
            Thread(
                target=wait_for_grading, args=(config.host, config.port), daemon=True
            ).start()
        return subprocess.call(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "chronos.api.main:app",
                "--host",
                config.host,
                "--port",
                str(config.port),
            ],
            cwd=ROOT,
        )
    tools = {
        "test": ["pytest", "tests", "-q", "-p", "no:cacheprovider"],
        "lint": [
            "ruff",
            "check",
            "run.py",
            "setup_env.py",
            "src/chronos/api",
            "src/chronos/collectors",
            "src/chronos/pipeline",
            "src/chronos/storage",
            "src/chronos/preprocessing",
            "src/chronos/agents",
            "src/chronos/feedback",
            "src/chronos/evaluation",
            "tests/integration",
        ],
    }
    if command in tools:
        return subprocess.call([sys.executable, "-m", *tools[command]], cwd=ROOT)
    try:
        database_task(command)
    except FileNotFoundError as exc:
        sys.exit(str(exc))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except ImportError as exc:
        sys.exit(f"{exc}\n{NAME} 인터프리터를 선택하거나 setup_env.py를 실행하세요.")
