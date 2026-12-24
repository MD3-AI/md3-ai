"""한타 프레임 고르기 테스트. 가짜 이벤트·합성 영상만 쓴다 (실제 경기 아님)."""

import csv
import importlib.util
import json

import cv2
import numpy as np
import pytest

from chronos.paths import ROOT
from chronos.recording.timeline import SessionTimeline
from chronos.vision.fight_frames import (
    FightParams,
    group_fights,
    plan_frames,
    read_kills,
)
from chronos.vision.hp_bar_shapes import box_from_point


def _kill(eid, game_s, victim="blue", assists=1):
    return {
        "t_ms": 1000 + round(game_s * 1000), "kind": "event", "event_id": eid,
        "event_name": "ChampionKill", "event_time_ms": round(game_s * 1000),
        "payload": {"killer": {"champion": "Alpha", "team": "red"},
                    "victim": {"champion": "Bravo", "team": victim},
                    "assisters": [{"champion": "C", "team": "red"}] * assists},
    }  # fmt: skip


def _write_events(d, lines):
    d.mkdir(parents=True, exist_ok=True)
    (d / "game_events.jsonl").write_text(
        "".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8"
    )


def test_kills_grouped_into_fights_and_frames_planned(tmp_path):
    d = tmp_path / "rec_x"
    other = {"t_ms": 5, "kind": "event", "event_id": 0, "event_name": "GameStart",
             "event_time_ms": 0, "payload": {}}  # fmt: skip
    _write_events(d, [other, _kill(2, 60.0), _kill(3, 70.0, "red", 3), _kill(4, 200.0)])
    kills = read_kills(d)
    assert [k.event_id for k in kills] == [2, 3, 4]
    fights = group_fights(kills)
    assert [len(f.kills) for f in fights] == [2, 1]
    assert fights[0].summary()["victims_by_team"] == {"blue": 1, "red": 1}
    assert fights[0].summary()["max_participants"] == 4
    assert [f.fight_id for f in group_fights(kills, FightParams(min_kills=2))] == [
        "fight_001"
    ]

    tl = SessionTimeline.from_pairs([(v, v - 5000) for v in range(6000, 300_000, 1000)])
    plan = plan_frames(fights[:1], tl)
    # 50초 ~ 73초, 0.5초 간격
    assert plan[0].game_time_ms == 50_000 and plan[-1].game_time_ms == 73_000
    assert len(plan) == 47
    assert plan[0].video_time_ms == 55_000
    assert {r.phase for r in plan} == {"before_first_kill", "during", "after_last_kill"}
    assert plan[20].rel_first_kill_ms == 0 and plan[20].phase == "during"


