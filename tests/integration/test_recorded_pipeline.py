"""녹화 세션 → 화면 관측 → 규칙 → 카드 (합성 영상과 가짜 탐지기만 사용)."""

import importlib.util
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from chronos.agents.coach import build_session_card
from chronos.paths import ROOT
from chronos.pipeline import recorded
from chronos.preprocessing.synchronizer import MinuteCheck, Span, SyncResult
from chronos.recording.synthetic import write_synthetic_session
from chronos.schemas import CaptureMode, Evidence, FeatureSet, SceneReport, SyncStatus
from chronos.vision.hp_bar_dataset import CLASSES
from chronos.vision.screen_observation import read_past_frames
from chronos.vision.yolo_health_bars import (
    RuleScreenBarDetector,
    ScreenBar,
    YoloScreenBarDetector,
)

DEATH = 30_000
DECISION = 20_000
OFFSET = -2_000.0  # 영상 = 게임 + 2초
BOX = (100.0, 100.0, 244.0, 122.0)


class FakeDetector:
    """화면 밝기를 읽어 판단 시점 이후 프레임이 들어오면 실패한다."""

    name = "fake"

    def __init__(self, ally=0, enemy=3, mine=True):
        self.bars = [ScreenBar("self", 0.9, BOX)] * mine
        self.bars += [ScreenBar("ally", 0.9, BOX)] * ally
        self.bars += [ScreenBar("enemy", 0.9, BOX)] * enemy
        self.calls = 0

    def detect(self, frame):
        assert frame.mean() < 100, "판단 시점 이후 화면을 봄"
        self.calls += 1
        return self.bars


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.delenv("CHRONOS_COACH_MODEL", raising=False)


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """판단 시점까지 어둡고 그 뒤로 밝은 영상."""
    path = tmp_path_factory.mktemp("video") / "video.mp4"
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 180))
    for i in range(400):
        late = i * 100 > DECISION - OFFSET
        out.write(np.full((180, 320, 3), 220 if late else 20, np.uint8))
    out.release()
    return path


