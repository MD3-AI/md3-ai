"""장면을 리플레이로 여는 기능. 가짜 롤 클라이언트만 쓴다."""

import time

import pytest
from fastapi.testclient import TestClient

from chronos.api import replay_view
from chronos.api.main import create_app
from chronos.recording.replay_api import Playback

CHAMPIONS = ["Ahri", "Zed"]


class FakeApi:
    def __init__(self, champions=CHAMPIONS, opened=False):
        self.champions, self.opened, self.at, self.paused = champions, opened, 0.0, True

    def playback(self):
        return Playback(self.at, 1800, self.paused, False, 1.0) if self.opened else None

    def game_running(self):
        return self.opened

    def player_list(self):
        return [
            {"rawChampionName": f"game_character_displayname_{c}"}
            for c in self.champions
        ]

    def set_playback(self, **fields):
        self.at = fields.get("time", self.at)
        self.paused = fields.get("paused", self.paused)


class FakeLcu:
    def __init__(self, api, state="watch"):
        self.api, self.state, self.asked = api, state, []

    def replay_state(self, game_id):
        return self.state

    def download_replay(self, game_id):
        self.asked.append(game_id)
        self.state = "watch"

    def watch_replay(self, game_id):
        self.asked.append(game_id)
        self.api.opened = True


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        replay_view, "load_review", lambda mid: {"champions": {"ahri": "", "zed": ""}}
    )
    monkeypatch.setattr(replay_view, "api_enabled", lambda: True)
    app = create_app(f"sqlite:///{tmp_path / 'x.db'}")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        yield c


def ask(client, monkeypatch, api, connect):
    viewer = replay_view.Viewer(connect, api, sleep=lambda s: None)
    monkeypatch.setattr(replay_view, "viewer", viewer)
    assert (
        client.post("/grading/KR_42/replay", json={"at_ms": 61_000}).status_code == 202
    )
    for _ in range(200):
        state = client.get("/grading/replay/status").json()
        if state["status"] != "working":
            return state
        time.sleep(0.01)
    raise AssertionError(state)


def test_downloads_opens_and_moves_to_the_scene(client, monkeypatch):
    api = FakeApi()
    lcu = FakeLcu(api, "download")
    assert ask(client, monkeypatch, api, lambda: lcu)["status"] == "ready"
    assert lcu.asked == [42, 42] and (api.at, api.paused) == (61.0, False)
    # 이미 열려 있으면 다시 열지 않는다
    assert ask(client, monkeypatch, api, lambda: 1 / 0)["status"] == "ready"


def test_does_not_move_another_match(client, monkeypatch):
    api = FakeApi(["Ahri", "Lux"], opened=True)
    state = ask(client, monkeypatch, api, None)
    assert state["status"] == "error" and "다른 경기" in state["message"]
    assert api.at == 0


def test_explains_what_is_missing(client, monkeypatch):
    def closed():
        raise FileNotFoundError

    state = ask(client, monkeypatch, FakeApi(), closed)
    assert "롤 클라이언트를 켜고" in state["message"]
    api = FakeApi()
    old = ask(client, monkeypatch, api, lambda: FakeLcu(api, "incompatible"))
    assert "incompatible" in old["message"]
    monkeypatch.setattr(replay_view, "api_enabled", lambda: False)
    blocked = client.post("/grading/KR_42/replay", json={"at_ms": 0})
    assert blocked.status_code == 409 and "EnableReplayApi=1" in blocked.text
    assert client.post("/grading/x/replay", json={"at_ms": 0}).status_code == 422
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert client.get("/grading/replay/status", headers=cross).status_code == 403