def test_script_saves_frames_csv_and_manifest(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "extract_fight_frames", ROOT / "scripts" / "extract_fight_frames.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    root = tmp_path / "data"
    d = root / "recordings" / "rec_fight"
    # 게임 시각 = t_ms - 1000, 영상 시작 t=0 → 게임 = 영상 - 1000
    lines = [{"t_ms": t, "kind": "game_time", "game_time_ms": t - 1000}
             for t in range(2000, 40_000, 1000)]  # fmt: skip
    lines += [_kill(1, 20.0)]
    lines[-1]["t_ms"] = 21_500
    lines.sort(key=lambda x: x["t_ms"])
    _write_events(d, lines)
    vw = cv2.VideoWriter(
        str(d / "video.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 180)
    )
    for i in range(400):  # 40초
        vw.write(np.full((180, 320, 3), i % 255, np.uint8))
    vw.release()
    (d / "clock.jsonl").write_text("", encoding="utf-8")
    session = {
        "schema_version": "rec-0.2", "session_id": "rec_fight", "status": "completed",
        "recorder_version": "test", "config_hash": "x",
        "started_at_utc": "2000-01-01T00:00:00Z", "ended_at_utc": "2000-01-01T00:01:00Z",
        "game": {"player_team": "red"},
        "video": {"relative_path": "recordings/rec_fight/video.mp4", "capture_method": "fake",
                  "encoder": "x", "width": 320, "height": 180, "fps": 10.0,
                  "capture_region_px": [0, 0, 320, 180], "video_start_t_ms": 0,
                  "duration_ms": 40_000},
        "inputs": {"enabled": False},
        "game_events": {"enabled": True,
                        "relative_path": "recordings/rec_fight/game_events.jsonl"},
        "sync": {"relative_path": "recordings/rec_fight/clock.jsonl", "status": "unaligned"},
    }  # fmt: skip
    (d / "session.json").write_text(json.dumps(session), encoding="utf-8")

    # 시간 맞추기 전이면 멈춘다
    assert mod.main([str(d)]) == 2
    from chronos.recording.timeline import apply_to_session

    apply_to_session(d, write=True)
    assert mod.main([str(d), "--detect"]) == 0

    out = root / "vision" / "fight_frames" / "rec_fight"
    rows = list(csv.DictReader((out / "frames.csv").open(encoding="utf-8")))
    assert len(rows) == 27  # 10초 전 ~ 3초 후, 0.5초 간격
    assert (
        rows[0]["game_time_ms"] == "10000"
        and rows[0]["requested_video_time_ms"] == "11000"
    )
    assert all(r["status"] == "ok" and (out / r["file"]).is_file() for r in rows)
    assert rows[0]["hp_bars_self"] == "0"  # 단색 화면이라 체력바 없음
    assert rows[0]["hp_bars_ally"] == "0" and rows[0]["hp_bars_enemy"] == "0"
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert m["session_id"] == "rec_fight" and m["frames_saved"] == 27
    assert m["data_policy"]["share_allowed"] is False


def test_label_task_maker_selects_evenly_and_prefills_boxes(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "make_hp_bar_label_tasks", ROOT / "scripts" / "make_hp_bar_label_tasks.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = [{"status": "ok", "file": f"f{i}.jpg"} for i in range(10)]
    rows.append({"status": "out_of_range", "file": ""})
    assert [r["file"] for r in mod.select_rows(rows, 4)] == [
        "f0.jpg",
        "f2.jpg",
        "f5.jpg",
        "f7.jpg",
    ]
    assert len(mod.select_rows(rows, 50)) == 10

    # 합성 프레임 하나: 초록(나) 체력바 + 레벨 상자
    src = tmp_path / "frames"
    (src / "fight_001").mkdir(parents=True)
    img = np.full((1080, 1920, 3), (95, 100, 105), np.uint8)
    cv2.rectangle(img, (770, 394), (908, 416), (12, 12, 12), -1)
    cv2.putText(
        img, "11", (772, 409), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1
    )
    cv2.rectangle(img, (800, 400), (870, 410), (60, 150, 90), -1)
    cv2.imwrite(str(src / "fight_001" / "a.png"), img)
    (src / "manifest.json").write_text(
        json.dumps({"session_id": "rec_t"}), encoding="utf-8"
    )
    with (src / "frames.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["file", "fight_id", "game_time_ms", "phase",
                                           "rel_first_kill_ms", "status"])  # fmt: skip
        w.writeheader()
        w.writerow({"file": "fight_001/a.png", "fight_id": "fight_001", "game_time_ms": 1000,
                    "phase": "during", "rel_first_kill_ms": 0, "status": "ok"})  # fmt: skip
    ls_root = tmp_path / "data"
    assert mod.main([str(src), "--ls-root", str(ls_root), "--shape", "box"]) == 0
    out = ls_root / "processed" / "label_candidates" / "hp_bars" / "rec_t"
    tasks = json.loads((out / "tasks.json").read_text(encoding="utf-8"))
    assert tasks[0]["data"]["image"] == (
        "/data/local-files/?d=processed/label_candidates/hp_bars/rec_t/a.png"
    )
    res = tasks[0]["predictions"][0]["result"]
    assert [r["value"]["rectanglelabels"] for r in res] == [["self_hp_bar"]]
    v = res[0]["value"]
    # 박스가 레벨 상자(왼쪽)부터 틀 끝(오른쪽)까지 감싼다
    assert v["x"] * 1920 / 100 < 772 and (v["x"] + v["width"]) * 1920 / 100 > 905
    # 기본(점): 체력 줄 가운데 한 점 → 같은 박스로 되돌아간다
    assert mod.main([str(src), "--ls-root", str(ls_root)]) == 0
    tasks = json.loads((out / "tasks.json").read_text(encoding="utf-8"))
    pred = tasks[0]["predictions"][0]
    assert pred["model_version"] == "hp_bar_rule_pov_v1_point"
    pt = pred["result"][0]
    assert pt["type"] == "keypointlabels" and pt["from_name"] == "point"
    assert pt["value"]["keypointlabels"] == ["self_hp_bar"]
    cx, cy = pt["value"]["x"] * 1920 / 100, pt["value"]["y"] * 1080 / 100
    assert 800 < cx < 908 and 400 <= cy <= 410
    x0, _, x1, _ = box_from_point(cx, cy, 1920, 1080)
    assert x0 == pytest.approx(v["x"] * 1920 / 100)
    assert x1 == pytest.approx((v["x"] + v["width"]) * 1920 / 100)
    # Label Studio 폴더 밖으로 복사하라고 하면 거절
    assert (
        mod.main([str(src), "--ls-root", str(ls_root), "--out", str(tmp_path / "x")])
        == 2
    )
