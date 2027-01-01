"""게임 소리 녹음 시험. Windows·게임·소리 장치 없이 가짜 연결로만 확인한다."""

import json
import time
import wave

import pytest

from chronos.recording import ffmpeg_capture
from chronos.recording.core import SOUND_FILE, RecorderConfig, RecordingCore
from chronos.recording.game_audio import RATE, AudioTrack, GameAudio
from chronos.recording.session_format import sha256_file


def frames(n, value=1):
    return bytes([value, 0, value, 0]) * n


def test_silence_is_filled_from_the_time_stamps(tmp_path):
    path = tmp_path / "a.wav"
    track = AudioTrack(path, 0)
    track.add(0, frames(480))
    track.add(500_000_000, frames(480))  # 0.5초 뒤: 사이는 무음
    track.add(510_000_000, frames(480))  # 바로 이어짐
    track.add(450_000_000, frames(480))  # 이미 적은 시각은 겹쳐 적지 않는다
    track.close()
    with wave.open(str(path)) as f:
        assert f.getnframes() == RATE // 2 + 960
        raw = f.readframes(f.getnframes())
    assert raw[480 * 4 : 24_000 * 4] == bytes((24_000 - 480) * 4)


class Link:
    def __init__(self, _pid):
        self.sent = False

    def read(self):
        if self.sent:
            return []
        self.sent = True
        return [(time.perf_counter_ns(), frames(4800))]

    def close(self):
        pass


def test_failure_is_only_remembered(tmp_path):
    audio = GameAudio(tmp_path / "a.wav", lambda: 5, find_pid=lambda: None)
    audio.start()
    audio.stop()
    assert "찾지 못함" in audio.error and audio.started_t_ms is None

    audio = GameAudio(tmp_path / "a.wav", lambda: 5, find_pid=lambda: 1, connect=Link)
    audio.start()
    time.sleep(0.1)
    audio.stop()
    assert audio.error is None and audio.heard and audio.frames >= 4800


class Capture:
    capture_method, warnings = "fake", []

    def __init__(self, out, _log, clock):
        self.out, self.clock, self.started_t_ms = out, clock, None
        self.warnings = []

    def start(self):
        self.out.write_bytes(b"video")
        self.started_t_ms = self.clock()

    def stop(self, timeout_s=10.0):
        return {"exit_code": 0, "killed": False}


@pytest.mark.parametrize("works", [True, False])
def test_sound_never_harms_the_video(tmp_path, monkeypatch, works):
    monkeypatch.setattr(ffmpeg_capture, "find_ffmpeg", lambda: "ffmpeg")
    asked = []

    def join(_ffmpeg, video, sound, offset_ms):
        asked.append((sound.name, offset_ms))
        if not works:
            raise OSError("x")
        video.write_bytes(b"video with sound")

    core = RecordingCore(
        artifact_root=tmp_path,
        config=RecorderConfig(
            hud_clock_sync=False, inputs_enabled=False, game_events_enabled=False
        ),
        capture_factory=Capture,
        audio_factory=lambda path, clock: GameAudio(path, clock, lambda: 1, Link),
        join_sound=join,
    )
    folder = core.start(threaded=False)
    time.sleep(0.1)
    session = core.stop()
    assert session.status == "completed"
    assert asked[0][0] == SOUND_FILE and 0 <= asked[0][1] < 1000
    assert not (folder / SOUND_FILE).exists()
    data = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    assert data["video"].get("audio") == ("game" if works else None)
    # 해시는 소리를 붙인 뒤의 파일과 맞아야 한다
    assert data["video"]["sha256"] == sha256_file(folder / "video.mp4")
    assert any("붙이지 못함" in w for w in data["warnings"]) is not works
