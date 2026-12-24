"""한타 프레임 → Label Studio 체력바 라벨링 작업 파일 (규칙 결과를 미리 채움, Role A).

하는 일:
1. scripts/extract_fight_frames.py 로 뽑은 폴더(frames.csv)에서 프레임을 고르게 고른다
   (기본 300장, 같은 교전 안에서 약 3초 간격이 되도록 n장마다 1장).
2. 고른 그림을 Label Studio 가 보여 줄 수 있는 폴더(--ls-root 아래)로 복사한다.
3. 본인 시점 체력바 규칙(scheme="pov")으로 초안을 미리 채운 작업 파일(tasks.json)을 만든다.
   기본은 체력바 가운데 점(--shape point, 한 번 클릭 라벨링), --shape box 면 틀 박스.
   점은 내보낼 때 chronos.vision.hp_bar_shapes 로 고정 크기 박스가 된다.
   초안은 정답이 아니다 (predictions). 사람이 고친다.

예시:
  python scripts/make_hp_bar_label_tasks.py <artifact_root>/vision/fight_frames/rec_... --target 300

결과 (기본): <저장소>/data/processed/label_candidates/hp_bars/<세션>/ 에 그림·tasks.json·selection.csv
  data/ 는 Git 제외 폴더다. Label Studio 는 LOCAL_FILES_DOCUMENT_ROOT=<저장소>/data 로 켜야 그림이 보인다.
라벨 설정: docs/vision/labelstudio_hp_bars.xml · 기준: docs/vision/HP_BAR_LABELING_GUIDE.md
주의: 그림에 다른 플레이어 닉네임이 보일 수 있다. 커밋·공유하지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chronos.vision.health_bars import (
    HealthBar,
    detect_health_bars,
)
from chronos.vision.hp_bar_shapes import box_from_fill, point_from_fill

MODEL_VERSION = {"box": "hp_bar_rule_pov_v1", "point": "hp_bar_rule_pov_v1_point"}
POINT_SIZE_PCT = 0.25  # 점 표시 크기 (그림 너비 대비 %)
LABEL_BY_SIDE = {"self": "self_hp_bar", "ally": "ally_hp_bar", "enemy": "enemy_hp_bar"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="체력바 라벨링 작업 파일 만들기")
    p.add_argument("frames_dir", type=Path, help="extract_fight_frames 결과 폴더")
    p.add_argument("--target", type=int, default=300, help="고를 장 수 (기본 300)")
    p.add_argument(
        "--ls-root",
        type=Path,
        default=ROOT / "data",
        help="Label Studio LOCAL_FILES_DOCUMENT_ROOT (기본 <저장소>/data)",
    )
    p.add_argument(
        "--shape",
        choices=["point", "box"],
        default="point",
        help="초안 모양 (기본 point)",
    )
    p.add_argument("--out", type=Path, help="복사할 폴더 (기본 <ls-root>/processed/label_candidates/hp_bars/<세션>)")  # fmt: skip
    return p.parse_args(argv)


def bar_box(b: HealthBar, width: int, height: int) -> dict:
    """체력바 → Label Studio 사각형 (그림 대비 %)."""
    x0, y0, x1, y1 = box_from_fill(b.x, b.y, b.h, width, height)
    return {
        "x": 100 * x0 / width,
        "y": 100 * y0 / height,
        "width": 100 * (x1 - x0) / width,
        "height": 100 * (y1 - y0) / height,
        "rotation": 0,
    }


def bar_point(b: HealthBar, width: int, height: int) -> dict:
    """체력바 → Label Studio 점 (체력 줄 가운데, 그림 대비 %)."""
    cx, cy = point_from_fill(b.x, b.y, b.h, width)
    return {"x": 100 * cx / width, "y": 100 * cy / height, "width": POINT_SIZE_PCT}


def region(b: HealthBar, i: int, width: int, height: int, shape: str) -> dict:
    """규칙 결과 1개 → Label Studio 초안 영역."""
    label = [LABEL_BY_SIDE[b.side]]
    if shape == "point":
        name, kind, value = "point", "keypointlabels", bar_point(b, width, height)
    else:
        name, kind, value = "label", "rectanglelabels", bar_box(b, width, height)
    return {
        "id": f"r{i}",
        "from_name": name,
        "to_name": "image",
        "type": kind,
        "original_width": width,
        "original_height": height,
        "value": {**value, kind: label},
    }


def select_rows(rows: list[dict], target: int) -> list[dict]:
    """저장된 프레임에서 같은 간격으로 target 장 (교전·처치 전후가 고르게 섞인다)."""
    ok = [r for r in rows if r["status"] == "ok" and r["file"]]
    n = min(max(0, target), len(ok))
    return [ok[i * len(ok) // n] for i in range(n)] if n else []


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    src: Path = args.frames_dir.resolve()
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    sid = manifest["session_id"]
    ls_root: Path = args.ls_root.resolve()
    out: Path = (
        args.out or ls_root / "processed" / "label_candidates" / "hp_bars" / sid
    ).resolve()
    if not out.is_relative_to(ls_root):
        print(
            f"오류: --out 은 --ls-root({ls_root}) 안이어야 Label Studio 가 그림을 보여 줄 수 있음"
        )
        return 2
    out.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader((src / "frames.csv").open(encoding="utf-8")))
    picked = select_rows(rows, args.target)

    tasks, sel, n_boxes = [], [], 0
    for r in picked:
        name = Path(r["file"]).name
        shutil.copy2(src / r["file"], out / name)
        img = cv2.imread(str(out / name))
        h, w = img.shape[:2]
        bars = detect_health_bars(img, scheme="pov")
        result = [
            region(b, i, w, h, args.shape)
            for i, b in enumerate(bars)
            if b.side in LABEL_BY_SIDE
        ]
        n_boxes += len(result)
        rel = (out / name).relative_to(ls_root).as_posix()
        meta = {
            "file": name,
            "session_id": sid,  # 학습·평가 나누기 단위
            "fight_id": r["fight_id"],
            "game_time_ms": int(r["game_time_ms"]),
            "phase": r["phase"],
            "rel_first_kill_ms": int(r["rel_first_kill_ms"]),
        }
        tasks.append(
            {
                "data": {"image": f"/data/local-files/?d={rel}", **meta},
                "predictions": [
                    {"model_version": MODEL_VERSION[args.shape], "result": result}
                ],
            }
        )
        sel.append({**meta, "rule_boxes": len(result)})

    (out / "tasks.json").write_text(
        json.dumps(tasks, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    with (out / "selection.csv").open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(sel[0].keys()) if sel else ["file"])
        wr.writeheader()
        wr.writerows(sel)
    print(f"{sid}: {len(tasks)}장 선택, 미리 채운 박스 {n_boxes}개 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
