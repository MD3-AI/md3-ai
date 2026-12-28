"""체력바 라벨 → YOLO 변환 시험. 직접 만든 가짜 Label Studio 내보내기만 쓴다."""

import importlib.util
import json

import cv2
import numpy as np
import pytest

from chronos.paths import ROOT
from chronos.vision.hp_bar_dataset import assign_splits, parse_task, yolo_lines
from chronos.vision.hp_bar_shapes import box_from_point

W, H = 1920, 1080


def _point(x, y, label):
    return {"type": "keypointlabels", "original_width": W, "original_height": H,
            "value": {"x": 100 * x / W, "y": 100 * y / H, "width": 0.25, "keypointlabels": [label]}}  # fmt: skip


def _rect(x, y, w, h, label):
    return {"type": "rectanglelabels", "original_width": W, "original_height": H,
            "value": {"x": 100 * x / W, "y": 100 * y / H, "width": 100 * w / W,
                      "height": 100 * h / H, "rectanglelabels": [label]}}  # fmt: skip


def _task(tid, result, fight="fight_001", session="rec_t", cancelled=False):
    return {
        "id": tid,
        "data": {
            "image": f"/data/local-files/?d=img/{tid}.jpg",
            "session_id": session,
            "fight_id": fight,
        },
        "annotations": [{"result": result, "was_cancelled": cancelled}],
    }


def test_parse_points_rects_and_aliases():
    img = parse_task(_task(1, [_point(600, 400, "나"), _rect(100, 200, 144, 22, "enemy_hp_bar"),
                               _point(900, 500, "팀")]))  # fmt: skip
    assert [c for c, _ in img.boxes] == [0, 2, 1]
    assert img.boxes[0][1] == pytest.approx(box_from_point(600, 400, W, H))
    lines = yolo_lines(img)
    cls, cx, _cy, _bw, bh = lines[1].split()
    assert cls == "2" and float(cx) == pytest.approx(172 / W, abs=1e-6)
    assert float(bh) == pytest.approx(22 / H, abs=1e-6)
    assert img.skip_reason is None


def test_skips_unknown_not_in_game_cancelled_and_unlabeled():
    assert (
        parse_task(_task(1, [_point(5, 5, "모름")])).skip_reason
        == "label:unknown_hp_bar"
    )
    flag = {"type": "choices", "value": {"choices": ["not_in_game"]}}
    assert parse_task(_task(2, [flag])).skip_reason == "not_in_game"
    assert parse_task(_task(3, [_point(600, 400, "나")], cancelled=True)) is None
    assert parse_task({"id": 4, "data": {"image": "x"}, "annotations": []}) is None
    # 빈 라벨 = 체력바 없는 그림 (빈 txt)
    empty = parse_task(_task(5, []))
    assert empty.skip_reason is None and yolo_lines(empty) == []


def test_assign_splits_by_session_and_fight():
    imgs = [parse_task(_task(i, [], fight=f"fight_{i:03d}", session=s))
            for i, s in enumerate(["a", "a", "b", "c"])]  # fmt: skip
    got = assign_splits(imgs, by="session", val={"b"}, test={"c"})
    assert got == {0: "train", 1: "train", 2: "val", 3: "test"}
    imgs = [parse_task(_task(i, [], fight=f"fight_{i:03d}")) for i in range(14)]
    got = assign_splits(imgs, by="fight", every=7)
    assert [got[i] for i in range(7)] == ["train"] * 3 + ["val"] + ["train"] * 2 + [
        "test"
    ]
    with pytest.raises(ValueError):
        assign_splits(imgs, by="frame")


def test_assign_splits_shares_unseen_session_by_fight():
    imgs = [parse_task(_task(i, [], fight=f"fight_{i // 2:03d}", session="new" if i < 8 else "old"))
            for i in range(10)]  # fmt: skip
    got = assign_splits(imgs, by="session", val={"new"}, test={"new"})
    # 같은 교전은 한쪽에만, 학습에는 그 경기가 없다
    assert [got[i] for i in range(8)] == ["val"] * 2 + ["test"] * 2 + ["val"] * 2 + ["test"] * 2  # fmt: skip
    assert got[8] == got[9] == "train"


def test_assign_splits_rejects_duplicate_task_ids():
    imgs = [parse_task(_task(1, [], session=s)) for s in ("a", "b")]
    with pytest.raises(ValueError, match="task_id"):
        assign_splits(imgs, by="session", val={"b"})


def test_export_script_writes_yolo_folder(tmp_path):
    spec = importlib.util.spec_from_file_location("export_hp_bar_yolo", ROOT / "scripts" / "export_hp_bar_yolo.py")  # fmt: skip
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ls_root = tmp_path / "ls"
    (ls_root / "img").mkdir(parents=True)
    tasks = []
    for i in range(7):
        cv2.imwrite(str(ls_root / "img" / f"{i}.jpg"), np.zeros((H, W, 3), np.uint8))
        tasks.append(
            _task(i, [_point(600, 400, "나")] if i % 2 else [], fight=f"fight_{i:03d}")
        )
    export = tmp_path / "export.json"
    export.write_text(json.dumps(tasks), encoding="utf-8")
    out = tmp_path / "ds"
    base = [str(export), "--ls-root", str(ls_root), "--out", str(out)]
    # 경기 하나뿐이면 세션 단위 나누기는 거절
    assert mod.main(base) == 2
    assert mod.main([*base, "--split-by", "fight"]) == 0
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert m["counts"]["train"]["images"] == 5 and m["counts"]["val"]["images"] == 1
    assert m["data_policy"]["share_allowed"] is False and m["split"]["warning"]
    lab = (out / "labels" / "val" / "rec_t__3.txt").read_text(encoding="utf-8").split()
    assert lab[0] == "0" and len(lab) == 5
    assert (out / "images" / "test" / "rec_t__6.jpg").is_file()
    y = (out / "dataset.yaml").read_text(encoding="utf-8")
    assert "names:" in y and "path:" not in y  # 폴더째 옮겨도 되게 경로를 적지 않음
    # 다시 만들려면 --force, 저장소 안 Git 추적 폴더는 거절
    assert mod.main([*base, "--split-by", "fight"]) == 2
    assert mod.main([*base, "--split-by", "fight", "--force"]) == 0
    assert mod.main([str(export), "--ls-root", str(ls_root), "--out", str(ROOT / "docs" / "x"),
                     "--split-by", "fight"]) == 2  # fmt: skip
