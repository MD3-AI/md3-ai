"""하이라이트 고르기와 자르기 시험 (합성 자료만 사용)."""

import json
import shutil
import subprocess
from itertools import pairwise

import pytest

from chronos.recording.canvas import FPS, Hands
from chronos.recording.effects import INTRO, OUTRO, Kill, Scene, plan, render, streaks
from chronos.recording.highlights import (
    NamedKill,
    best_last,
    cuts,
    find_highlights,
    game_stats,
    pick_top,
    read_moments,
    timeline_objectives,
)


def kill(s, killer, victim, *helpers):
    return NamedKill(s * 1000, killer, victim, frozenset(helpers))


def test_only_scenes_where_i_did_something():
    kills = [
        kill(10, "나", "적1"),  # 1:1 솔로킬: 합의한 기준에 없음
        kill(100, "적1", "나", "적2"),  # 죽기만 함
        kill(200, "팀1", "적1", "팀2"),  # 관여 안 함
        kill(300, "나", "적1", "팀1"),
        kill(302, "적3", "팀5"),  # 같은 시간, 다른 사람들 → 다른 싸움
        kill(310, "나", "적2", "팀1"),
        kill(400, "팀1", "적1", "나"),
    ]
    hs = find_highlights(kills, [(415_000, "용")], "나")
    assert [h.title for h in hs] == [
        "5:00 · 2킬 · 4명 교전",
        "6:40 · 도움 1 · 용 싸움 · 3명 교전",
    ]
    assert (hs[0].start_ms, hs[0].end_ms) == (292_000, 314_000)
    assert pick_top(hs, 1) == [hs[0]] and pick_top(hs, 5) == hs


def test_read_events_and_timeline(tmp_path):
    def who(c):
        return {"champion": c, "team": "blue"}

    rows = [
        {"kind": "game_time", "t_ms": 0, "game_time_ms": 1},
        {"kind": "event", "t_ms": 9, "event_id": 2, "event_name": "BaronKill", "event_time_ms": 90, "payload": {}},
        {"kind": "event", "t_ms": 5, "event_id": 1, "event_name": "ChampionKill", "event_time_ms": 50,
         "payload": {"killer": who("가"), "victim": who("나"), "assisters": [who("다")]}},
    ]  # fmt: skip
    text = "\n".join(json.dumps(r) for r in rows) + "\n"
    (tmp_path / "game_events.jsonl").write_text(text, encoding="utf-8")
    kills, objectives, champions = read_moments(tmp_path)
    assert kills == [NamedKill(50, "가", "나", frozenset({"다"}))]
    assert objectives == [(90, "바론")] and champions == {"가", "나", "다"}
    events = [{"type": "ELITE_MONSTER_KILL", "monsterType": m, "timestamp": 7} for m in ("DRAGON", "HORDE")]  # fmt: skip
    assert timeline_objectives([{"events": events}, {}]) == [(7, "용")]


def test_effect_times():
    # 10초 안에 이어 잡으면 연속 킬, 끊기면 처음부터
    assert streaks([1000, 6000, 30_000, 31_000, 32_000]) == [1, 2, 1, 2, 3]
    kills = (Kill(2000, "나", "적", True), Kill(3000, "팀", "적", False), Kill(5000, "나", "적", True))  # fmt: skip
    shots, beats = plan(Scene(((0, 10_000),), "", kills))
    assert [b.word for b in beats] == ["처치", "도움", "더블킬"]
    assert beats[0].frame == pytest.approx(2 * FPS, abs=1)
    assert len(shots) > 10 * FPS + 20  # 마지막 내 처치 둘레가 느려진 만큼 길다
    gaps = [b[1] - a[1] for a, b in pairwise(shots)]
    assert min(gaps) == pytest.approx(0.35 * 1000 / FPS, rel=1e-3)
    assert gaps[0] == pytest.approx(max(gaps))
    # 건너뛴 사이에 있는 처치는 표시하지 않는다
    shots, beats = plan(Scene(((0, 1000), (4000, 5000)), "", (Kill(2000, "나", "적", True),)))  # fmt: skip
    assert len(shots) == pytest.approx(2 * FPS, abs=2) and beats == []


def test_cuts_keep_only_my_moments_and_best_goes_last():
    assert cuts([10_000, 14_000, 40_000]) == [(5800, 16_000), (35_800, 42_000)]
    assert cuts([1000]) == [(0, 3000)]
    kills = [
        kill(100, "나", "적1", "팀1"),
        kill(105, "나", "적2", "팀1"),
        kill(300, "팀1", "적1", "나"),
    ]
    hs = find_highlights(kills, [], "나")
    assert [h.my_kills for h in best_last(hs)] == [0, 2] and best_last([]) == []
    assert game_stats(kills, "나") == [("처치", "2"), ("도움", "1"), ("최고 기록", "더블킬")]  # fmt: skip


