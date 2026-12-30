"""사망 장면 조언 검사기의 고정 평가. 모델 호출과 실제 경기 데이터는 사용하지 않는다."""

import argparse
import json

from chronos.agents.scene_coach import check
from chronos.paths import ROOT

FIXTURE = ROOT / "tests/fixtures/scene_coach_v1.json"


def evaluate(data: dict) -> list[dict]:
    rows = []
    for case in data["cases"]:
        _, errors = check(
            json.dumps(case["answer"], ensure_ascii=False),
            data["scene"],
            data["names"],
            list(case.get("lessons", {})),
            case.get("earlier", []),
            case.get("principles", {}),
        )
        expected = case["accept"]
        actual = not errors
        rows.append(
            {
                "id": case["id"],
                "expected": expected,
                "accepted": actual,
                "errors": errors,
                "reason": case["reason"],
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="사례별 결과 출력")
    parser.add_argument(
        "--strict", action="store_true", help="기대값과 다르면 종료 코드 1"
    )
    args = parser.parse_args()
    rows = evaluate(json.loads(FIXTURE.read_text(encoding="utf8")))
    misses = [r for r in rows if r["accepted"] != r["expected"]]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for expected, label in [(True, "정상 허용"), (False, "오류 차단")]:
            group = [r for r in rows if r["expected"] == expected]
            correct = sum(r["accepted"] == expected for r in group)
            print(f"{label} {correct}/{len(group)}")
        for row in misses:
            kind = "잘못 차단" if row["expected"] else "잘못 허용"
            print(kind, row["id"], row["reason"], *row["errors"])
    if args.strict and misses:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
