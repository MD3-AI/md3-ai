"""녹화 코어 테스트. Windows·FFmpeg·게임 없이 가짜 부품으로만 확인한다.

가짜 플레이어 이름은 직접 지은 것(Tester#KR1 등)이고 실제 사용자 정보가 아니다.
"""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from chronos.paths import ROOT
from chronos.recording.core import RecorderConfig, RecordingCore
from chronos.recording.ffmpeg_capture import CaptureConfig, FfmpegCapture, build_command
from chronos.recording.inputs import InputPoller, InputSnapshot, key_to_vk
from chronos.recording.live_client import LiveClientPoller, sanitize_event
from chronos.recording.session_format import FORBIDDEN_NAME_KEYS, check_session_dir

FAKE_NAMES = ("Tester#KR1", "Other#KR2")


class FakeClock:
    def __init__(self):
        self.t = 0

    def __call__(self):
        return self.t


class ListSource:
    """정해 둔 순서대로 입력 상태를 돌려주는 가짜 입력 부품."""

    def __init__(self, snaps):
        self.snaps = list(snaps)

    def read(self):
        return self.snaps.pop(0)


class FakeCapture:
    capture_method = "fake"

    def __init__(self, out, log, clock):
        self.out, self.clock = out, clock
        self.started_t_ms = None
        self.warnings = []

    def start(self):
        self.out.write_bytes(b"fake video")
        self.started_t_ms = self.clock()

    def stop(self, timeout_s=10.0):
        return {"exit_code": 0, "killed": False}


def game_data(game_time_s, events=()):
    """Live Client allgamedata 를 흉내 낸 가짜 응답 (가짜 이름 사용)."""
    return {
        "activePlayer": {"riotId": FAKE_NAMES[0]},
        "allPlayers": [
            {
                "riotId": FAKE_NAMES[0],
                "summonerName": FAKE_NAMES[0],
                "championName": "Alpha",
                "team": "CHAOS",
                "level": 3,
                "isDead": False,
                "respawnTimer": 0.0,
                "items": [{"itemID": 1055}],
                "scores": {"kills": 1, "deaths": 0, "assists": 0, "creepScore": 20},
            },
            {
                "riotId": FAKE_NAMES[1],
                "summonerName": FAKE_NAMES[1],
                "championName": "Bravo",
                "team": "ORDER",
                "level": 2,
                "items": [],
                "scores": {},
            },
        ],
        "events": {"Events": list(events)},
        "gameData": {"gameTime": game_time_s},
    }


KILL = {
    "EventID": 3,
    "EventName": "ChampionKill",
    "EventTime": 95.5,
    "KillerName": FAKE_NAMES[0],
    "VictimName": FAKE_NAMES[1],
    "Assisters": [],
}


# ------------------------------------------------------------ 입력


def _poller(snaps, rows, focus=None):
    clock = FakeClock()
    p = InputPoller(
        source=ListSource(snaps),
        clock_ms=clock,
        emit=rows.append,
        region=(100, 50, 1000, 500),
        on_focus_change=focus,
        keys_allowlist=frozenset({"Q", "W"}),
    )
    return p, clock


def test_input_poller_records_changes_in_region_coordinates():
    rows = []
    p, clock = _poller(
        [
            InputSnapshot(True, 200, 100),
            InputSnapshot(True, 200, 100, buttons=frozenset({"right"})),
            InputSnapshot(True, 200, 100, keys=frozenset({"Q"})),
        ],
        rows,
    )
    for t in (10, 20, 30):
        clock.t = t
        p.poll_once()
    assert rows == [
        {"t_ms": 10, "type": "mouse_move", "x": 100, "y": 50},
        {"t_ms": 20, "type": "mouse_down", "button": "right", "x": 100, "y": 50},
        {"t_ms": 30, "type": "mouse_up", "button": "right", "x": 100, "y": 50},
        {"t_ms": 30, "type": "key_down", "key": "Q"},
    ]


def test_input_poller_drops_keys_outside_allowlist_and_outside_region():
    rows = []
    p, _ = _poller(
        [
            InputSnapshot(
                True, 5, 5, buttons=frozenset({"left"}), keys=frozenset({"H"})
            ),
        ],
        rows,
    )
    p.poll_once()
    assert rows == []  # 영역 밖 좌표, 허용 목록 밖 키 → 기록 없음