def test_mouse_uses_real_screen_pixels():
    rows = [
        {"t_ms": 1000, "type": "mouse_move", "x": 1280, "y": 720},
        {"t_ms": 1016, "type": "mouse_down", "x": 1280, "y": 720, "button": "right"},
        {"t_ms": 1100, "type": "key_down", "key": "Q"},
        {"t_ms": 1120, "type": "key_up", "key": "Q"},
    ]
    hands = Hands(rows, 1000, (2560, 1440))
    assert hands.at(10) == (960, 540) and hands.at(-5) is None
    assert hands.at(9000) is None  # 오래된 위치는 쓰지 않는다
    assert hands.pressed(200) == {"Q"} and hands.pressed(500) == set()
    import numpy as np

    frame = np.zeros((1080, 1920, 3), np.uint8)
    hands.draw(frame, 60)
    ys, xs = np.nonzero(frame.max(axis=2))
    assert abs(xs.mean() - 960) < 3 and abs(ys.mean() - 540) < 3


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg 없음")
@pytest.mark.parametrize("sound", [False, True])
def test_cut_and_join_real_file(tmp_path, sound):
    src = tmp_path / "video.mp4"
    tone = ["-f", "lavfi", "-i", "anoisesrc=d=6:a=0.1"] if sound else []
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=6",
         *tone, "-c:v", "libx264", str(src)], check=True)  # fmt: skip
    scenes = [
        Scene(((200, 2600),), "0:01 · 킬", (Kill(1400, "가", "나", True),)),
        Scene(((3000, 4000), (4500, 5000)), "0:04 · 도움 1 : '용'", best=True),
    ]
    out = render(src, scenes, tmp_path / "out", "ffmpeg", me="가")
    assert sorted(p.name for p in out.parent.iterdir()) == ["clip_01.mp4", "clip_02.mp4", "highlights.mp4"]  # fmt: skip
    import cv2

    cap = cv2.VideoCapture(str(out))
    length = INTRO + OUTRO + sum(len(plan(s)[0]) for s in scenes) / FPS
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == pytest.approx(length * FPS, abs=3)
    cap.release()


def test_web_makes_highlights_for_session(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from chronos.recording import highlights
    from chronos.recording.service import RecorderService
    from chronos.recording.synthetic import write_synthetic_session
    from chronos.recording.web.app import create_app

    d = write_synthetic_session(tmp_path)

    def who(c, t):
        return {"champion": c, "team": t}

    rows = [{"kind": "event", "t_ms": 1, "event_id": i, "event_name": "ChampionKill", "event_time_ms": 9_000 + i,
             "payload": {"killer": who("가", "blue"), "victim": who(v, "red"), "assisters": []}}
            for i, v in enumerate("나다")]  # fmt: skip
    (d / "game_events.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    calls = []

    def build(session, me, *, top, frames, root, on_step, wait):
        calls.append((session.name, me, top, frames))
        out = root / highlights.OUT_DIR / session.name
        out.mkdir(parents=True)
        (out / "highlights.mp4").write_bytes(b"x")
        made = {"champion": me, "clips": []}
        (out / "highlights.json").write_text(json.dumps(made), encoding="utf-8")
        return out / "highlights.mp4", [1]

    monkeypatch.setattr(highlights, "build", build)
    svc = RecorderService(tmp_path, demo=True)
    c = TestClient(create_app(svc, "t"))
    h, url = {"X-Chronos-Token": "t"}, f"/api/sessions/{d.name}/highlights"
    assert c.get(url).status_code == 403
    o = c.get(url, headers=h).json()
    assert o["champions"] == ["가", "나", "다"] and o["made"] is None
    assert c.post(f"{url}/open", headers=h, json={}).status_code == 409
    assert c.post(url, headers=h, json={"champion": "없음"}).status_code in (400, 422)
    assert c.post(url, headers=h, json={"champion": "가", "top": 3}).status_code == 200
    svc._hl_thread.join(5)
    assert c.get("/api/highlights/status", headers=h).json()["job"]["state"] == "done"
    assert calls == [(d.name, "가", 3, None)]
    assert c.get(url, headers=h).json()["made"]["champion"] == "가"
    c.post("/api/record/start", headers=h)
    assert c.post(url, headers=h, json={"champion": "가"}).status_code == 409  # 녹화 중
    svc.shutdown()
