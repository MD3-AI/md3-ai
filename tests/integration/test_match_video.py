import json

import pytest
from fastapi.testclient import TestClient

from chronos.api.main import create_app
from chronos.recording.synthetic import write_synthetic_session


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    return TestClient(create_app(), base_url="http://127.0.0.1")


def test_video_range_and_missing(client, tmp_path):
    folder = tmp_path / "videos"
    folder.mkdir()
    (folder / "KR_123.mp4").write_bytes(b"0123456789")
    route = "/history/KR_123/video"
    assert client.head(route).headers["content-type"] == "video/mp4"
    part = client.get(route, headers={"Range": "bytes=3-6"})
    assert part.status_code == 206 and part.content == b"3456"
    assert part.headers["content-range"] == "bytes 3-6/10"
    assert client.get(route, headers={"Range": "bytes=100-"}).status_code == 416
    assert (
        client.get(route, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    )
    assert client.get(route, headers={"Host": "other.example"}).status_code == 403
    for key in ("KR_12", "KR_123.mp4", "KR_123%5Cfile", "fixture_001"):
        assert client.get(f"/history/{key}/video").status_code == 404


def test_recording_exact_match_and_completed_only(client, tmp_path):
    session = write_synthetic_session(tmp_path)
    path = session / "session.json"
    data = json.loads(path.read_text(encoding="utf8"))
    data["game"]["match_id"] = "KR_123"
    route = "/history/KR_123/video"
    for status in ("recording", "aborted", "incomplete", "completed"):
        data["status"] = status
        path.write_text(json.dumps(data), encoding="utf8")
        reply = client.get(route)
        if status == "completed":
            assert reply.status_code == 200
            assert reply.content == (session / "video.mp4").read_bytes()
            assert float(reply.headers["X-Video-Offset-Ms"]) == 4600
        else:
            assert reply.status_code == 404
    assert client.get("/history/KR_124/video").status_code == 404
    data["video"]["relative_path"] = "other/video.mp4"
    path.write_text(json.dumps(data), encoding="utf8")
    assert client.get(route).status_code == 404


def test_replay_launch(client, tmp_path, monkeypatch):
    from chronos.api import video

    game = tmp_path / "Game" / "League of Legends.exe"
    game.parent.mkdir()
    game.write_bytes(b"test")
    monkeypatch.setattr(video, "GAME", game)
    monkeypatch.setattr(video, "replays_dir", lambda: tmp_path)
    monkeypatch.setattr(video, "installed_patch", lambda _: "16.24")
    calls = []
    monkeypatch.setattr(
        video.subprocess, "Popen", lambda args, **kw: calls.append((args, kw))
    )
    monkeypatch.setenv("RIOT_API_KEY", "dummy")
    replay = tmp_path / "KR-123.rofl"
    replay.write_bytes(b"test")
    assert video.playback_kind("KR_123", "16.24.123.4") == "replay"
    assert video.playback_kind("KR_123", "16.23") == "expired"
    assert video.playback_kind("KR_123", "invalid") == "unverified"
    assert video.playback_kind("KR_12", "16.24") == "missing"
    route = "/history/KR_123/open-replay?version=16.24"
    headers = {"origin": "http://127.0.0.1", "X-Chronos-Play": "replay"}
    assert client.post(route).status_code == 403
    for bad in (
        {"origin": "https://other.example"},
        {"X-Forwarded-For": "203.0.113.1"},
        {"sec-fetch-site": "cross-site"},
    ):
        assert client.post(route, headers=headers | bad).status_code == 403
    assert (
        client.post(route.replace("16.24", "16.23"), headers=headers).status_code == 409
    )
    assert not calls
    assert client.post(route, headers=headers).status_code == 202
    assert len(calls) == 1 and calls[0][0][:2] == [str(game), str(replay)]
    assert "RIOT_API_KEY" not in calls[0][1]["env"]
    replay.unlink()
    assert client.post(route, headers=headers).status_code == 409
    assert len(calls) == 1


def test_shared_and_desktop(monkeypatch):
    import replay_desktop
    from chronos.api.shared import app

    shared = TestClient(app)
    assert shared.post("/history/KR_123/open-replay?version=16.24").status_code == 404
    assert shared.get("/history/KR_123/video").status_code == 404
    with pytest.raises(ValueError):
        replay_desktop.desktop("http://example.com")
    monkeypatch.setattr(
        replay_desktop,
        "query",
        lambda url, body: {
            "matches": [{"id": "KR_123", "game_version": "16.24", "playback": "video"}]
        },
    )
    monkeypatch.setattr(replay_desktop, "playback_kind", lambda mid, v: "missing")
    app = replay_desktop.desktop("https://example.com")
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/").status_code == 200
    assert (
        client.post("/history", json={"riot_id": "abc#KR1"}).json()["matches"][0][
            "playback"
        ]
        == "missing"
    )
    remote = TestClient(app, base_url="http://127.0.0.1", client=("203.0.113.1", 4321))
    assert remote.get("/").status_code == 403


def test_highlights(client, tmp_path, monkeypatch):
    from chronos.api import video

    monkeypatch.setattr(video, "replays_dir", lambda: tmp_path / "Replays")
    folder = tmp_path / "Highlights"
    folder.mkdir()
    (folder / "test.webm").write_bytes(b"012345")
    (folder / "ignore.txt").write_bytes(b"private")
    (folder / "empty.mp4").touch()
    assert [item["name"] for item in client.get("/highlights").json()] == ["test.webm"]
    result = client.get("/highlights/test.webm", headers={"Range": "bytes=1-3"})
    assert result.status_code == 206 and result.content == b"123"
    assert client.get("/highlights/ignore.txt").status_code == 404
    assert (
        client.get("/highlights", headers={"sec-fetch-site": "cross-site"}).status_code
        == 403
    )
