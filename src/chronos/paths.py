"""사용자 계정이나 터미널 위치에 의존하지 않는 저장소 경로."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


def project_path(value: str | Path) -> Path:
    """상대 경로의 기준은 저장소 루트다. 직접 지정한 절대 경로도 허용한다."""
    return ROOT / Path(value).expanduser()


def artifact_root() -> Path:
    return project_path(os.getenv("ARTIFACT_ROOT") or "artifacts")
