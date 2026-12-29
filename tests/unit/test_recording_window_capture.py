"""영상 창 녹화 테스트. 가짜 창·가짜 캡처만 쓴다 (실제 화면·FFmpeg 없음)."""

import json

import pytest
from fastapi.testclient import TestClient

from chronos.recording.ffmpeg_capture import (
    CaptureConfig,
    FfmpegCapture,
    build_command,
)
from chronos.recording.service import RecorderService
from chronos.recording.video_stats import VideoStats
from chronos.recording.web.app import create_app
from chronos.recording.window_capture import WindowInfo, WindowRecorder

H = {"X-Chronos-Token": "t"}
WIN = WindowInfo(7, "비밀 제목 me@example.com", "browser.exe")


class FakeCapture:
    capture_method = "fake"

    def __init__(self, out, fail=False):
        self.out, self.fail, self.started_t_ms = out, fail, 0
        self.warnings, self.live = [], True

    def start(self):
        if self.fail:
            raise RuntimeError("못 찍음")
        self.out.write_bytes(b"video")

    def alive(self):
        return self.live

    def stop(self, timeout_s=30.0):
        return {"exit_code": 0, "killed": False, "stats": {"duration_ms": 1234}}


def _recorder(tmp_path, *, fail=False, windows=(WIN,)):
    now, caps = [0.0], []

    def make(win, out, log, clock):
        caps.append(FakeCapture(out, fail))
        return caps[-1], {"encoder": "fake"}

    rec = WindowRecorder(
        tmp_path, make, windows=lambda: list(windows), clock=lambda: now[0]
    )
    return rec, caps, now


def _info(tmp_path, rec_id):
    path = tmp_path / "window_recordings" / rec_id / "info.json"
    return path.read_text(encoding="utf-8")


def test_saved_apart_from_game_sessions_and_without_title(tmp_path):
    rec, _, _ = _recorder(tmp_path)
    rec_id = rec.start(7)
    assert rec.status()["title"] == WIN.title  # 화면에는 보여 준다
    with pytest.raises(RuntimeError, match="이미"):
        rec.start(7)
    assert rec.stop()["status"] == "completed"
    assert rec.stop() is None
    text = _info(tmp_path, rec_id)
    data = json.loads(text)
    assert WIN.title not in text  # 파일에는 남기지 않는다
    assert data["data_policy"]["use_for_training"] is False
    assert data["data_policy"]["use_as_evidence"] is False
    assert data["video"]["duration_ms"] == 1234
    assert not (tmp_path / "recordings").exists()


def test_unknown_or_minimized_window_is_rejected(tmp_path):
    rec, caps, _ = _recorder(tmp_path, windows=(WindowInfo(8, "x", "x.exe", True),))
    for hwnd in (7, 8):
        with pytest.raises(RuntimeError):
            rec.start(hwnd)
    assert caps == [] and not rec.running


def test_failed_start_can_be_retried(tmp_path):
    rec, _, _ = _recorder(tmp_path, fail=True)
    with pytest.raises(RuntimeError, match="못 찍음"):
        rec.start(7)
    assert not rec.running and rec.stop() is None
    folder = next((tmp_path / "window_recordings").iterdir())
    assert json.loads(_info(tmp_path, folder.name))["status"] == "failed"


def test_stops_at_limit_and_when_window_closes(tmp_path):
    rec, caps, now = _recorder(tmp_path)
    rec.start(7, minutes=1)
    now[0] = 59
    rec.tick()
    assert rec.running
    now[0] = 60
    rec.tick()
    assert not rec.running and "길이" in rec.last["reason"]
    rec.start(7)
    caps[-1].live = False
    rec.tick()
    assert not rec.running and "닫혔" in rec.last["reason"]


