"""하이라이트 고르기와 자르기 시험 (합성 자료만 사용)."""

import json
import shutil
import subprocess

import numpy as np
import pytest

from chronos.recording.canvas import Hands
from chronos.recording.effects import FPS, Kill, Moment, arrange, render, streaks
from chronos.recording.highlights import (
    NamedKill,
    best_last,
    find_highlights,
    game_stats,
    pick_top,
    read_moments,
    timeline_objectives,
)
from chronos.recording.music import study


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


def test_kills_land_on_the_beat_and_best_on_the_drop():
    # 10초 안에 이어 잡으면 연속 킬, 끊기면 처음부터
    assert streaks([1000, 6000, 30_000, 31_000, 32_000]) == [1, 2, 1, 2, 3]
    beat = 60 / 140
    one = Moment((Kill(50_000, "가"),))
    best = Moment((Kill(90_000, "가"), Kill(92_000, "나", 2), Kill(99_000, "다", 3)))
    edit = arrange([one, best], beat)
    frames = np.concatenate([c.source for c in edit.cuts])
    begin = edit.cuts[0].first
    assert len(frames) == edit.frames - begin  # 빈틈 없이 이어진다
    for at, kill in edit.hits:
        assert abs(frames[at - begin] - kill.at_ms) < 25  # 처치가 제 화면에 온다
        assert at == pytest.approx(round(at / (beat * FPS)) * beat * FPS, abs=0.6)
    assert edit.drop_frame == edit.hits[1][0]  # 가장 잘한 장면의 첫 처치
    assert len(edit.cuts) == 3  # 2초 차이는 잇고 7초 차이는 자른다
    for cut in edit.cuts:
        assert (np.diff(cut.source) > 0).all()  # 거꾸로 가지 않는다
    # 처치 순간은 느리고 멀어지면 조금 빠르다
    speed = np.diff(edit.cuts[0].source) * FPS / 1000
    hit = edit.hits[0][0] - begin
    assert speed[hit] < 0.5 and speed[0] > 1.1


def test_weak_scenes_go_when_the_song_is_short():
    many = [Moment((Kill(t * 60_000, "가"),)) for t in range(1, 9)]
    beat = 0.5
    edit = arrange(many, beat, room_s=15)
    assert edit.drop_frame / FPS <= 15 and len(edit.spans) < 8
    assert edit.hits[-1][1] == many[-1].kills[0]  # 맨 끝(가장 잘한 장면)은 남는다


def test_one_long_fight_still_fits_in_a_minute():
    fight = Moment(tuple(Kill(100_000 + t * 9_000, str(t)) for t in range(30)))
    edit = arrange([fight], 0.5)
    assert 50 < edit.frames / FPS <= 60
    assert edit.hits[-1][1] == fight.kills[-1]
    # 노래가 일찍 터지는 것만으로는 처치를 빼지 않는다
    short = Moment(fight.kills[:3])
    assert len(arrange([short], 0.5, room_s=1).hits) == 3


def test_best_goes_last_and_game_totals():
    kills = [
        kill(100, "나", "적1", "팀1"),
        kill(105, "나", "적2", "팀1"),
        kill(300, "팀1", "적1", "나"),
    ]
    hs = find_highlights(kills, [], "나")
    assert [h.my_kills for h in best_last(hs)] == [0, 2] and best_last([]) == []
    assert game_stats(kills, "나") == [("처치", "2"), ("도움", "1"), ("최고 기록", "더블킬")]  # fmt: skip


def test_song_beat_and_drop():
    rng, beat = np.random.default_rng(0), 60 / 128
    sound = rng.standard_normal((48_000 * 60, 2)).astype(np.float32) * 0.002
    n = np.arange(2400)
    for i in range(int(59 / beat)):
        loud = 0.5 if i >= 64 else 0.05  # 64박 뒤에 터진다
        a = int((0.21 + i * beat) * 48_000)
        sound[a : a + 2400] += (rng.standard_normal(2400) * np.exp(-n / 400) * loud)[:, None]  # fmt: skip
    song = study("t", sound)
    assert 60 / song.beat_s == pytest.approx(128, abs=0.15)
    assert song.drop_s == pytest.approx(0.21 + 64 * beat, abs=0.03)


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
    moments = [
        Moment((Kill(1400, "나"),)),
        Moment((Kill(3000, "나"), Kill(4000, "다", 3))),
    ]
    out, used = render(src, moments, tmp_path / "out", "ffmpeg", me="가")
    assert used == [0, 1]
    assert sorted(p.name for p in out.parent.iterdir()) == ["clip_01.mp4", "clip_02.mp4", "highlights.mp4"]  # fmt: skip
    import cv2

    cap = cv2.VideoCapture(str(out))
    frames = arrange(moments, 0.5).frames
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == pytest.approx(frames, abs=3)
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

    def build(session, me, *, top, frames, root, on_step, wait, look):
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
