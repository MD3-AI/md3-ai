import base64

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from chronos.agents.llm import LLMError
from chronos.api import clip_coach
from chronos.api.main import create_app
from chronos.vision.yolo_health_bars import ScreenBar


class Bars:
    name = "test"

    def detect(self, image):
        return [
            ScreenBar(side, 0.9, (x, 300.0, x + 144, 322.0))
            for side, x in (("ally", 200.0), ("enemy", 600.0), ("enemy", 900.0))
        ]


class Off:
    model = "off"

    def generate(self, *_):
        raise LLMError("ConnectError")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(clip_coach, "bar_detector", Bars)
    monkeypatch.setattr(clip_coach, "scene_model", Off)
    return TestClient(create_app(), base_url="http://127.0.0.1")


def body(**change):
    image = cv2.imencode(".jpg", np.zeros((720, 1280, 3), np.uint8))[1]
    jpeg = base64.b64encode(image).decode()
    shots = [{"at_ms": t, "jpeg": jpeg} for t in range(4000, 12001, 500)]
    return {
        "decision_ms": 10000,
        "view": "team",
        "team": "red",
        "shots": shots,
    } | change


def test_facts_survive_without_model(client):
    data = client.post("/coach/analyze", json=body()).json()
    assert "우리 팀 2명, 상대 팀 1명" in data["facts"]["count"]
    assert data["analysis"] is None and data["hold_reason"] is None
    assert data["trace"]["warning"] == "llm_failed:ConnectError"
    assert len(data["outcome"]) == 1


def test_rejects_bad_requests(client):
    bad = [{"at_ms": 1, "jpeg": "A" * 200}]
    for change in ({"team": None}, {"view": "x"}, {"shots": bad}, {"shots": []}):
        assert client.post("/coach/analyze", json=body(**change)).status_code == 422
    # 실패한 요청이 다음 분석을 막지 않는다
    assert client.post("/coach/analyze", json=body()).status_code == 200
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert (
        client.post("/coach/analyze", json=body(), headers=headers).status_code == 403
    )


def test_shared_server_has_no_analysis():
    from chronos.api.shared import app

    assert TestClient(app).post("/coach/analyze", json={}).status_code == 404