@pytest.mark.parametrize("readable", [True, False])
def test_forced_stop_on_frozen_screen_keeps_readable_video(tmp_path, readable):
    """멈춘 화면에서 FFmpeg 를 강제 종료해도, 읽히는 영상이면 저장된 것으로 본다."""
    rec, caps, _ = _recorder(tmp_path)
    stats = VideoStats(90, 3000, 30.0, 40, "ffprobe") if readable else None
    rec.measure_video = lambda path: stats
    rec.start(7)
    caps[0].stop = lambda timeout_s: {"exit_code": None, "killed": True}
    last = rec.stop()
    assert last["status"] == ("completed" if readable else "incomplete")
    if readable:
        assert last["duration_ms"] == 3000 and "멈춘" in last["warnings"][0]


def test_recover_marks_interrupted(tmp_path):
    rec, _, _ = _recorder(tmp_path)
    rec_id = rec.start(7)
    again, _, _ = _recorder(tmp_path)
    assert again.recover() == [rec_id]
    assert json.loads(_info(tmp_path, rec_id))["status"] == "incomplete"


def test_command_targets_only_the_chosen_window(tmp_path):
    cmd = build_command("ffmpeg", CaptureConfig(hwnd=7), tmp_path / "v.mp4")
    src = cmd[cmd.index("-i") + 1]
    assert src.startswith("gfxcapture=hwnd=7:") and "window_exe" not in src
    assert "-flush_packets" in cmd
    assert "width=-2:height=-2" in src  # H.264 는 짝수 크기만 된다


def test_chosen_window_never_falls_back_to_monitor(tmp_path):
    class Dead:
        stdin = None

        def poll(self):
            return 1

    ran = []
    cap = FfmpegCapture(
        CaptureConfig(hwnd=7, allow_monitor_fallback=True),
        tmp_path / "v.mp4",
        tmp_path / "f.log",
        lambda: 0,
        ffmpeg="ffmpeg",
        popen=lambda cmd, log: ran.append(cmd) or Dead(),
        sleep=lambda s: None,
    )
    with pytest.raises(RuntimeError, match="고른 창"):
        cap.start()
    assert len(ran) == 1


@pytest.fixture
def svc(tmp_path):
    s = RecorderService(tmp_path, demo=True)
    yield s
    s.shutdown()


def test_api_flow_and_conflicts(svc):
    client = TestClient(create_app(svc, "t"))
    assert client.get("/api/window/list").status_code == 403
    assert client.post("/api/window/start", json={"hwnd": 101}).status_code == 403
    assert client.post("/api/window/stop", headers=H).status_code == 409
    wins = client.get("/api/window/list", headers=H).json()
    body = {"hwnd": wins[0]["hwnd"]}
    r = client.post("/api/window/start", headers=H, json=body)
    assert r.status_code == 200 and r.json()["running"]
    assert client.get("/api/status", headers=H).json()["window"]["running"]
    # 게임 녹화와 동시에 켤 수 없다
    assert client.post("/api/record/start", headers=H).status_code == 409
    assert client.post("/api/window/stop", headers=H).json()["status"] == "completed"
    assert client.get("/api/sessions", headers=H).json() == []
    assert client.post("/api/record/start", headers=H).status_code == 200
    assert client.post("/api/window/start", headers=H, json=body).status_code == 409


def test_game_start_saves_window_recording_and_takes_over(svc):
    svc.start_window(101)
    svc.demo_game.restart(start_after_s=0)
    svc.tick()
    assert svc.window.running  # 게임 응답 1번은 아직 아님
    svc.tick()
    assert svc.rec.recording and not svc.window.running
    assert svc.window.last["status"] == "completed"


def test_auto_off_keeps_window_recording(svc):
    svc.update_settings({"auto": False})
    svc.start_window(101)
    svc.demo_game.restart(start_after_s=0)
    for _ in range(3):
        svc.tick()
    assert svc.window.running and not svc.rec.recording


def test_exit_saves_window_recording(svc):
    svc.start_window(101)
    assert svc.prepare_exit()["saved_session"].startswith("win_")
    assert not svc.window.running
