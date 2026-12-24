"""코칭 정답표 만들기·비교·채점.

    python scripts/score_coach.py blank 결과.json --split tune --annotator B --output 정답_B.json
    python scripts/score_coach.py compare 정답_A.json 정답_B.json
    python scripts/score_coach.py score --result 결과.json --labels 정답.json [--result ... --labels ...]

결과.json 은 python -m chronos.pipeline.recorded <세션> --output 결과.json 으로 만든다.
"""

import argparse
import json
from pathlib import Path

from chronos.evaluation.coach_labels import (
    LabelSheet,
    blank_sheet,
    check_split,
    compare,
    score,
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sheet(path):
    return LabelSheet.model_validate(read(path))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("blank", help="AI 답을 뺀 빈 정답표")
    b.add_argument("result", type=Path)
    b.add_argument("--split", choices=("tune", "test"), required=True)
    b.add_argument("--annotator", required=True)
    b.add_argument("--output", type=Path, required=True)
    c = sub.add_parser("compare", help="두 사람의 답 비교")
    c.add_argument("labels", type=Path, nargs=2)
    s = sub.add_parser("score", help="분석 결과 채점")
    s.add_argument("--result", type=Path, action="append", required=True)
    s.add_argument("--labels", type=Path, action="append", required=True)
    args = ap.parse_args(argv)

    if args.command == "blank":
        if args.output.exists():
            ap.error("이미 있는 정답표는 덮어쓰지 않습니다")
        made = blank_sheet(read(args.result), args.split, args.annotator)
        args.output.write_text(
            json.dumps(made.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return 0
    if args.command == "compare":
        out = compare(*map(sheet, args.labels))
    else:
        if len(args.result) != len(args.labels):
            ap.error("--result 와 --labels 의 개수가 같아야 합니다")
        sheets = [sheet(p) for p in args.labels]
        check_split(sheets)
        pairs = list(zip(map(read, args.result), sheets, strict=True))
        # 조정용 점수와 평가용 점수를 섞지 않는다
        out = {
            split: score([p for p in pairs if p[1].split == split])
            for split in ("tune", "test")
            if any(x.split == split for x in sheets)
        }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
