"""리플레이 모드 녹화 시험. 가짜 LCU·가짜 Replay API 만 쓴다 (실제 게임·네트워크 없음)."""

import json

import pytest

from chronos.recording.lcu import LcuClient, Participant, parse_lockfile
from chronos.recording.replay_api import ReplayApi
from chronos.recording.replay_mode import (
    ReplayRecorder,
    capture_mode_for,
    choose_participant,
    confirm_fog,
)
from chronos.recording.session_format import (
    FORBIDDEN_NAME_KEYS,
    RecordingSession,
    load_session,
)
from chronos.schemas.contracts import CaptureMode

ME = "puuid-me"
PEOPLE = [
    Participant(1, 39, "Irelia", "이렐리아", "blue", False),
    Participant(6, 64, "LeeSin", "리 신", "red", True),
]


def test_lockfile_parse_hides_password():
    auth = parse_lockfile("LeagueClient:123:54321:s3cret:https")
    assert auth.port == 54321 and "s3cret" not in repr(auth)
    with pytest.raises(ValueError):
        parse_lockfile("broken")


def test_lcu_participants_keep_champion_team_and_me_only():
    def transport(method, url, headers, body):
        assert headers["Authorization"].startswith("Basic ")
        if url.endswith("/current-summoner"):
            return 200, {"puuid": ME, "gameName": "누군가"}
        if "/lol-match-history/v1/games/" in url:
            return 200, {
                "participants": [{"participantId": 1, "championId": 39, "teamId": 100},
                                 {"participantId": 6, "championId": 64, "teamId": 200}],
                "participantIdentities": [{"participantId": 1, "player": {"puuid": "x", "gameName": "남"}},
                                          {"participantId": 6, "player": {"puuid": ME, "gameName": "나"}}],
            }  # fmt: skip
        if url.endswith("champion-summary.json"):
            return 200, [{"id": 39, "alias": "Irelia", "name": "이렐리아"}, {"id": 64, "alias": "LeeSin", "name": "리 신"}]  # fmt: skip
        raise AssertionError(url)

    people = LcuClient(
        parse_lockfile("a:1:2:pw:https"), transport=transport
    ).participants(42)
    assert people == PEOPLE
    assert all(
        "남" not in repr(p) and "나" not in repr(p).replace("나=", "") for p in people
    )


def test_choose_participant_and_capture_mode():
    assert choose_participant(PEOPLE).champion_alias == "LeeSin"
    assert choose_participant(PEOPLE, "irelia").team == "blue"
    assert choose_participant(PEOPLE, "1").champion_alias == "Irelia"
    with pytest.raises(ValueError):
        choose_participant(PEOPLE, "Ahri")
    with pytest.raises(ValueError):
        choose_participant([PEOPLE[0]])  # 내가 없는 경기
    assert capture_mode_for(True, "red") is CaptureMode.TEAM_FOG_REPLAY
    assert capture_mode_for(False, "red") is CaptureMode.OBSERVER_REPLAY
    assert capture_mode_for(None, "red") is CaptureMode.UNKNOWN


class FakeLcu:
    def __init__(self):
        self.calls = []
        self.state = "download"

    def participants(self, game_id):
        return PEOPLE

    def replay_state(self, game_id):
        return self.state

    def download_replay(self, game_id):
        self.calls.append("download")
        self.state = "watch"
        return 204

    def watch_replay(self, game_id):
        self.calls.append("watch")
        return 204


class FakeGame:
    """가짜 리플레이: sleep 할 때마다 시간이 흐른다. 길이 6초."""

    def __init__(self, length=6.0):
        self.open = False
        self.time, self.length, self.paused = 0.0, length, True
        self.recording, self.rec_dir = False, None
        self.posts = []

    def transport(self, method, url, headers, body):
        path = url.split(":2999", 1)[1]
        data = json.loads(body) if body else None
        if not self.open:
            raise OSError("not running")
        if data is not None:
            self.posts.append((path, data))
        if path == "/replay/playback":
            if data:
                self.time = data.get("time", self.time)
                self.paused = data.get("paused", self.paused)
            return 200, {"time": self.time, "length": self.length, "paused": self.paused,
                         "seeking": False, "speed": 1.0}  # fmt: skip
        if path == "/replay/render":
            return 200, {"cameraAttached": True, "selectionName": "Lee Sin"}
        if path == "/replay/recording":
            if data and data.get("recording"):
                self.recording, self.rec_dir = True, data["path"]
            return 200, {"recording": self.recording}
        if path == "/liveclientdata/playerlist":
            return 200, [{"championName": "리 신", "team": "CHAOS", "riotId": "비밀#KR1", "summonerName": "비밀"}]  # fmt: skip
        if path == "/liveclientdata/eventdata":
            return 200, {"Events": [{"EventID": 0, "EventName": "GameStart", "EventTime": 0.02},
                                    {"EventID": 1, "EventName": "ChampionKill", "EventTime": 3.5,
                                     "KillerName": "비밀#KR1", "VictimName": "다른#KR2", "Assisters": []}]}  # fmt: skip
        return 404, None

    def tick(self, s):
        self.open = True  # '보기' 뒤 첫 대기에 게임이 뜬다
        if not self.paused:
            self.time = min(self.length, self.time + s)
            if self.time >= self.length and self.recording:
                from pathlib import Path

                Path(self.rec_dir, "16-24_KR-42_01.webm").write_bytes(b"fake")
                self.recording = False


