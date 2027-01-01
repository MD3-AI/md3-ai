"""사용자 화면이 녹화 관제에 일을 시키는 흐름. 관제와 롤은 흉내 내고 네트워크를 쓰지 않는다."""

import json
import time
from datetime import datetime

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from chronos.api import studio
from chronos.api.main import create_app
from chronos.recording.synthetic import write_synthetic_session

SID = "rec_20000101T000000_test"
APP = {"X-Chronos-Studio": "1"}


def own_game(root):
    """실제 녹화처럼 경기 번호를 아직 모르는 세션."""
    folder = write_synthetic_session(root)
    data = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    data["game"]["match_id"] = None
    (folder / "session.json").write_text(json.dumps(data), encoding="utf-8")
    return folder, data


class FakePanel:
    def __init__(self, root):
        self.root, self.calls, self.on = root, [], True
        self.recording, self.replay, self.highlight = False, None, None
        self.games = []

    def __call__(self, method, path, body=None):
        if not self.on:
            raise HTTPException(503, studio.OFF)
        self.calls.append((method, path, body))
        if path == "/status":
            live = {"elapsed_ms": 5000} if self.recording else None
            return {"recording": self.recording, "auto": True, "session_id": SID, "live": live}  # fmt: skip
        if path == "/replay/start":
            write_synthetic_session(self.root)
            self.replay = {"state": "done", "session_id": SID, "status": "completed", "game_id": 7}  # fmt: skip
            return {}
        if path == "/replay/status":
            return {"running": False, "job": self.replay}
        if path.startswith("/replay/games"):
            return self.games
        if path == "/highlights/status":
            return {"job": self.highlight}
        if method == "POST":
            folder = self.root / studio.OUT_DIR / SID
            folder.mkdir(parents=True, exist_ok=True)
            clips = [{"file": "clip_01.mp4", "title": "킬"}]
            (folder / "highlights.json").write_text(json.dumps({"champion": body["champion"], "clips": clips}))  # fmt: skip
            (folder / "highlights.mp4").write_bytes(b"reel")
            self.highlight = {"state": "done"}
            return {}
        return {"champions": ["아리", "오공"], "guess": "아리"}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    monkeypatch.setattr(studio, "POLL_S", 0.01)
    monkeypatch.setattr(studio, "MATCH_WAIT_S", 0.05)
    monkeypatch.setattr(studio, "latest_names", lambda: {"monkeyking": "오공"})
    fake = FakePanel(tmp_path)
    monkeypatch.setattr(studio, "panel", fake)

    def film(folder, review, root, *, look, wait, on_step):
        wait()
        out = root / studio.OUT_DIR / folder.name
        out.mkdir(parents=True, exist_ok=True)
        (out / "feedback.mp4").write_bytes(b"film")
        (out / "feedback.json").write_text('{"scenes": 2}')
        return out / "feedback.mp4"

    monkeypatch.setattr(studio.feedback_video, "build", film)
    monkeypatch.setattr(studio, "find_champion", lambda *_a: "아리")
    app = create_app(f"sqlite:///{tmp_path / 'app.db'}")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, fake, tmp_path


def finished(client):
    for _ in range(300):
        job = client.get("/studio/status").json()["job"]
        if job and job["phase"] in {"done", "failed"}:
            return job
        time.sleep(0.01)
    raise AssertionError(job)


def test_replay_is_recorded_then_highlights_are_made(lab):
    client, fake, _ = lab
    assert client.post("/studio/replay", json={"game_id": 7}).status_code == 403
    sent = client.post("/studio/replay", json={"game_id": 7}, headers=APP)
    assert sent.status_code == 202
    job = finished(client)
    assert job["phase"] == "done" and job["highlights"] and job["session_id"] == SID
    assert ("POST", "/replay/start", {"game_id": 7, "follow": "me"}) in fake.calls
    row = client.get("/studio/recordings").json()["items"][0]
    assert row["highlights"]["clips"][0]["title"] == "킬"
    reel = client.get(f"/studio/recordings/{SID}/highlights/highlights.mp4")
    assert reel.content == b"reel"
    # 피드백 영상은 하이라이트와 다른 파일이다
    assert job["feedback"] and row["feedback"] == {"scenes": 2}
    film = f"/studio/recordings/{SID}/feedback"
    assert client.get(f"{film}/video").content == b"film"
    assert client.post(film).status_code == 403
    assert client.post(film, headers=APP).status_code == 202
    job = finished(client)
    assert job["kind"] == "feedback" and job["feedback"]


def test_feedback_failure_keeps_the_highlights(lab, monkeypatch):
    client, _, _ = lab

    def broken(*_a, **_k):
        raise RuntimeError("x")

    monkeypatch.setattr(studio.feedback_video, "build", broken)
    client.post("/studio/replay", json={"game_id": 7}, headers=APP)
    job = finished(client)
    assert job["phase"] == "done" and job["highlights"] and not job["feedback"]
    assert client.get(f"/studio/recordings/{SID}/feedback/video").status_code == 404


def test_searched_match_follows_the_champion(lab):
    client, fake, _ = lab
    body = {"game_id": 7, "champion": "MonkeyKing"}
    assert client.post("/studio/replay", json=body, headers=APP).status_code == 202
    finished(client)
    assert (
        fake.calls.count(
            ("POST", "/replay/start", {"game_id": 7, "follow": "MonkeyKing"})
        )
        == 1
    )
    bad = {"game_id": 7, "champion": "../x"}
    assert client.post("/studio/replay", json=bad, headers=APP).status_code == 422


