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


def test_measure_needs_no_language_model(client, monkeypatch):
    def forbidden():
        raise AssertionError("측정에는 언어 모델을 쓰지 않는다")

    monkeypatch.setattr(clip_coach, "scene_model", forbidden)
    data = client.post("/coach/measure", json=body()).json()
    assert data["values"]["count"] == {"ours": 2, "theirs": 1}
    assert "analysis" not in data and data["hold_reason"] is None
    # 상자는 멈춘 화면의 것이고 화면 크기에 대한 비율이다
    assert [u["side"] for u in data["units"]] == ["us", "us", "them"]
    assert data["units"][2]["x"] == pytest.approx(272 / 1280)
    assert data["units"][2]["width"] == pytest.approx(144 / 1280)

    # 전체 시야는 값만 보여 주고 판단은 보류한다
    data = client.post("/coach/measure", json=body(view="all")).json()
    assert data["values"]["count"] and data["hold_reason"]
    assert client.post("/coach/measure", json=body(team=None)).status_code == 422
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert (
        client.post("/coach/measure", json=body(), headers=headers).status_code == 403
    )


def test_recording_is_read_from_the_file(client, monkeypatch, tmp_path):
    """장면 시각에 맞는 화면을 꺼내는지 확인한다."""
    path = tmp_path / "recordings" / "rec_x" / "video.mp4"
    path.parent.mkdir(parents=True)
    (path.parent / "session.json").write_text("{}", encoding="utf-8")
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (640, 360))
    for i in range(200):
        out.write(np.full((360, 640, 3), i, np.uint8))
    out.release()
    got = list(clip_coach.video_images(path, 10_000))
    assert [t for t, _ in got] == list(range(4_000, 14_001, 500))
    video, frames = cv2.VideoCapture(str(path)), []
    while (read := video.read())[0]:
        frames.append(read[1])
    for at_ms, image in got:  # 초당 10장이므로 100ms 마다 한 장
        assert np.array_equal(image, frames[at_ms // 100])
    # 영상 앞과 끝에서는 있는 화면만 준다
    assert clip_coach.video_images(path, 1_000).__next__()[0] == 0
    assert list(clip_coach.video_images(path, 19_000))[-1][0] == 19_500

    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    url = "/studio/recordings/{}/measure"
    ask = {"decision_ms": 10_000, "view": "live", "team": None}
    data = client.post(url.format("rec_x"), json=ask).json()
    assert data["values"]["count"] == {"ours": 1, "theirs": 2}
    assert len(data["units"]) == 3
    assert client.post(url.format("rec_none"), json=ask).status_code == 404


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

    for path in ("/coach/analyze", "/coach/measure"):
        assert TestClient(app).post(path, json={}).status_code == 404
