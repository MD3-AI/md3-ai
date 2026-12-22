"""미니맵 고리 탐지(minimap_ring)를 사람이 찍은 정답 점으로 채점하는 명령.

무엇을 재나:
  정답 점(아이콘 중심)과 탐지 점을 가까운 쌍부터 1:1 로 짝짓고(기본 13.5px 이내 = 아이콘 반지름),
  재현율(정답 중 찾은 비율)·정밀도(찾은 것 중 맞은 비율)·F1, 혼자/겹친 아이콘별·팀 색별 재현율,
  그림별 파랑(적) 개수를 정답과 비교한 결과(같음/적게/많이)를 출력한다.

데이터 나누기 (--split):
  tune = 설정을 고를 때 쓴 그림: 한타 번호가 홀수인 장면 + 짝수 분의 일반(균등 간격) 장면
  hold = 설정 고르기에 안 쓴 나머지 그림 → 성능은 이쪽 숫자로 보고한다
  같은 한타의 그림은 항상 같은 쪽에 들어간다.

예시 (저장소 루트 기준):
  python scripts/eval_minimap_ring.py --split hold
  python scripts/eval_minimap_ring.py --split all --json-out artifacts/eval/ring_v1_all.json

정답·이미지는 data/ 아래(로컬 전용)에 있다. 결과 JSON 에는 그림 이름과 숫자만 들어간다.
실험 기록: docs/vision/experiments/2026-12-21_minimap_ring_v1.md
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chronos.paths import project_path
from chronos.vision.labels import BLUE_CHAMPION, RED_CHAMPION
from chronos.vision.minimap_ring import (
    RingDetectorParams,
    detect_champion_icons,
)
from chronos.vision.point_eval import (
    LabeledPoint,
    count_comparison,
    evaluate_points,
)

DEFAULT_SET = "data/processed/label_candidates/KR-8501395265_red"
DEFAULT_LABELS = "data/processed/labels/KR-8501395265_red/eval40_points_v1.json"


def scene_split(reason: str, video_time_s: float) -> str:
    """장면 종류로 tune/hold 를 정한다 (같은 한타는 같은 쪽).

    reason 예: 'fight_07' (7번 한타), 'uniform_60s' (60초 간격 일반 장면)
    """
    m = re.fullmatch(r"fight_(\d+)", reason)
    if m:
        return "tune" if int(m.group(1)) % 2 == 1 else "hold"
    if reason.startswith("uniform"):
        minute = int(video_time_s // 60)
        return "tune" if minute % 2 == 0 else "hold"
    raise ValueError(f"unknown scene reason: {reason!r}")


def load_labels(path: Path) -> tuple[dict[str, list[LabeledPoint]], float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    gt = {
        name: [LabeledPoint(p["cx"], p["cy"], p["label"]) for p in pts]
        for name, pts in data["images"].items()
    }
    return gt, float(data.get("icon_diameter_px", 27.0))


def load_splits(index_csv: Path) -> dict[str, str]:
    with index_csv.open(encoding="utf-8") as f:
        return {
            r["file"]: scene_split(r["reason"], float(r["video_time_s"]))
            for r in csv.DictReader(f)
        }


def detect_all(
    images_dir: Path, names: list[str], params: RingDetectorParams | None
) -> dict[str, list[LabeledPoint]]:
    pred: dict[str, list[LabeledPoint]] = {}
    for name in names:
        img = cv2.imread(str(images_dir / f"{name}.png"))
        if img is None:
            raise FileNotFoundError(images_dir / f"{name}.png")
        # 미니맵 크기가 설정 기준(257px)과 다르면 반지름을 비례해서 바꾼다
        p = params or RingDetectorParams()
        p = p.scale_for_minimap_width(img.shape[1])
        pred[name] = [
            LabeledPoint(c.cx, c.cy, c.label) for c in detect_champion_icons(img, p)
        ]
    return pred


def summarize(gt, pred, names, max_dist, overlap_dist) -> dict:
    res = evaluate_points(
        gt, pred, max_dist_px=max_dist, overlap_dist_px=overlap_dist, images=names
    )
    blue = count_comparison(gt, pred, label=BLUE_CHAMPION, images=names)
    groups = ("single", "overlap", RED_CHAMPION, BLUE_CHAMPION)
    return {
        "images": len(names),
        "gt_points": res.tp + res.fn,
        "pred_points": res.tp + res.fp,
        "tp": res.tp,
        "fp": res.fp,
        "fn": res.fn,
        "recall": round(res.recall, 3),
        "precision": round(res.precision, 3),
        "f1": round(res.f1, 3),
        "label_accuracy": round(res.label_accuracy, 3),
        "group_recall": {g: round(res.group_recall(g), 3) for g in groups},
        "group_counts": {g: list(res.recall_groups.get(g, [0, 0])) for g in groups},
        "blue_count_vs_gt": {k: len(v) for k, v in blue.items()},
        "blue_over_images": blue["over"],
    }


def print_summary(title: str, s: dict) -> None:
    g = s["group_recall"]
    b = s["blue_count_vs_gt"]
    print(
        f"== {title}: {s['images']}장, 정답 {s['gt_points']}개, 탐지 {s['pred_points']}개"
    )
    print(
        f"   재현율 {s['recall']:.2f}  정밀도 {s['precision']:.2f}  F1 {s['f1']:.2f}"
        f"  팀 색 일치 {s['label_accuracy']:.2f}"
    )
    print(
        f"   혼자 {g['single']:.2f}  겹침 {g['overlap']:.2f}"
        f"  빨강 {g[RED_CHAMPION]:.2f}  파랑 {g[BLUE_CHAMPION]:.2f}"
    )
    print(
        f"   그림별 파랑(적) 수: 같음 {b['same']}  적게 {b['under']}  많이 {b['over']}"
        + (f"  (많이 센 그림: {', '.join(s['blue_over_images'])})" if b["over"] else "")
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="미니맵 고리 탐지 채점 (정답 점 기준)")
    p.add_argument("--labels", default=DEFAULT_LABELS, help="정답 점 JSON")
    p.add_argument(
        "--images-dir", default=f"{DEFAULT_SET}/minimap", help="미니맵 PNG 폴더"
    )
    p.add_argument(
        "--index",
        default=f"{DEFAULT_SET}/index.csv",
        help="장면 목록 (tune/hold 구분용)",
    )
    p.add_argument(
        "--split",
        choices=("all", "tune", "hold", "each"),
        default="each",
        help="채점할 그림 묶음 (기본 each = 셋 다 출력)",
    )
    p.add_argument(
        "--max-dist",
        type=float,
        default=None,
        help="짝짓기 최대 거리 px (기본: 아이콘 지름의 절반)",
    )
    p.add_argument(
        "--overlap-dist",
        type=float,
        default=None,
        help="'겹친 아이콘' 기준 거리 px (기본: 아이콘 지름)",
    )
    p.add_argument("--json-out", default=None, help="결과를 JSON 으로 저장할 경로")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    gt, diameter = load_labels(project_path(args.labels))
    splits = load_splits(project_path(args.index))
    missing = sorted(set(gt) - set(splits))
    if missing:
        raise SystemExit(f"장면 목록에 없는 정답 그림: {missing}")
    max_dist = args.max_dist or diameter / 2
    overlap_dist = args.overlap_dist or diameter

    names_all = sorted(gt)
    pred = detect_all(project_path(args.images_dir), names_all, None)
    wanted = ("all", "tune", "hold") if args.split == "each" else (args.split,)
    report = {
        "detector": "minimap_ring",
        "params": RingDetectorParams().__dict__,
        "labels": args.labels,
        "max_dist_px": max_dist,
        "overlap_dist_px": overlap_dist,
        "results": {},
    }
    for split in wanted:
        names = (
            names_all
            if split == "all"
            else [n for n in names_all if splits[n] == split]
        )
        s = summarize(gt, pred, names, max_dist, overlap_dist)
        report["results"][split] = s
        print_summary(split, s)

    if args.json_out:
        out = project_path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
