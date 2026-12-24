import json

import pytest
from fastapi.testclient import TestClient

from chronos.agents import priority
from chronos.api.clip_coach import CANDIDATES, DRILLS, SCENARIOS
from chronos.api.main import create_app


@pytest.fixture
def client():
    return TestClient(create_app(), base_url="http://127.0.0.1")


@pytest.mark.parametrize("answer", SCENARIOS)
@pytest.mark.parametrize("context", ["safe", "risk"])
def test_drill_selection(client, monkeypatch, answer, context):
    def pick(model, data):
        assert model == "qwen3:8b"
        return json.dumps(
            {
                "scene_id": data["scene_id"],
                "action": CANDIDATES[answer][context][-1],
                "evidence_ids": ["user_answer"],
            }
        )

    monkeypatch.setattr(priority, "generate", pick)
    payload = {
        "kind": SCENARIOS[answer][0],
        "start": 12,
        "answer": answer,
        "context": context,
    }
    response = client.post("/coach/clip", json=payload).json()
    assert response["mode"] == "local_order"
    assert response["drill"] == DRILLS[CANDIDATES[answer][context][-1]]
    assert (
        client.post("/coach/clip", json=payload | {"context": "unknown"}).json()["mode"]
        == "hold"
    )


def test_invalid_context(client, monkeypatch):
    monkeypatch.setattr(
        priority, "generate", lambda *_: pytest.fail("unexpected model request")
    )
    payload = {"kind": "drop", "start": 1, "answer": "engage", "context": "safe"}
    for invalid in (
        {"answer": "farm"},
        {"start": -1},
        {"start": True},
        {"prompt": "arbitrary"},
    ):
        assert client.post("/coach/clip", json=payload | invalid).status_code == 422
    assert (
        client.post(
            "/coach/clip", json=payload, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )


def test_video_only_desktop(monkeypatch):
    import replay_desktop

    def offline(*_):
        raise ConnectionRefusedError()

    monkeypatch.setattr(priority, "generate", offline)
    client = TestClient(replay_desktop.desktop(""), base_url="http://127.0.0.1")
    assert client.get("/history/config").json()["video_only"] is True
    assert client.post("/history", json={"riot_id": "test#KR1"}).status_code == 404
    payload = {"kind": "low", "start": 10, "answer": "objective", "context": "risk"}
    data = client.post("/coach/clip", json=payload).json()
    assert data["mode"] == "template"
    assert data["drill"] == DRILLS["pressure"]
    assert data["trace"]["warnings"] == ["model_unavailable"]


def test_drill_context_cannot_be_overridden(monkeypatch, client):
    def wrong_context(model, data):
        return json.dumps(
            {
                "scene_id": data["scene_id"],
                "action": "timer",
                "evidence_ids": ["user_answer"],
            }
        )

    monkeypatch.setattr(priority, "generate", wrong_context)
    payload = {"kind": "low", "start": 10, "answer": "objective", "context": "risk"}
    data = client.post("/coach/clip", json=payload).json()
    assert data["mode"] == "template"
    assert data["trace"]["attempts"] == 2
    assert data["drill"] != DRILLS["timer"]


def test_shared_does_not_expose_model():
    from chronos.api.shared import app

    assert TestClient(app).post("/coach/clip", json={}).status_code == 404


def test_order_sensitive_drills_are_shown_together(client, monkeypatch):
    def first(model, data):
        return json.dumps(
            {
                "scene_id": data["scene_id"],
                "action": data["choices"][0]["action"],
                "evidence_ids": ["user_answer"],
            }
        )

    monkeypatch.setattr(priority, "generate", first)
    result = client.post(
        "/coach/clip",
        json={"kind": "drop", "start": 10, "answer": "engage", "context": "risk"},
    ).json()
    assert result["trace"]["warnings"] == ["order_sensitive"]
    assert result["mode"] == "template"
    assert set(result["compare"]) == {DRILLS["exit"], DRILLS["kite"]}
