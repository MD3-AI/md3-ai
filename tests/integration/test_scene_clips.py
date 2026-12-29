"""장면만 잘라 저장하는 기능. 가짜 롤과 임시 폴더만 쓴다."""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chronos.api import match_review, replay_view
from chronos.api.main import create_app
from chronos.recording import scene_clips
from chronos.recording.replay_api import Playback

URL = "/grading/KR_42/clips"


class FakeApi:
    def __init__(self, break_at=None, dead_until=0):
        self.dead_until, self.camera, self.followed = dead_until, None, []
        self.at, self.paused, self.rec = 0.0, True, False
        self.opened, self.break_at, self.recorded = True, break_at, []

    def playback(self):
        if not self.opened:
            return None
        if not self.paused:
            self.at += 5
        return Playback(self.at, 1800, self.paused, False, 1.0)

    def set_playback(self, **fields):
        self.at = fields.get("time", self.at)
        self.paused = fields.get("paused", self.paused)

    def player_list(self):
        return [
            {
                "team": t,
                "rawChampionName": f"game_character_displayname_{c}",
                # 실제 롤처럼 녹화를 막 시작하면 살아 있다고 나온다
                "isDead": self.at < self.dead_until and not (self.rec and self.paused),
            }
            for t, c in (("ORDER", "Ahri"), ("CHAOS", "Zed"))
        ]

    def render(self):
        return {"selectionName": self.camera}

    def attach_camera(self, champion):
        self.camera = champion
        self.followed.append((self.at, self.rec))
        return True

    def start_recording(self, path, start, end, **size):
        if len(self.recorded) == self.break_at:
            return None
        self.recorded.append((start, end))
        Path(path, "game.webm").write_bytes(b"video")
        self.rec = True
        self.camera = None  # 실제 롤처럼 녹화를 시작하면 선택이 풀린다
        return {"recording": True}

    def stop_recording(self):
        self.rec = False

    def recording(self):
        return {"recording": self.rec}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        replay_view, "load_review", lambda mid: {"champions": {"ahri": "", "zed": ""}}
    )
    monkeypatch.setattr(replay_view, "api_enabled", lambda: True)
    monkeypatch.setattr(scene_clips, "artifact_root", lambda: tmp_path)
    monkeypatch.setattr(match_review, "find_video", lambda mid: None)
    monkeypatch.setattr(match_review, "highlights", lambda: iter(()))
    app = create_app(f"sqlite:///{tmp_path / 'x.db'}")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


def use(monkeypatch, api, pressed=None):
    closed = []
    pressed = [] if pressed is None else pressed
    viewer = replay_view.Viewer(
        None,
        api,
        sleep=lambda s: None,
        set_fog=lambda team: True,
        refresh_fog=lambda team: True,
        press=lambda key: pressed.append(key),
        close_game=lambda: closed.append(1),
    )
    monkeypatch.setattr(replay_view, "viewer", viewer)
    return closed


def cut(client, windows, champion="zed"):
    return cut_all(client, {champion: windows})


def cut_all(client, scenes):
    answer = client.post(URL, json={"scenes": scenes})
    assert answer.status_code == 202, answer.text
    state = answer.json()
    for _ in range(300):
        if state["status"] != "working":
            return state
        time.sleep(0.01)
        state = client.get("/grading/replay/status").json()
    raise AssertionError(state)


def test_records_only_the_scenes_and_serves_them(client, monkeypatch, tmp_path):
    api = FakeApi()
    closed = use(monkeypatch, api)
    windows = [[300_000, 313_000], [60_000, 73_000], [70_000, 80_000]]
    assert cut(client, windows)["status"] == "ready"
    assert api.recorded == [(60, 80), (300, 313)] and api.camera == "Zed"
    assert not closed  # 사용자가 열어 둔 리플레이는 닫지 않는다
    items = client.get("/matches/KR_42/footage").json()["items"]
    assert [(i["start_ms"], i["end_ms"], i["offset_ms"]) for i in items] == [
        (60_000, 80_000, -60_000),
        (300_000, 313_000, -300_000),
    ]
    clip = client.get(items[0]["url"])
    assert clip.content == b"video" and clip.headers["content-type"] == "video/webm"
    assert not (tmp_path / "scene_clips/KR_42/work").exists()
    # 이미 있는 장면은 다시 녹화하지 않는다
    assert "이미" in cut(client, windows)["message"]
    assert len(api.recorded) == 2


def test_camera_follows_after_recording_starts(client, monkeypatch):
    api = FakeApi()
    use(monkeypatch, api)
    cut(client, [[60_000, 73_000]])
    assert api.followed == [(60, True)]
    # 죽어 있으면 자동 연출 카메라로 보다가 부활하면 따라간다
    api, pressed = FakeApi(dead_until=310), []
    use(monkeypatch, api, pressed)
    cut(client, [[300_000, 330_000]])
    assert pressed[0] == "D" and api.followed == [(310, True)]


def test_team_advice_uses_the_automatic_camera(client, monkeypatch):
    api, pressed = FakeApi(), []
    use(monkeypatch, api, pressed)
    scenes = {"red": [[60_000, 73_000]], "ahri": [[300_000, 313_000]]}
    assert cut_all(client, scenes)["status"] == "ready"
    items = client.get("/matches/KR_42/footage").json()["items"]
    assert {(i["champion"], i["start_ms"]) for i in items} == {
        ("red", 60_000),
        ("ahri", 300_000),
    }
    # 같은 시각이라도 다른 챔피언의 영상은 따로 만든다
    assert pressed[-1] == "D" and api.followed == [(300, True)]
    cut(client, [[300_000, 313_000]], "zed")
    assert api.camera == "Zed"


def test_keeps_finished_scenes_when_interrupted(client, monkeypatch):
    use(monkeypatch, FakeApi(break_at=1))
    windows = [[60_000, 73_000], [300_000, 313_000]]
    assert cut(client, windows)["status"] == "error"
    assert len(client.get("/matches/KR_42/footage").json()["items"]) == 1
    api = FakeApi()
    use(monkeypatch, api)
    assert cut(client, windows)["status"] == "ready"
    assert api.recorded == [(300, 313)]


def test_rejects_bad_requests(client, monkeypatch):
    use(monkeypatch, FakeApi())
    for body in (
        {"scenes": {"lux": [[0, 1000]]}},
        {"scenes": {"../x": [[0, 1000]]}},
        {"scenes": {"zed": [[5000, 1000]]}},
        {"scenes": {"zed": []}},
    ):
        assert client.post(URL, json=body).status_code == 422
    assert client.get(URL + "/clips.json").status_code == 404
    assert client.get("/grading/x/clips/zed_1.webm").status_code == 404