def _recorder(tmp_path, game, fog_ok=True):
    clock = {"ms": 0}

    def sleep(s):
        clock["ms"] += int(s * 1000)
        game.tick(s)

    fogs = []
    rec = ReplayRecorder(
        FakeLcu(), ReplayApi(transport=game.transport), root=tmp_path,
        set_fog=lambda team: fogs.append(team) or fog_ok,
        close_game=lambda: fogs.append("closed") or True,
        clock_ms=lambda: clock["ms"], sleep=sleep, log=lambda _m: None,
    )  # fmt: skip
    return rec, fogs


def test_run_records_team_fog_replay_session(tmp_path):
    game = FakeGame()
    rec, fogs = _recorder(tmp_path, game)
    r = rec.run(42)
    assert rec.lcu.calls == ["download", "watch"]
    assert fogs == ["red", "closed"]  # 나(리 신)의 팀 시야 → 녹화 뒤 창 닫기
    assert (
        "/replay/render",
        {"selectionName": "LeeSin", "cameraAttached": True},
    ) in game.posts
    assert r.status == "completed" and (r.session_dir / "video.webm").is_file()
    s = load_session(r.session_dir)
    assert s.capture_mode is CaptureMode.UNKNOWN  # 사람 확인 전
    assert s.replay.fog_requested == "red" and s.replay.fog_verified is None
    assert s.game_events.source == "replay_api" and not s.inputs.enabled
    lines = [
        json.loads(x)
        for x in (r.session_dir / "game_events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    times = [x["game_time_ms"] for x in lines if x["kind"] == "game_time"]
    assert times and times == sorted(times) and times[-1] == 6000
    kill = next(x for x in lines if x.get("event_name") == "ChampionKill")
    assert (
        kill["event_time_ms"] == 3500
        and kill["payload"]["killer"]["champion"] == "리 신"
    )
    text = (r.session_dir / "game_events.jsonl").read_text(encoding="utf-8")
    assert "비밀" not in text and "다른#KR2" not in text
    assert not FORBIDDEN_NAME_KEYS & set(
        json.loads((r.session_dir / "session.json").read_text(encoding="utf-8"))
    )
    # 녹화 뒤 사람이 화면을 보고 확인
    assert confirm_fog(r.session_dir, True) == "team_fog_replay"
    assert load_session(r.session_dir).replay.fog_verified is True
    assert confirm_fog(r.session_dir, False) == "observer_replay"


def test_run_without_fog_key_stays_unverified(tmp_path):
    rec, _ = _recorder(tmp_path, FakeGame(), fog_ok=False)
    r = rec.run(42, fog_confirmed=True)
    s = load_session(r.session_dir)
    assert s.capture_mode is CaptureMode.UNKNOWN and s.replay.fog_verified is None
    assert any("시야" in w for w in r.warnings)


def _replay_session(**over):
    base = {
        "schema_version": "rec-0.3", "session_id": "rec_t", "status": "recording",
        "recorder_version": "x", "config_hash": "x", "started_at_utc": "2026-12-24T00:00:00Z",
        "capture_mode": "team_fog_replay",
        "replay": {"game_id": 1, "fog_requested": "red", "fog_verified": True},
        "video": {"relative_path": "recordings/rec_t/video.webm", "capture_method": "replay_api_recording",
                  "width": 1920, "height": 1080, "fps": 30.0, "capture_region_px": [0, 0, 1920, 1080],
                  "video_start_t_ms": 0},
        "inputs": {"enabled": False}, "game_events": {"enabled": False},
        "sync": {"relative_path": "recordings/rec_t/clock.jsonl"},
    }  # fmt: skip
    return base | over


def test_session_format_guards_replay_capture_modes():
    RecordingSession.from_dict(_replay_session())
    with pytest.raises(ValueError):  # 시야 확인 없이 team_fog_replay
        RecordingSession.from_dict(
            _replay_session(replay={"game_id": 1, "fog_requested": "red"})
        )
    with pytest.raises(ValueError):  # 리플레이 정보 없는 리플레이
        RecordingSession.from_dict(_replay_session(replay=None, capture_mode="unknown"))
    with pytest.raises(ValueError):  # 관전(둘 다 보임) 영상은 학습 금지
        RecordingSession.from_dict(
            _replay_session(
                capture_mode="observer_replay", data_policy={"training_allowed": True}
            )
        )


class CrashOnSeekGame(FakeGame):
    """구간 이동 직후 튕기는 게임 (2026-12-24 실제로 겪음)."""

    def transport(self, method, url, headers, body):
        out = super().transport(method, url, headers, body)
        seek = body and "time" in json.loads(body)
        if method == "POST" and url.endswith("/replay/playback") and seek:
            self.open, self.crashed = False, True
        return out

    def tick(self, s):
        if not getattr(self, "crashed", False):
            super().tick(s)


def test_crash_after_seek_fails_clearly_without_empty_session(tmp_path):
    rec, fogs = _recorder(tmp_path, CrashOnSeekGame())
    with pytest.raises(RuntimeError, match="튕겼"):
        rec.run(42, start_s=3.0)
    assert fogs == ["red"]  # 시야 키는 이동 전에 보냄, 튕긴 뒤에는 아무것도 안 함
    assert not (tmp_path / "recordings").exists()  # 빈 세션 폴더 없음


class SilentAtEndGame(FakeGame):
    """녹화가 끝나면 영상 마무리하느라 API 가 한동안 답을 안 하는 게임 (2026-12-24 실측)."""

    def transport(self, method, url, headers, body):
        if self.time >= self.length - 0.5 and url.endswith("/replay/playback"):
            raise OSError("busy")
        return super().transport(method, url, headers, body)


def test_api_silent_after_recording_end_is_still_completed(tmp_path):
    rec, _ = _recorder(tmp_path, SilentAtEndGame())
    r = rec.run(42)
    assert r.status == "completed"
    assert not any("닫힘" in w for w in r.warnings)