def test_my_game_is_linked_to_the_only_match_at_that_time(lab):
    client, fake, root = lab
    _, data = own_game(root)
    at = datetime.fromisoformat(data["started_at_utc"]).timestamp() * 1000
    game = {"game_id": 9, "created_ms": at - 90_000, "duration_s": 1200, "champion_name": "오공", "map_id": 11}  # fmt: skip
    late = {**game, "game_id": 10, "created_ms": at + 3_600_000}
    fake.games = [late, game]
    fake.recording = True
    now = client.get("/studio/status").json()
    assert now["recording"] and now["elapsed_s"] == 5
    fake.recording = False
    client.get("/studio/status")  # 방금 끝난 것을 알아채고 이어서 만든다
    assert finished(client)["phase"] == "done"
    assert ("POST", f"/sessions/{SID}/highlights", {"champion": "오공", "top": 6}) in fake.calls  # fmt: skip
    row = client.get(f"/studio/recordings/{SID}").json()
    assert (row["match_id"], row["champion"]) == ("KR_9", "오공")
    # 합성 세션: 영상 0초는 t=400ms, 경기 0초는 t=5000ms
    assert row["offset_ms"] == pytest.approx(4600, abs=60)
    assert studio.match_of(data["started_at_utc"], [game, {**game}]) is None


def test_game_end_is_noticed_with_the_browser_closed(lab, monkeypatch):
    client, fake, root = lab
    own_game(root)
    monkeypatch.setattr(studio, "WATCH_S", 0.01)
    s = studio.studio_of(client.app)
    s.job = {"phase": "highlight"}  # 다른 영상을 만드는 중
    fake.recording = True
    studio.start_watch(client.app)
    for _ in range(300):
        if s.live:
            break
        time.sleep(0.01)
    fake.recording = False
    time.sleep(0.1)
    assert s.waiting == [SID]  # 잃어버리지 않고 기다린다
    s.job = {"phase": "done"}
    for _ in range(300):
        if s.job.get("kind") == "play" and not s.busy:
            break
        time.sleep(0.01)
    assert s.job["session_id"] == SID and s.job["highlights"] and not s.waiting
    s.closed.set()


def test_next_game_does_not_drop_the_previous_one(lab):
    client, fake, root = lab
    own_game(root)
    s = studio.studio_of(client.app)

    def notice(recording, sid):
        s.notice({"recording": recording, "session_id": sid}, {})

    notice(True, SID)
    notice(True, "rec_next")  # 확인하는 사이에 다음 판이 시작됐다
    assert s.waiting == [SID] and s.live == "rec_next" and not s.busy
    fake.recording = True  # 끝난 판을 처리하려는 순간 다음 판을 찍고 있으면 기다린다
    s.waiting, s.live = [], None
    s.begin(lambda: s.finish(highlights=s.highlight(SID, "아리")), phase="highlight")
    time.sleep(0.1)
    assert s.busy and "기다리는" in s.job["step"]
    fake.recording = False
    assert finished(client)["highlights"]


def test_deaths_come_from_the_recording(lab):
    client, fake, root = lab
    folder, _ = own_game(root)
    fake.on = False
    link = {"match_id": "KR_9", "champion": "오공", "map_id": 12}
    (folder / studio.LINK_FILE).write_text(json.dumps(link), encoding="utf-8")
    data = client.get(f"/studio/recordings/{SID}/deaths").json()
    assert data["champion"] == "오공" and data["map_id"] == 12
    assert isinstance(data["deaths"], list)
    assert client.get("/studio/recordings/rec_none/deaths").status_code == 404


def test_works_without_the_recorder(lab):
    client, fake, root = lab
    own_game(root)
    fake.on = False
    now = client.get("/studio/status").json()
    assert not now["ready"] and now["message"] == studio.OFF
    assert client.get("/studio/games").status_code == 503
    assert client.get(f"/studio/recordings/{SID}").json()["match_id"] is None
    assert client.get("/studio/recordings/rec_none").status_code == 404
    assert client.get("/studio/recordings/..%2F..").status_code == 404
    bad = client.get(f"/studio/recordings/{SID}/highlights/session.json")
    assert bad.status_code == 404
    outside = {"X-Forwarded-For": "203.0.113.5"}
    assert client.get("/studio/status", headers=outside).status_code == 403


def test_failed_recording_is_reported(lab):
    _, fake, _ = lab
    s = studio.Studio()
    fake.replay = {"state": "failed", "error": "리플레이가 열리지 않음"}
    s.begin(s.follow_replay, phase="record")
    for _ in range(200):
        if s.job["phase"] == "failed":
            break
        time.sleep(0.01)
    assert s.job["error"] == "리플레이가 열리지 않음" and not s.busy


def test_panel_token_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with pytest.raises(HTTPException) as off:
        studio.panel("GET", "/status")
    assert off.value.status_code == 503
    file = tmp_path / "ChronosCoach" / "panel_url.txt"
    file.parent.mkdir()
    file.write_text("http://evil.example:8765/?t=secret\n")
    monkeypatch.setattr(studio.httpx2, "request", lambda *a, **k: pytest.fail("sent"))
    with pytest.raises(HTTPException):
        studio.panel("GET", "/status")
