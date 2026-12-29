"""하이라이트 고르기와 자르기 시험 (합성 자료만 사용)."""

import json
import shutil
import subprocess

import pytest

from chronos.recording.effects import INTRO, SWIPE, Scene, joins, plan, render, streaks
from chronos.recording.highlights import (
    NamedKill,
    find_highlights,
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
    words = [w for _, w in streaks([1000, 6000, 30_000, 31_000, 32_000])]
    assert words == ["처치", "더블킬", "처치", "더블킬", "트리플킬"]
    length, slow, beats = plan(Scene(0, 10_000, "", (2000, 5000)))
    assert slow == pytest.approx((4.65, 5.45))  # 마지막 처치만 느리게
    assert length == pytest.approx(10 + 0.8 / 0.4 - 0.8)
    assert [b.at for b in beats] == pytest.approx([2.0, 4.65 + 0.35 / 0.4])
    assert plan(Scene(0, 3000, ""))[0] == 3 and plan(Scene(0, 3000, ""))[2] == []
    assert plan(Scene(0, 1000, "", (900,)))[1] is None  # 끝에 붙으면 늦추지 않음
    assert joins([2, 5, 5]) == pytest.approx([2 - SWIPE, 7 - 2 * SWIPE])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg 없음")
def test_cut_and_join_real_file(tmp_path):
    src = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=6",
         "-c:v", "libx264", str(src)], check=True)  # fmt: skip
    scenes = [
        Scene(200, 2600, "0:01 · 킬", (1400,)),
        Scene(3000, 5000, "0:04 · 도움 1 : '용'"),
    ]
    out = render(src, scenes, tmp_path / "out", "ffmpeg")
    assert sorted(p.name for p in out.parent.iterdir()) == ["clip_01.mp4", "clip_02.mp4", "highlights.mp4"]  # fmt: skip
    import cv2

    cap = cv2.VideoCapture(str(out))
    length = INTRO + plan(scenes[0])[0] + 2.0 - 2 * SWIPE
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == pytest.approx(length * 30, abs=4)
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

    def build(session, me, *, top, frames, root, on_step):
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
