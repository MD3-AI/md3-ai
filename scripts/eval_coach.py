"""로컬 코칭 API의 응답 검증과 지연 측정. 실제 영상·계정은 사용하지 않는다."""

import argparse
import json
from datetime import UTC, datetime
from time import perf_counter, sleep

from fastapi.testclient import TestClient

from chronos.api.clip_coach import CANDIDATES, DRILLS, SCENARIOS
from chronos.api.main import create_app


def evaluate(client, cycle):
    cases = [(answer, ctx) for answer in SCENARIOS for ctx in ("safe", "risk")]
    shift = cycle % len(cases)
    for answer, ctx in cases[shift:] + cases[:shift]:
        payload = {
            "kind": SCENARIOS[answer][0],
            "start": 15,
            "answer": answer,
            "context": ctx,
        }
        started = perf_counter()
        response = client.post("/coach/clip", json=payload)
        elapsed = round((perf_counter() - started) * 1000)
        response.raise_for_status()
        data = response.json()
        allowed = CANDIDATES[answer][ctx]
        if data["drill"] not in [DRILLS[k] for k in allowed]:
            raise ValueError("허용되지 않은 과제")
        trace = data["trace"]
        if trace["mode"] == "local_order" and (
            trace["first_action"] not in allowed
            or data["drill"] != DRILLS[trace["first_action"]]
        ):
            raise ValueError("선택 기록 불일치")
        yield {
            "at": datetime.now(UTC).isoformat(),
            "cycle": cycle,
            "answer": answer,
            "context": ctx,
            "request_ms": elapsed,
            **trace,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=1)
    parser.add_argument(
        "--interval", type=float, default=180, help="각 회차 시작 사이 초"
    )
    args = parser.parse_args()
    if not 1 <= args.cycles <= 20 or args.interval < 0:
        parser.error("회차 1~20, 간격 0 이상")
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    started = perf_counter()
    try:
        for cycle in range(args.cycles):
            sleep(max(0, started + cycle * args.interval - perf_counter()))
            for row in evaluate(client, cycle):
                print(json.dumps(row), flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    main()
