import pytest
from fastapi.testclient import TestClient

from chronos.api import match_review
from chronos.api.main import create_app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "true")
    monkeypatch.setenv("RIOT_API_KEY", "local-test-secret")
    match_review.load_review.cache_clear()
    calls, info = [], {"mapId": 11, "gameVersion": "16.9.1.1"}
    info["participants"] = [
        {"participantId": i, "teamId": 100 if i < 6 else 200, "championName": "A"}
        for i in range(1, 11)
    ]
    event = {"type": "CHAMPION_KILL", "timestamp": 1000, "killerId": 1, "victimId": 6}

    def fetch(riot, path):
        assert riot.headers["X-Riot-Token"] == "local-test-secret"
        calls.append(path)
        frames = {"info": {"frames": [{"timestamp": 0, "events": [event]}]}}
        return frames if path.endswith("timeline") else {"info": info}

    monkeypatch.setattr(match_review, "fetch", fetch)
    monkeypatch.setattr(match_review, "champion_data", lambda v: {"a": ("아리", ())})
    monkeypatch.setattr(match_review, "item_data", lambda v: {})
    app = TestClient(create_app(), base_url="http://127.0.0.1")
    app.calls, app.info = calls, info
    yield app
    match_review.load_review.cache_clear()


def test_review_is_cached_and_translated(client):
    for _ in range(2):
        data = client.get("/matches/KR_1/fights").json()
        assert data["teams"]["blue"] == ["아리"] * 5
        assert data["fights"][0]["blue"]["grade"] == "good"
        assert data["fights"][0]["members"] == {"blue": ["아리"], "red": ["아리"]}
    assert len(client.calls) == 2


def test_rejects_other_maps_ids_and_sites(client):
    assert client.get("/matches/EUW_1/fights").status_code == 422
    assert client.get("/matches/KR_1x/fights").status_code == 422
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert client.get("/matches/KR_1/fights", headers=headers).status_code == 403
    client.info["mapId"] = 12
    assert client.get("/matches/KR_2/fights").status_code == 422
    client.info["mapId"], client.info["participants"] = 11, [{}] * 10
    assert client.get("/matches/KR_3/fights").status_code == 502


def test_needs_key(client, monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "false")
    assert client.get("/matches/KR_4/fights").status_code == 503


def test_footage_lists_only_this_match_with_known_times(client, monkeypatch, tmp_path):
    from chronos.vision import clip_clock

    names = ["16-9_KR-12_01.webm", "16-9_KR-123_01.webm", "16-9_KR-12_02.webm"]
    spans = {names[0]: [clip_clock.Span(0, 15, -670.5, True)]}
    monkeypatch.setattr(
        match_review, "highlights", lambda: iter(tmp_path / n for n in names)
    )
    monkeypatch.setattr(clip_clock, "clip_spans", lambda p: spans.get(p.name, []))
    monkeypatch.setattr(
        match_review, "find_video", lambda mid: (tmp_path / "v.mp4", -5000)
    )
    data = client.get("/matches/KR_12/footage").json()
    recorded, clip = data["items"]
    assert (recorded["start_ms"], recorded["end_ms"]) == (5000, None)
    assert (clip["start_ms"], clip["end_ms"]) == (670_500, 685_500)
    assert data["unread"] == [names[2]]  # 시계를 못 읽으면 추측하지 않는다
    monkeypatch.setattr(
        match_review, "find_video", lambda mid: (tmp_path / "v.mp4", None)
    )
    assert len(client.get("/matches/KR_12/footage").json()["items"]) == 1
    assert client.get("/matches/x/footage").status_code == 422