def test_input_poller_records_nothing_while_game_not_in_front():
    rows, focus = [], []
    p, clock = _poller(
        [
            InputSnapshot(True, 200, 100),
            InputSnapshot(False),
            InputSnapshot(False),
            InputSnapshot(True, 300, 100),
        ],
        rows,
        focus=lambda t, fg: focus.append((t, fg)),
    )
    for t in (1, 2, 3, 4):
        clock.t = t
        p.poll_once()
    assert [r["type"] for r in rows] == ["mouse_move", "focus", "focus", "mouse_move"]
    assert focus == [(1, True), (2, False), (4, True)]


def test_key_to_vk():
    assert key_to_vk("Q") == ord("Q")
    assert key_to_vk("1") == ord("1")
    assert key_to_vk("TAB") == 0x09
    with pytest.raises(ValueError):
        key_to_vk("F13")


# ------------------------------------------------------------ Live Client


def test_sanitize_event_replaces_player_names():
    from chronos.recording.live_client import _player_map

    players = _player_map(game_data(100))
    dragon = {"EventID": 4, "EventName": "DragonKill", "KillerName": FAKE_NAMES[0],
              "Stolen": "False", "DragonType": "Fire", "Assisters": [FAKE_NAMES[1]]}  # fmt: skip
    payload = sanitize_event(dragon, players)
    assert payload == {
        "killer": {"champion": "Alpha", "team": "red"},
        "stolen": "False",
        "dragonType": "Fire",
        "assisters": [{"champion": "Bravo", "team": "blue"}],
    }
    turret = sanitize_event({"KillerName": "Minion_T100L0S0N0001"}, players)
    assert turret == {"killer": {"unit": "Minion_T100L0S0N0001"}}


def test_live_client_poller_dedups_events_and_writes_clock():
    events, clock_rows, avail = [], [], []
    responses = [
        None,
        game_data(90.0),
        game_data(100.0, [KILL]),
        game_data(101.0, [KILL]),
    ]
    clock = FakeClock()
    p = LiveClientPoller(
        fetch=lambda: responses.pop(0),
        clock_ms=clock,
        emit_event=events.append,
        emit_clock=clock_rows.append,
        video_start_t_ms=lambda: 500,
        on_availability=lambda t, ok: avail.append((t, ok)),
    )
    for t in (1000, 2000, 3000, 4000):
        clock.t = t
        p.poll_once()
    assert avail == [(1000, False), (2000, True)]
    assert [e["event_id"] for e in events if e["kind"] == "event"] == [3]
    assert p.player_team == "red" and p.player_champion == "Alpha"
    assert clock_rows[0] == {
        "t_ms": 2000, "video_time_ms": 1500, "game_time_ms": 90000, "source": "live_client"
    }  # fmt: skip
    assert len(clock_rows) == 2  # 90초, 100초 (10초 간격)


def test_live_client_poller_records_only_own_champion_stats():
    events = []
    data = game_data(60.0)
    data["activePlayer"]["level"] = 4
    data["activePlayer"]["championStats"] = {
        "currentHealth": 321.5, "maxHealth": 800.0, "resourceType": "MANA",
        "resourceValue": 120.0, "resourceMax": 400.0, "attackRange": 550.0,
        "moveSpeed": 335.0, "armor": 40.0,
    }  # fmt: skip
    p = LiveClientPoller(
        fetch=lambda: data,
        clock_ms=lambda: 1000,
        emit_event=events.append,
        emit_clock=lambda row: None,
        video_start_t_ms=lambda: 0,
    )
    p.poll_once()
    me = [e for e in events if e["kind"] == "self_state"]
    assert me == [
        {
            "t_ms": 1000,
            "kind": "self_state",
            "game_time_ms": 60000,
            "payload": {
                "current_health": 321.5, "max_health": 800.0, "resource_type": "MANA",
                "resource_value": 120.0, "resource_max": 400.0, "attack_range": 550.0,
                "move_speed": 335.0, "level": 4,
            },
        }
    ]  # fmt: skip
    # championStats 가 없으면(옛 클라이언트·가짜 응답) self_state 줄도 없다
    events.clear()
    p.fetch = lambda: game_data(61.0)
    p.poll_once()
    assert not [e for e in events if e["kind"] == "self_state"]


