"""Label Studio 체력바 라벨 내보내기(JSON) → YOLO 학습 폴더 (Role A).

예시:
  python scripts/export_hp_bar_yolo.py <Label Studio 내보내기.json> --split-by fight
  python scripts/export_hp_bar_yolo.py export.json --val-sessions rec_A --test-sessions rec_B

결과 (기본 <artifact_root>/vision/datasets/hp_bars_v1/):
  images/{train,val,test}/*.jpg, labels/{train,val,test}/*.txt, dataset.yaml, manifest.json
- 그림은 Label Studio 폴더(--ls-root)에서 복사한다. 이름: <세션>__<원래 이름>.
- 학습에 안 쓴 경기가 하나면 --val-sessions 와 --test-sessions 에 같은 ID 를 적는다 (교전을 번갈아 나눔).
- 경기가 하나뿐이면 세션 단위로 나눌 수 없어 멈춘다. 그때만 --split-by fight (참고용 평가).
- 다른 플레이어가 보이는 그림이다. 로컬에만 두고 커밋·공유하지 않는다. 저장소 안이면 data/·artifacts/ 만 허용.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chronos.paths import artifact_root
from chronos.vision import hp_bar_shapes as shapes
from chronos.vision.hp_bar_dataset import (
    CLASSES,
    assign_splits,
    parse_task,
    yolo_lines,
)

SPLITS = ("train", "val", "test")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="체력바 라벨 → YOLO 폴더")
    p.add_argument("export_json", type=Path, help="Label Studio 내보내기 JSON")
    p.add_argument(
        "--name", default="hp_bars_v1", help="데이터셋 이름 (기본 hp_bars_v1)"
    )
    p.add_argument("--out", type=Path, help="저장 폴더 (기본 <artifact_root>/vision/datasets/<이름>)")  # fmt: skip
    p.add_argument("--ls-root", type=Path, default=ROOT / "data", help="Label Studio LOCAL_FILES_DOCUMENT_ROOT")  # fmt: skip
    p.add_argument("--split-by", choices=["session", "fight"], default="session")
    p.add_argument("--val-sessions", default="", help="검증 세션 ID (쉼표)")
    p.add_argument("--test-sessions", default="", help="평가 세션 ID (쉼표)")
    p.add_argument("--every", type=int, default=7, help="fight 나누기: 교전 n개마다 val·test 1개씩")  # fmt: skip
    p.add_argument(
        "--force", action="store_true", help="이미 있는 폴더를 지우고 다시 만듦"
    )
    return p.parse_args(argv)


def image_path(url: str, ls_root: Path) -> Path:
    rel = parse_qs(urlparse(url).query)["d"][0]
    return ls_root / rel


def out_allowed(out: Path) -> bool:
    if not out.is_relative_to(ROOT):
        return True
    return out.is_relative_to(ROOT / "data") or out.is_relative_to(ROOT / "artifacts")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    raw = args.export_json.read_bytes()
    tasks = json.loads(raw)
    out = (args.out or artifact_root() / "vision" / "datasets" / args.name).resolve()
    ls_root = args.ls_root.resolve()
    if not out_allowed(out):
        print(f"오류: 저장소 안에서는 data/ 나 artifacts/ 아래만 됩니다: {out}")
        return 2
    if out.exists() and any(out.iterdir()):
        if not args.force:
            print(f"오류: 이미 있음 (다시 만들려면 --force): {out}")
            return 2
        shutil.rmtree(out)

    parsed = [i for i in (parse_task(t) for t in tasks) if i is not None]
    skipped = Counter(i.skip_reason for i in parsed if i.skip_reason)
    images = [i for i in parsed if not i.skip_reason]
    sessions = sorted({i.session_id for i in images})
    val = {s for s in args.val_sessions.split(",") if s}
    test = {s for s in args.test_sessions.split(",") if s}
    if args.split_by == "session":
        unknown = (val | test) - set(sessions)
        if unknown:
            print(f"오류: 라벨에 없는 세션: {sorted(unknown)}")
            return 2
        if not val or not test or not (set(sessions) - val - test):
            print(
                f"오류: 세션 단위로 나누려면 학습·검증·평가 세션이 각각 하나 이상 필요 (지금 {len(sessions)}개: {sessions}). "
                "경기가 모자라면 --split-by fight (참고용)."
            )
            return 2
    split_of = assign_splits(
        images, by=args.split_by, val=val, test=test, every=args.every
    )

    for s in SPLITS:
        (out / "images" / s).mkdir(parents=True, exist_ok=True)
        (out / "labels" / s).mkdir(parents=True, exist_ok=True)
    stats = {s: {"images": 0, "empty_images": 0, "boxes": Counter(), "fights": set()} for s in SPLITS}  # fmt: skip
    for img in images:
        src = image_path(img.image, ls_root)
        if not src.is_file():
            print(f"오류: 그림 없음 {src}")
            return 2
        s = split_of[img.task_id]
        stem = f"{img.session_id}__{src.stem}"
        shutil.copy2(src, out / "images" / s / f"{stem}{src.suffix}")
        lines = yolo_lines(img)
        (out / "labels" / s / f"{stem}.txt").write_text("".join(f"{x}\n" for x in lines), encoding="utf-8")  # fmt: skip
        st = stats[s]
        st["images"] += 1
        st["empty_images"] += not lines
        st["boxes"].update(CLASSES[c] for c, _ in img.boxes)
        st["fights"].add(f"{img.session_id}/{img.fight_id}")

    # path 를 적지 않는다: Ultralytics 는 yaml 이 있는 폴더를 기준으로 찾으므로 폴더째 옮겨도 된다 (8.4.254 확인)
    yaml = ["# 체력바 YOLO 데이터셋 (로컬 전용, 공유 금지)"]
    yaml += [f"{s}: images/{s}" for s in SPLITS] + ["names:"]
    yaml += [f"  {n}: {c}" for n, c in enumerate(CLASSES)]
    (out / "dataset.yaml").write_text("\n".join(yaml) + "\n", encoding="utf-8")
    manifest = {
        "dataset": args.name,
        "created_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_export_sha256": hashlib.sha256(raw).hexdigest(),
        "classes": list(CLASSES),
        "sessions": sessions,
        "split": {
            "by": args.split_by,
            "val_sessions": sorted(val),
            "test_sessions": sorted(test),
            "every": args.every if args.split_by == "fight" else None,
            "warning": (
                "교전 단위: 같은 경기 프레임이 학습·평가에 섞여 점수가 부풀 수 있음 (참고용)"
                if args.split_by == "fight"
                else "검증·평가가 같은 경기의 다른 교전 (학습에는 없는 경기). 평가 점수가 조금 부풀 수 있음"
                if val & test
                else None
            ),
        },
        "counts": {
            s: {
                "images": v["images"],
                "empty_images": v["empty_images"],
                "boxes": dict(v["boxes"]),
                "fights": len(v["fights"]),
            }
            for s, v in stats.items()
        },
        "skipped_images": dict(skipped),
        "point_to_box": {
            "ref_width_px": shapes.REF_WIDTH_PX,
            "from_center_px": [
                shapes.P_LEFT,
                shapes.P_TOP,
                shapes.P_RIGHT,
                shapes.P_BOTTOM,
            ],
        },
        "data_policy": {
            "source": "본인 시점 녹화 (관전자 영상 아님)",
            "training": "배포 없는 로컬 개발 학습 (2026-12-23 결정, docs/vision/YOLO_MICRO_PLAN.md 2절)",
            "share_allowed": False,
            "contains_other_players": True,
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")  # fmt: skip
    for s in SPLITS:
        c = manifest["counts"][s]
        print(
            f"{s}: 그림 {c['images']}(빈 {c['empty_images']}) 교전 {c['fights']} 박스 {c['boxes']}"
        )
    if skipped:
        print("뺀 그림:", dict(skipped))
    if args.split_by == "fight":
        print(
            "주의: 교전 단위 나누기 (참고용 평가). 경기를 더 녹화하면 세션 단위로 다시 만들 것."
        )
    print("→", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
