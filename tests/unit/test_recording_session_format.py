"""녹화 세션 저장 형식 v0.1 검사. 합성 세션만 쓴다 (실제 게임·사용자 정보 없음)."""

import json

import pytest

from chronos.recording.session_format import (
    INPUTS_FILE,
    RecordingSession,
    check_session_dir,
    load_session,
    to_sync_map,
    to_video_artifact,
)
from chronos.recording.synthetic import write_synthetic_session
from chronos.schemas.contracts import CaptureMode, SyncStatus


@pytest.fixture
def session_dir(tmp_path):
    return write_synthetic_session(tmp_path)


def _append(path, row):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def _edit_session(session_dir, **changes):
    p = session_dir / "session.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        node = data
        *parents, last = dotted.split("__")
        for k in parents:
            node = node[k]
        node[last] = value
    p.write_text(json.dumps(data), encoding="utf-8")


def test_synthetic_session_passes(session_dir, tmp_path):
    assert check_session_dir(session_dir, tmp_path) == []


def test_key_outside_allowlist_is_reported(session_dir, tmp_path):
    # 채팅 글자 같은 키가 기록되면 안 된다
    _append(
        session_dir / INPUTS_FILE, {"t_ms": 999_000, "type": "key_down", "key": "H"}
    )
    problems = check_session_dir(session_dir, tmp_path)
    assert any("허용 목록 밖 키" in p for p in problems)


def test_time_going_backwards_is_reported(session_dir, tmp_path):
    _append(
        session_dir / INPUTS_FILE, {"t_ms": 5, "type": "mouse_move", "x": 1, "y": 1}
    )
    assert any("t_ms 가 줄어듦" in p for p in check_session_dir(session_dir, tmp_path))


def test_mouse_outside_capture_region_is_reported(session_dir, tmp_path):
    _append(
        session_dir / INPUTS_FILE,
        {"t_ms": 999_000, "type": "mouse_move", "x": 1920, "y": 5},
    )
    assert any("녹화 영역 밖" in p for p in check_session_dir(session_dir, tmp_path))


def test_player_name_field_is_reported(session_dir, tmp_path):
    _append(
        session_dir / "game_events.jsonl",
        {
            "t_ms": 999_000,
            "kind": "event",
            "event_id": 9,
            "event_name": "ChampionKill",
            "payload": {"KillerName": "someone"},
        },
    )
    assert any("이름 칸" in p for p in check_session_dir(session_dir, tmp_path))


def test_video_hash_mismatch_is_reported(session_dir, tmp_path):
    (session_dir / "video.mp4").write_bytes(b"changed")
    assert "영상 sha256 불일치" in check_session_dir(session_dir, tmp_path)


def test_clock_must_match_video_start(session_dir, tmp_path):
    _append(
        session_dir / "clock.jsonl",
        {
            "t_ms": 999_000,
            "video_time_ms": 1,
            "game_time_ms": 1,
            "source": "live_client",
        },
    )
    assert any("계산 불일치" in p for p in check_session_dir(session_dir, tmp_path))


def test_training_allowed_gives_warning(session_dir, tmp_path):
    _edit_session(session_dir, data_policy__training_allowed=True)
    assert any(
        "training_allowed" in p for p in check_session_dir(session_dir, tmp_path)
    )


@pytest.mark.parametrize(
    "path",
    ["../outside/video.mp4", "/abs/video.mp4", "C:/Users/x/video.mp4"],
)
def test_paths_must_stay_inside_artifact_root(session_dir, path):
    data = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    data["video"]["relative_path"] = path
    with pytest.raises(ValueError):
        RecordingSession.from_dict(data)


def test_completed_session_requires_end_time(session_dir):
    data = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    data["ended_at_utc"] = None
    with pytest.raises(ValueError):
        RecordingSession.from_dict(data)


def test_inputs_cannot_disable_foreground_only(session_dir):
    data = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    data["inputs"]["foreground_only"] = False
    with pytest.raises(ValueError):
        RecordingSession.from_dict(data)


def test_converts_to_shared_contracts(session_dir, tmp_path):
    session = load_session(session_dir)
    artifact = to_video_artifact(session, "art_1")
    assert artifact.capture_mode is CaptureMode.POV_RECORDING
    assert artifact.match_id == "SYNTH_1"
    assert artifact.provenance["training_allowed"] is False

    sync = to_sync_map(session, "art_1", tmp_path)
    assert sync.status is SyncStatus.ALIGNED
    assert sync.anchors
    # 합성 세션은 game = video - 4600 관계 (게임 시작 5000, 첫 프레임 400)
    assert all(a.video_time_ms - a.game_time_ms == 4600 for a in sync.anchors)


def test_unresolved_match_cannot_become_video_artifact(session_dir):
    _edit_session(session_dir, game__match_id=None)
    with pytest.raises(ValueError):
        to_video_artifact(load_session(session_dir), "art_1")


def test_malformed_line_is_reported(session_dir, tmp_path):
    # 클릭인데 버튼 칸이 없음
    _append(
        session_dir / INPUTS_FILE,
        {"t_ms": 999_000, "type": "mouse_down", "x": 1, "y": 1},
    )
    assert any("형식 오류" in p for p in check_session_dir(session_dir, tmp_path))