# ------------------------------------------------------------ FFmpeg


def test_build_command_default_is_wgc_game_window(tmp_path):
    cmd = build_command("ffmpeg", CaptureConfig(fps=30), tmp_path / "v.mp4")
    grab = cmd[cmd.index("-i") + 1]
    assert grab.startswith("gfxcapture=window_exe=League of Legends.exe")
    assert "max_framerate=30" in grab
    # 강제 종료돼도 직전까지 재생되도록 조각 mp4 로 쓴다
    assert "+frag_keyframe+empty_moov+default_base_moof" in cmd


def _dead_then_alive_popen(cmds):
    class Dead:
        stdin = None

        def poll(self):
            return 1  # 창을 못 찾아 바로 끝남

    class Alive(Dead):
        def poll(self):
            return None

    def popen(cmd, _log):
        cmds.append(cmd)
        return Dead() if len(cmds) == 1 else Alive()

    return popen


def test_wgc_start_failure_stops_instead_of_full_monitor(tmp_path):
    # 기본: 롤 창 캡처가 안 되면 모니터 전체(알트탭한 다른 창까지)로 바꾸지 않고 멈춘다
    cmds = []
    cap = FfmpegCapture(
        CaptureConfig(), tmp_path / "v.mp4", tmp_path / "f.log", lambda: 5,
        ffmpeg="ffmpeg", popen=_dead_then_alive_popen(cmds), sleep=lambda _s: None,
    )  # fmt: skip
    with pytest.raises(RuntimeError, match="WGC"):
        cap.start()
    assert len(cmds) == 1 and cmds[0][cmds[0].index("-i") + 1].startswith("gfxcapture=")


def test_wgc_start_failure_falls_back_to_ddagrab_only_if_allowed(tmp_path):
    cmds = []

    class Dead:
        stdin = None

        def poll(self):
            return 1  # 창을 못 찾아 바로 끝남

    class Alive(Dead):
        def poll(self):
            return None

    def popen(cmd, _log):
        cmds.append(cmd)
        return Dead() if len(cmds) == 1 else Alive()

    cap = FfmpegCapture(
        CaptureConfig(allow_monitor_fallback=True), tmp_path / "v.mp4", tmp_path / "f.log",
        lambda: 5, ffmpeg="ffmpeg", popen=popen, sleep=lambda _s: None,
    )  # fmt: skip
    cap.start()
    assert cmds[0][cmds[0].index("-i") + 1].startswith("gfxcapture=")
    assert cmds[1][cmds[1].index("-i") + 1].startswith("ddagrab=")
    assert cap.capture_method == "ffmpeg_ddagrab"
    assert any("WGC" in w for w in cap.warnings)


def test_build_command_nvenc_with_region(tmp_path):
    cfg = CaptureConfig(source="ddagrab", region=(10, 20, 1280, 720))
    cmd = build_command("ffmpeg", cfg, tmp_path / "v.mp4")
    grab = cmd[cmd.index("-i") + 1]
    assert grab.startswith("ddagrab=")
    assert "offset_x=10" in grab and "video_size=1280x720" in grab
    assert cmd[cmd.index("-c:v") + 1] == "h264_nvenc"
    assert "-an" in cmd  # 소리는 녹음하지 않는다 (음성 채팅 포함 방지)


def test_build_command_libx264_downloads_gpu_frames(tmp_path):
    cmd = build_command("ffmpeg", CaptureConfig(encoder="libx264"), tmp_path / "v.mp4")
    assert "hwdownload" in cmd[cmd.index("-vf") + 1]
    with pytest.raises(ValueError):
        build_command("ffmpeg", CaptureConfig(encoder="bad"), tmp_path / "v.mp4")


class FakeProc:
    def __init__(self, hang=False):
        self.hang, self.killed, self.sent = hang, False, b""
        self.stdin = self

    def write(self, b):
        self.sent += b

    def flush(self):
        pass

    def poll(self):
        return None

    def wait(self, timeout=None):
        if self.hang:
            raise subprocess.TimeoutExpired("ffmpeg", timeout)
        return 0

    def kill(self):
        self.killed = True


