"""같은 라벨로 색 규칙과 YOLO 체력바 탐지를 비교한다 (로컬 데이터 전용).

분석에 쓰는 값은 화면 속 인원수이므로 박스 정밀도·재현율과 함께 인원수가 맞은 비율도 잰다.
기준 점수(--conf)는 val 에서 정하고 test 는 마지막에 한 번만 본다.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from chronos.vision.yolo_health_bars import (
    SIDES,
    RuleScreenBarDetector,
    YoloScreenBarDetector,
)

MIN_IOU = 0.5


def iou(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return w * h / (area - w * h)


def match(truth, found):
    """겹침이 큰 쌍부터 하나씩 짝짓는다. 진영은 보지 않는다."""
    pairs = sorted(
        ((iou(t[1], f[1]), i, j) for i, t in enumerate(truth) for j, f in enumerate(found)),
        reverse=True,
    )  # fmt: skip
    out, used_t, used_f = [], set(), set()
    for score, i, j in pairs:
        if score >= MIN_IOU and i not in used_t and j not in used_f:
            out.append((i, j))
            used_t.add(i)
            used_f.add(j)
    return out


def read_truth(path, width, height):
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        c, x, y, w, h = map(float, line.split())
        box = ((x - w / 2) * width, (y - h / 2) * height,
               (x + w / 2) * width, (y + h / 2) * height)  # fmt: skip
        out.append((SIDES[int(c)], box))
    return out


def evaluate(detector, dataset, split):
    truth_n, found_n, hit, confused = Counter(), Counter(), Counter(), Counter()
    exact = Counter()
    images = sorted((dataset / "images" / split).glob("*.jpg"))
    if not images:
        raise SystemExit(f"그림 없음: {split}")
    for path in images:
        # cv2.imread 는 한글 경로를 못 읽는다
        frame = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        h, w = frame.shape[:2]
        truth = read_truth(dataset / "labels" / split / f"{path.stem}.txt", w, h)
        found = [(b.side, b.box) for b in detector.detect(frame)]
        truth_n.update(s for s, _ in truth)
        found_n.update(s for s, _ in found)
        for i, j in match(truth, found):
            t, f = truth[i][0], found[j][0]
            if t == f:
                hit[t] += 1
            else:
                confused[f"{t}->{f}"] += 1
        counts = [Counter(s for s, _ in rows) for rows in (truth, found)]
        for side in SIDES:
            exact[side] += counts[0][side] == counts[1][side]
        exact["all"] += counts[0] == counts[1]
    return {
        "detector": detector.name,
        "split": split,
        "images": len(images),
        "sides": {
            s: {
                "labels": truth_n[s],
                "precision": round(hit[s] / found_n[s], 3) if found_n[s] else None,
                "recall": round(hit[s] / truth_n[s], 3) if truth_n[s] else None,
                "count_exact": round(exact[s] / len(images), 3),
            }
            for s in SIDES
        },
        "all_counts_exact": round(exact["all"] / len(images), 3),
        "side_confusions": dict(confused),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dataset", type=Path, help="hp_bars_v1 폴더")
    ap.add_argument("--weights", type=Path)
    ap.add_argument("--split", choices=("val", "test"), default="val")
    ap.add_argument("--conf", type=float, nargs="+", default=[0.25])
    args = ap.parse_args()
    detectors = [RuleScreenBarDetector()]
    if args.weights:
        detectors += [
            YoloScreenBarDetector(args.weights, min_confidence=c) for c in args.conf
        ]
    for d in detectors:
        print(json.dumps(evaluate(d, args.dataset, args.split), ensure_ascii=False))


if __name__ == "__main__":
    main()
