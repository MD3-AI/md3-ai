"""하이라이트 고르기와 자르기 시험 (합성 자료만 사용)."""

import json
import shutil
import subprocess

import pytest

from chronos.recording.highlights import (
    NamedKill,
    find_highlights,
    make_video,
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
    tl = tmp_path / "tl.json"
    events = [{"type": "ELITE_MONSTER_KILL", "monsterType": m, "timestamp": 7} for m in ("DRAGON", "HORDE")]  # fmt: skip
    tl.write_text(json.dumps({"frames": [{"events": events}]}), encoding="utf-8")
    assert timeline_objectives(tl) == [(7, "용")]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg 없음")
def test_cut_and_join_real_file(tmp_path):
    src = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=6",
         "-c:v", "libx264", str(src)], check=True)  # fmt: skip
    spans = [(500, 1500, "0:01 · 킬"), (3000, 5000, "0:04 · 도움 1 : '용'")]
    out = make_video(src, spans, tmp_path / "out", "ffmpeg")
    assert sorted(p.name for p in out.parent.iterdir()) == ["clip_01.mp4", "clip_02.mp4", "highlights.mp4"]  # fmt: skip
    import cv2

    cap = cv2.VideoCapture(str(out))
    assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == pytest.approx(90, abs=3)
    cap.release()
