"""다른 폴더에서 메뉴와 명령행 실행을 검증한다."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]


def test_menu_and_demo():
    with TemporaryDirectory(prefix="chronos-cli-") as folder:
        db = Path(folder) / "경기 기록.db"

        def run(*args, choice=None):
            return subprocess.run(
                [sys.executable, str(ROOT / "run.py"), *args],
                input=choice,
                encoding="utf-8",
                capture_output=True,
                check=True,
                cwd=folder,
                env={
                    **os.environ,
                    "LOG_DIR": str(Path(folder) / "logs"),
                    "DATABASE_URL": f"sqlite:///{db}",
                    "PYTHONUTF8": "1",
                },
            ).stdout

        retry = run(choice="\n잘못된입력\n99\n Trial \n")
        assert retry.count("명령어를 입력하세요") == 3
        assert "판단 보류" in retry
        assert "usage:" not in run(choice="0\n")
        assert "usage:" not in run(choice="")
        assert not db.exists()
        assert not (Path(folder) / "logs").exists()
        assert "14개" in run("init")
        run("import")
        output = run(choice="2\n")
        assert "partial" in output and "대안 2개" in output
        rows = dict(line.split() for line in run("status").splitlines()[1:])
        assert rows["matches"] == "1건"
        assert rows["reports"] == "1건"
        log = next((Path(folder) / "logs").glob("analysis-*.log"))
        entry = json.loads(log.read_text("utf8"))
        assert entry["status"] == "partial" and entry["stage"] == "done"
        assert entry["elapsed_ms"] >= 0 and entry["run_id"] in output