@pytest.mark.parametrize("hang", [False, True])
def test_ffmpeg_capture_stops_gracefully_or_kills(tmp_path, hang):
    proc = FakeProc(hang)
    cap = FfmpegCapture(
        CaptureConfig(), tmp_path / "v.mp4", tmp_path / "f.log", FakeClock(),
        ffmpeg="ffmpeg", popen=lambda cmd, log: proc,
    )  # fmt: skip
    cap.start()
    info = cap.stop(timeout_s=0.1)
    assert proc.sent == b"q"  # 정상 종료 요청
    assert info["killed"] is hang
    assert any("강제 종료" in w for w in cap.warnings) is hang


def test_ffmpeg_capture_stop_reports_frame_stats(tmp_path):
    """FFmpeg 가 로그에 남긴 마지막 진행 줄을 읽어 stats 로 돌려준다."""

    def popen(cmd, log):
        log.write(b"frame=  90 fps=30 time=00:00:03.00 dup=9 speed=1x\r")
        return FakeProc()

    cap = FfmpegCapture(
        CaptureConfig(), tmp_path / "v.mp4", tmp_path / "f.log", FakeClock(),
        ffmpeg="ffmpeg", popen=popen,
    )  # fmt: skip
    cap.start()
    info = cap.stop(timeout_s=0.1)
    assert info["stats"] == {
        "frames": 90, "duplicated": 9, "dropped": 0, "duration_ms": 3000, "speed_x1000": 1000,
    }  # fmt: skip
    assert not any("느림" in w for w in cap.warnings)


def test_ffmpeg_capture_warns_when_encoding_slower_than_realtime(tmp_path):
    def popen(cmd, log):
        log.write(b"frame= 5502 fps=34 time=00:01:31.66 dup=8511 speed=0.568x\r")
        return FakeProc()

    cap = FfmpegCapture(
        CaptureConfig(fps=60), tmp_path / "v.mp4", tmp_path / "f.log", FakeClock(),
        ffmpeg="ffmpeg", popen=popen,
    )  # fmt: skip
    cap.start()
    cap.stop(timeout_s=0.1)
    assert any("느림 (속도 0.57배)" in w for w in cap.warnings)


# ------------------------------------------------------------ 코어 전체


def test_core_session_passes_format_check_and_has_no_names(tmp_path):
    clock = FakeClock()
    responses = [None, game_data(0.5), game_data(10.5, [KILL]), game_data(20.5)]
    core = RecordingCore(
        artifact_root=tmp_path,
        config=RecorderConfig(),
        capture_factory=FakeCapture,
        input_source=ListSource(
            [
                InputSnapshot(True, 500, 500),
                InputSnapshot(False),
                InputSnapshot(True, 600, 500, keys=frozenset({"Q", "H"})),
            ]
        ),
        live_fetch=lambda: responses.pop(0),
        clock=clock,
        session_id="rec_test_core",
        utc_now=lambda: "2000-01-01T00:00:00Z",
    )
    clock.t = 300
    session_dir = core.start(threaded=False)
    assert (
        json.loads((session_dir / "session.json").read_text(encoding="utf-8"))["status"]
        == "recording"
    )

    for t in (1000, 2000, 3000):
        clock.t = t
        core.input_poller.poll_once()
    for t in (4000, 5000, 15000, 25000):
        clock.t = t
        core.live_poller.poll_once()
    clock.t = 30000
    session = core.stop()

    assert session.status.value == "completed"
    assert session.game.player_team == "red"
    assert session.video.video_start_t_ms == 300
    assert session.video.duration_ms == 29700
    kinds = {(g.kind, g.start_t_ms, g.end_t_ms) for g in session.gaps}
    assert ("focus_lost", 2000, 3000) in kinds
    assert ("live_client_unavailable", 4000, 5000) in kinds
    assert check_session_dir(session_dir, tmp_path) == []

    # 저장된 어떤 파일에도 가짜 플레이어 이름·이름 칸·허용 밖 키가 없어야 한다
    for f in session_dir.iterdir():
        text = f.read_text(encoding="utf-8", errors="ignore")
        assert not any(n in text for n in FAKE_NAMES), f.name
        # 이름 칸이 JSON 키로 쓰이면 안 된다 (session.json 의 dropped_fields 값은 괜찮음)
        assert not any(f'"{k}":' in text for k in FORBIDDEN_NAME_KEYS), f.name
    assert '"H"' not in (session_dir / "inputs.jsonl").read_text(encoding="utf-8")

    # 시간 맞추기: 게임 0.5초 = t 5000 = 영상 4700 → offset -4200, 기준점 3개
    assert session.sync.status.value == "aligned"
    assert session.sync.game_time_offset_ms == -4200.0
    assert session.sync.fit_residual_ms_p95 == 0.0


