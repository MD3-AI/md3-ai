"""분석 기록에 원본 입력과 예외 메시지를 남기지 않는다."""

import json
import logging
from datetime import UTC, datetime
from time import perf_counter

from yaml import YAMLError

from chronos.api.settings import settings
from chronos.paths import project_path


def record_run(run_id: str, state: dict, started: float) -> None:
    now = datetime.now(UTC)
    entry = {
        "time": now.isoformat(),
        "run_id": run_id,
        "status": state["status"],
        "stage": state["stage"],
        "elapsed_ms": round((perf_counter() - started) * 1000),
        "error": state.get("error"),
    }
    try:
        folder = project_path(settings().log_dir)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"analysis-{now.date()}.log").open(
            "a", encoding="utf8"
        ) as stream:
            stream.write(json.dumps(entry) + "\n")
    except (OSError, ValueError, YAMLError):
        logging.getLogger(__name__).warning("분석 로그 저장 실패 run_id=%s", run_id)
