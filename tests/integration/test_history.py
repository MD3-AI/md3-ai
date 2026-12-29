"""전적 화면의 데이터 연결을 외부 통신 없이 검증한다."""

import httpx2
from fastapi.testclient import TestClient

from chronos.api import history
from chronos.api.main import create_app


def test_local_search(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "false")
    client = TestClient(create_app())
    assert client.get("/").status_code == 200
    example = client.get("/history/config").json()["example"]
    rows = client.post("/history", json={"riot_id": example}).json()["matches"]
    assert len(rows) == 3
    assert client.post("/history", json={"riot_id": "other#KR1"}).status_code == 503
    for row in rows[1:]:
        review = client.post(
            f"/history/{row['id']}/review", json={"riot_id": example}
        ).json()
        assert review["coaching"][0]["mode"] == "hold"
        assert not review["coaching"][0]["choices"]


def test_ranked_search_and_review(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "true")
    monkeypatch.setenv("RIOT_API_KEY", "local-test-secret")

    def mock(self, path):
        assert self.headers["X-Riot-Token"] == "local-test-secret"
        player = {
            "puuid": "fake-id",
            "participantId": 3,
            "kills": 1,
            "deaths": 2,
            "assists": 3,
            "championName": "test",
            "win": True,
        }
        if "by-riot-id" in path:
            assert "A%20B/KR1" in path
            data = {"puuid": "fake-id"}
        elif "by-puuid" in path:
            data = ["KR_123"]
        elif path.endswith("/timeline"):
            data = {
                "info": {
                    "participants": [player],
                    "frames": [
                        {
                            "events": [
                                {
                                    "timestamp": 100,
                                    "type": "CHAMPION_KILL",
                                    "victimId": 5,
                                },
                                {
                                    "timestamp": 3000,
                                    "type": "CHAMPION_KILL",
                                    "victimId": 3,
                                },
                            ]
                        }
                    ],
                }
            }
        else:
            data = {
                "info": {
                    "participants": [player],
                    "gameDuration": 900,
                    "queueId": 420,
                    "gameStartTimestamp": 100000,
                }
            }
        return httpx2.Response(
            200, json=data, request=httpx2.Request("GET", "https://example.test")
        )

    client = TestClient(create_app())
    original = httpx2.Client.get

    def dispatch(self, path, *args, **kwargs):
        if "X-Riot-Token" in self.headers:
            return mock(self, path)
        return original(self, path, *args, **kwargs)

    monkeypatch.setattr(httpx2.Client, "get", dispatch)
    body = {"riot_id": "A B#KR1"}
    response = client.post("/history", json=body)
    assert response.json()["matches"][0]["kda"] == [1, 2, 3]
    assert "fake-id" not in response.text and "local-test-secret" not in response.text
    cards = client.post("/history/KR_123/review", json=body).json()["coaching"]
    assert [c["decision_ms"] for c in cards] == [3000]
    assert cards[0]["mode"] == "hold"
    assert (
        client.post("/history/KR_123/review", json={"riot_id": "wrong"}).status_code
        == 422
    )


def test_sparse_match_and_invalid_responses(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "true")
    monkeypatch.setenv("RIOT_API_KEY", "fake-local-key")
    player = {"puuid": "test-player", "deaths": 3, "assists": None}
    info = {"participants": [{}, player], "gameCreation": 10000}

    def mock(self, path):
        if "by-riot-id" in path:
            assert "%ED%95%9C" in path
            data = {"puuid": "test-player"}
        elif "by-puuid" in path:
            data = ["KR_100"]
        elif path.endswith("/timeline"):
            data = {"info": {"participants": [player], "frames": [{}]}}
        else:
            data = {"info": info}
        return httpx2.Response(
            200, json=data, request=httpx2.Request("GET", "https://example.test")
        )

    monkeypatch.setattr(httpx2.Client, "get", mock)
    client = TestClient(create_app())
    body = {"riot_id": "한글예제#테스트"}
    result = client.post("/history", json=body)
    assert result.status_code == 200
    row = result.json()["matches"][0]
    assert row["kda"] == [0, 3, 0]
    assert row["win"] is None and row["duration"] is None
    assert row["date"] == 10000
    assert row["champion"] == "챔피언 미확인"
    for route in ("/history/KR_100/review", "/history"):
        info.pop("participants", None)
        client.app.state.match_rows.clear()  # 받은 적 없는 경기로 되돌린다
        error = client.post(route, json=body)
        assert error.status_code == 502 and error.json()["detail"]
        assert "test-player" not in error.text and "fake-local-key" not in error.text


def test_key_with_invalid_characters_does_not_reach_client(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "true")
    monkeypatch.setenv("RIOT_API_KEY", "fake-잘못입력")
    r = TestClient(create_app()).post("/history", json={"riot_id": "연습#예제"})
    assert r.status_code == 503 and "fake-" not in r.text


def test_timeline_groups_participation_within_five_seconds():
    from chronos.api.history import review_events

    events = [
        {"type": "CHAMPION_KILL", "timestamp": 30000, "killerId": 1},
        {"type": "CHAMPION_KILL", "timestamp": 25000, "assistingParticipantIds": [1]},
        {"type": "CHAMPION_KILL", "timestamp": 30001, "killerId": 1},
        {"type": "CHAMPION_KILL", "timestamp": 29000, "victimId": 1},
        {"type": "ELITE_MONSTER_KILL", "timestamp": 5000, "killerId": 1},
        {"type": "CHAMPION_KILL", "timestamp": 2000, "killerId": 7},
    ]
    cards = review_events([{"events": events}], 1)
    assert [c["decision_ms"] for c in cards] == [5000, 25000, 29000, 30001]
    assert [c["review_start_ms"] for c in cards] == [0, 10000, 14000, 15001]
    assert cards[1]["event_count"] == 2
    assert all(c["mode"] == "hold" and not c["choices"] for c in cards)


def test_korean_champion_name_and_fallback(monkeypatch):
    monkeypatch.setattr(history, "champion_names", lambda patch: {"monkeyking": "오공"})
    assert history.korean_name("MonkeyKing", "16.24.1.1") == "오공"
    assert history.korean_name("NewOne", "16.24.1.1") is None
    assert history.korean_name("MonkeyKing", "") is None

    def offline(patch):
        raise httpx2.ConnectError("offline")

    monkeypatch.setattr(history, "champion_names", offline)
    assert history.korean_name("MonkeyKing", "16.24.1.1") is None


def test_old_matches_are_listed_and_not_requested_twice(monkeypatch):
    monkeypatch.setenv("RIOT_API_ENABLED", "true")
    monkeypatch.setenv("RIOT_API_KEY", "local-test-secret")
    calls = []

    def fetch(client, path):
        calls.append(path)
        if "by-riot-id" in path:
            return {"puuid": "me"}
        if "by-puuid" in path:
            assert "start=200&" in path
            return [f"KR_{i}" for i in range(6)]
        return {"info": {"participants": [{"puuid": "me", "championName": "Ahri"}]}}

    monkeypatch.setattr(history, "fetch", fetch)
    client = TestClient(create_app())
    body = {"riot_id": "A#KR1", "start": 200}
    first = client.post("/history", json=body).json()
    assert len(first["matches"]) == 5 and first["more"]
    assert sum("/matches/KR_" in c for c in calls) == 5
    assert client.post("/history", json=body).json() == first
    assert sum("/matches/KR_" in c for c in calls) == 5
    assert client.post("/history", json={**body, "start": 1000}).status_code == 422