def test_core_without_video_file_is_incomplete(tmp_path):
    class NoVideo(FakeCapture):
        def start(self):
            self.started_t_ms = self.clock()

    core = RecordingCore(
        artifact_root=tmp_path,
        config=RecorderConfig(inputs_enabled=False, game_events_enabled=False),
        capture_factory=NoVideo,
        clock=FakeClock(),
        session_id="rec_test_novideo",
        utc_now=lambda: "2000-01-01T00:00:00Z",
    )
    core.start(threaded=False)
    assert core.stop().status.value == "incomplete"


def test_record_script_refuses_on_non_windows(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "record_session", Path(ROOT) / "scripts" / "record_session.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.sys, "platform", "linux")
    assert mod.main([]) == 2


# --- Windows 실행기 보조: FFmpeg 찾기·인코더 자동 선택 (실제 FFmpeg 없이) ---


def test_find_ffmpeg_looks_in_winget_packages(tmp_path, monkeypatch):
    from chronos.recording import ffmpeg_capture as fc

    exe = (
        tmp_path
        / "Microsoft"
        / "WinGet"
        / "Packages"
        / "Gyan.FFmpeg_x"
        / "ffmpeg-9.1"
        / "bin"
    )
    exe.mkdir(parents=True)
    (exe / "ffmpeg.exe").write_bytes(b"")
    monkeypatch.delenv("CHRONOS_FFMPEG", raising=False)
    monkeypatch.setattr(fc.shutil, "which", lambda _name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert fc.find_ffmpeg() == str(exe / "ffmpeg.exe")
    monkeypatch.setenv("CHRONOS_FFMPEG", "custom.exe")  # 환경변수가 가장 우선
    assert fc.find_ffmpeg() == "custom.exe"


def test_pick_encoder_prefers_least_game_load(monkeypatch):
    from chronos.recording import ffmpeg_capture as fc

    # NVIDIA 없는 내장 그래픽 PC: Intel(qsv)보다 CPU(x264)가 먼저 (게임 중 qsv 5.2fps, 12-23)
    works = {"h264_nvenc": False, "libx264": True, "h264_qsv": True}
    monkeypatch.setattr(fc, "encoder_works", lambda _exe, enc: works[enc])
    assert fc.pick_encoder("ffmpeg") == "libx264"
    works["libx264"] = False
    assert fc.pick_encoder("ffmpeg") == "h264_qsv"
    works["h264_nvenc"] = True
    assert fc.pick_encoder("ffmpeg") == "h264_nvenc"
    works.update(h264_nvenc=False, h264_qsv=False)
    assert fc.pick_encoder("ffmpeg") is None


def test_qsv_command_low_power_and_fragmented_mp4():
    from chronos.recording.ffmpeg_capture import CaptureConfig, build_command

    cmd = build_command(
        "ffmpeg", CaptureConfig(encoder="h264_qsv", fps=30), Path("v.mp4")
    )
    # GPU 안에서 넘기고 저전력 인코더를 쓴다: 게임과 겹치는 GPU 사용이 가장 적었다 (12-23 실기)
    assert "hwmap=derive_device=qsv,format=qsv" in cmd
    assert cmd[cmd.index("-low_power") + 1] == "1"
    assert "-stats" in cmd  # 끝난 뒤 프레임 통계를 읽기 위해
    # 일정 fps 로 복사해 채우지 않는다 (느린 PC 에서 인코딩이 밀리는 악순환, 12-23 실기)
    assert "-fps_mode" not in cmd and "cfr" not in cmd
    # 강제 종료돼도 재생되는 조각 mp4 + 1초 키프레임
    assert "+frag_keyframe+empty_moov+default_base_moof" in cmd
    assert cmd[cmd.index("-g") + 1] == "30"
    assert "+faststart" not in cmd


def test_parse_ffmpeg_stats_reads_last_progress_line():
    from chronos.recording.ffmpeg_capture import parse_ffmpeg_stats

    log = (
        "frame=  100 fps= 30 q=26.0 size=1kB time=00:00:03.33 bitrate=N/A speed=1x\r"
        "[vost#0:0/h264_qsv @ 0] Non-monotonic DTS; changing to 5.\n"
        "frame=16500 fps= 30 q=26.0 Lsize=238kB time=00:09:10.00 bitrate=3457k "
        "dup=1536 drop=4 speed=0.99x elapsed=0:09:10\r\n"
    )
    assert parse_ffmpeg_stats(log) == {
        "frames": 16500,
        "duplicated": 1536,
        "dropped": 4,
        "duration_ms": 550000,
        "speed_x1000": 990,
    }
    # dup/drop 이 0 이면 FFmpeg 는 안 찍는다
    assert (
        parse_ffmpeg_stats("frame= 30 fps=30 time=00:00:01.00 speed=1x")["duplicated"]
        == 0
    )
    assert parse_ffmpeg_stats("no progress here") == {}


def test_video_stats_effective_fps():
    from chronos.recording.core import video_stats

    out = video_stats(
        {"frames": 300, "duplicated": 30, "dropped": 1, "duration_ms": 10000}
    )
    assert out == {
        "frames": 300,
        "duplicated_frames": 30,
        "dropped_frames": 1,
        "duration_ms": 10000,
        "effective_fps": 27.0,
    }
    assert video_stats({}) == {}


def test_bench_uses_recorder_settings_and_counts_stalls():
    """비교 도구는 녹화기와 같은 설정을 재고, 끝까지 멈춘 구간도 멈춤으로 센다."""
    path = Path(__file__).resolve().parents[2] / "scripts/windows/bench_capture.py"
    spec = importlib.util.spec_from_file_location("bench_capture", path)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    found = bench.variants(30)
    for name, encoder in (("E gfx_x264", "libx264"), ("H gfx_hwmap_lp", "h264_qsv")):
        cmd = build_command(
            "ffmpeg", CaptureConfig(fps=30, encoder=encoder), Path("v.mp4")
        )
        assert " ".join(found[name]) in " ".join(cmd)
    assert bench.longest_gap_ms([0.0, 0.1, 0.5], 0.6) == 400
    assert bench.longest_gap_ms([0.0, 0.1], 2.1) == 2000
    assert bench.longest_gap_ms([], 5) is None


@pytest.mark.parametrize("measured", [True, False])
def test_core_drops_start_delay_warning_only_when_measured(
    tmp_path, monkeypatch, measured
):
    import chronos.recording.core as core_mod
    from chronos.recording.ffmpeg_capture import START_DELAY_WARNING

    class WarnCapture(FakeCapture):
        def start(self):
            super().start()
            self.warnings.append(START_DELAY_WARNING)

    result = (
        (450.0, "hud_clock", {"note": "ok", "checks": []})
        if measured
        else (None, None, {"note": "게임이 1분보다 짧음", "checks": []})
    )
    monkeypatch.setattr(core_mod, "measure_delay", lambda *a: result)
    clock = FakeClock()
    core = RecordingCore(
        artifact_root=tmp_path,
        config=RecorderConfig(inputs_enabled=False, game_events_enabled=False),
        capture_factory=WarnCapture,
        clock=clock,
        session_id="rec_test_delay",
        utc_now=lambda: "2000-01-01T00:00:00Z",
    )
    core.start(threaded=False)
    clock.t = 5000
    session = core.stop()
    assert (START_DELAY_WARNING in session.warnings) is not measured
    assert session.sync.video_delay_ms == (450.0 if measured else None)
    if not measured:
        assert any("1분보다 짧음" in w for w in session.warnings)