def _session(tmp_path, video, *, health=500.0, before=None):
    d = write_synthetic_session(tmp_path)
    (d / "video.mp4").write_bytes(video.read_bytes())
    rows = [
        {
            "t_ms": DEATH, "kind": "event", "event_id": 1,
            "event_name": "ChampionKill", "event_time_ms": DEATH,
            "payload": {"victim": {"champion": "Alpha", "team": "red"}},
        }
    ]  # fmt: skip
    for t in range(500, 40_000, 1_000):
        hp = (before or health) if t < DECISION - 2_000 else health
        hp = 0 if t >= DEATH else (1.0 if t > DECISION else hp)
        rows.append(
            {
                "t_ms": t, "kind": "self_state", "game_time_ms": t,
                "payload": {"current_health": hp, "max_health": 1000.0},
            }
        )  # fmt: skip
    rows.sort(key=lambda r: r["t_ms"])
    (d / "game_events.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    return d


def _sync(error=0.0):
    return SyncResult(
        SyncStatus.ALIGNED,
        usable=[Span(1_000, 38_000, OFFSET)],
        checks=[MinuteCheck(60_000, error)],
    )


def _run(tmp_path, video, detector, **kw):
    result = recorded.run_session(
        _session(tmp_path, video, **kw), detector, sync=_sync()
    )
    (scene,) = result["scenes"]
    return scene


def test_outnumbered_scene_gives_alternatives(tmp_path, video):
    det = FakeDetector(ally=0, enemy=3)
    s = _run(tmp_path, video, det)
    assert det.calls >= 3
    assert s["features"]["features"]["screen_ally_count"] == 1  # 본인 포함
    assert s["card"]["mode"] == "compare"
    assert [c["action"] for c in s["card"]["choices"]] == ["wait_for_allies", "disengage"]  # fmt: skip
    assert "적 3명" in s["card"]["message"] and "사망" not in json.dumps(s["card"], ensure_ascii=False)  # fmt: skip
    assert all(e["available_at_ms"] <= DECISION for e in s["evidence"])


def test_health_after_decision_is_not_used(tmp_path, video):
    """판단 직후 체력이 1이 되지만 특징은 판단 시점 값이어야 한다."""
    s = _run(tmp_path, video, FakeDetector(ally=3, enemy=1))
    assert s["features"]["features"]["self_health_ratio"] == 0.5
    assert s["report"]["hold_reason"] == "no_clear_risk"


def test_low_health_and_rapid_drop(tmp_path, video):
    s = _run(tmp_path, video, FakeDetector(ally=3, enemy=1), health=300.0, before=900.0)
    assert "체력 30%" in s["card"]["message"] and "60%p" in s["card"]["message"]
    assert [c["action"] for c in s["card"]["choices"]] == ["disengage", "keep_distance"]


@pytest.mark.parametrize(
    ("detector", "reason"),
    [
        (FakeDetector(mine=False), "screen_unavailable"),
        (FakeDetector(enemy=0), "no_enemy_on_screen"),
    ],
)
def test_unclear_screen_is_held_even_with_low_health(tmp_path, video, detector, reason):  # fmt: skip
    s = _run(tmp_path, video, detector, health=100.0)
    assert s["report"]["hold_reason"] == reason and s["card"]["choices"] == []


def test_unverified_time_never_opens_video(tmp_path, video):
    d = _session(tmp_path, video)
    det = FakeDetector()
    sync = SyncResult(SyncStatus.UNALIGNED)
    (s,) = recorded.run_session(d, det, sync=sync)["scenes"]
    assert det.calls == 0 and s["warnings"] == ["video_time_unverified"]
    assert s["report"]["judgment_held"]


def test_sync_error_moves_the_last_frame_earlier(tmp_path, video):
    d = _session(tmp_path, video)
    (s,) = recorded.run_session(d, FakeDetector(), sync=_sync(700.0))["scenes"]
    assert max(e["observed_at_ms"] for e in s["evidence"] if ":screen:" in e["evidence_id"]) == DECISION - 700  # fmt: skip


def test_changed_number_is_rejected(tmp_path, video):
    s = _run(tmp_path, video, FakeDetector())
    evidence = {e["evidence_id"]: Evidence.from_dict(e) for e in s["evidence"]}
    values = FeatureSet.from_dict(s["features"])
    bad = values.model_copy(
        update={"features": {**values.features, "screen_enemy_count": 5}}
    )
    with pytest.raises(ValueError, match="근거와 다른 값"):
        build_session_card(SceneReport.from_dict(s["report"]), bad, evidence)


def test_frames_never_come_from_after_the_request(video):
    frames = list(read_past_frames(video, [1_050, 21_950]))
    assert [t for t, _ in frames] == [1_050, 21_950]
    assert all(img.mean() < 100 for _, img in frames)
    assert list(read_past_frames(video, [90_000])) == []


def test_yolo_adapter_maps_classes_and_keeps_one_self():
    rows = [[0, 0, 9, 9, 0.6, 0], [20, 0, 29, 9, 0.9, 0], [40, 0, 49, 9, 0.8, 2]]

    def predict(_frame, **args):
        assert args["agnostic_nms"] and args["conf"] == 0.25
        return [SimpleNamespace(boxes=SimpleNamespace(data=np.array(rows)))]

    model = SimpleNamespace(names=dict(enumerate(CLASSES)), predict=predict)
    bars = YoloScreenBarDetector(None, model=model).detect(None)
    assert [(b.side, b.confidence) for b in bars] == [("self", 0.9), ("enemy", 0.8)]
    model.names = {0: "cat"}
    with pytest.raises(ValueError, match="클래스"):
        YoloScreenBarDetector(None, model=model)


def test_missing_weights_and_blank_screen(tmp_path):
    with pytest.raises(FileNotFoundError):
        YoloScreenBarDetector(tmp_path / "none.pt")
    assert RuleScreenBarDetector().detect(np.zeros((1080, 1920, 3), np.uint8)) == []


def test_command_does_not_overwrite(tmp_path, video, monkeypatch, capsys):
    d = _session(tmp_path, video)
    monkeypatch.setattr(recorded, "synchronize", lambda *_a, **_k: _sync())
    out = tmp_path / "result.json"
    assert recorded.main([str(d), "--output", str(out)]) == 0
    assert "판단 보류" in capsys.readouterr().out  # 빈 화면에는 체력바가 없다
    assert json.loads(out.read_text(encoding="utf-8"))["detector"] == "rule_pov_v1"
    with pytest.raises(SystemExit):
        recorded.main([str(d), "--output", str(out)])


def test_label_page_has_frames_but_no_ai_answer(tmp_path, video):
    spec = importlib.util.spec_from_file_location(
        "label_page", ROOT / "scripts/make_label_page.py"
    )
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    d = _session(tmp_path, video)
    result = tmp_path / "r.json"
    data = recorded.run_session(d, FakeDetector(), sync=_sync())
    result.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "labels"
    args = [str(result), str(d), "--split", "tune", "--annotator", "</script>B"]
    assert page.main([*args, "--output", str(out)]) == 0
    html = (out / "index.html").read_text(encoding="utf-8")
    assert len(list(out.glob("*.jpg"))) == 3
    assert "적 3명" not in html and "screen_enemy_count" not in html
    assert "</script>B" not in html
    for bad in (out, ROOT / "labels_test"):
        with pytest.raises(SystemExit):
            page.main([*args, "--output", str(bad)])
    assert not (ROOT / "labels_test").exists()


@pytest.mark.parametrize("mode", ["team_fog_replay", "observer_replay", "unknown"])
def test_only_own_view_recordings_are_analyzed(tmp_path, video, monkeypatch, mode):
    d = _session(tmp_path, video)
    session = recorded.load_session(d)
    session = session.model_copy(update={"capture_mode": CaptureMode(mode)})
    monkeypatch.setattr(recorded, "load_session", lambda _d: session)
    detector = FakeDetector()
    result = recorded.run_session(d, detector, champion="Alpha")
    assert result["scenes"] == [] and "본인 시점" in result["hold_reason"]
    assert detector.calls == 0
