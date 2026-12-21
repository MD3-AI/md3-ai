"""다른 폴더에서 메뉴와 명령행 실행을 검증한다."""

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
                    "DATABASE_URL": f"sqlite:///{db}",
                    "PYTHONUTF8": "1",
                },
            ).stdout

        assert "판단 보류" in run("trial")
        assert not db.exists()
        assert "9개" in run("init")
        run("import")
        output = run(choice="2\n")
        assert "partial" in output and "대안 2개" in output
        rows = dict(line.split() for line in run("status").splitlines()[1:])
        assert rows["matches"] == "1건"
        assert rows["reports"] == "1건"
