"""리플레이 모드 녹화 시험. 가짜 LCU·가짜 Replay API 만 쓴다 (실제 게임·네트워크 없음)."""

import json

import pytest

from chronos.recording.fog_check import FogCheck, classify, decide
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
from chronos.recording.video_stats import VideoStats, stats_from_times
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
        self.map = 11  # 소환사의 협곡

    def participants(self, game_id):
        return PEOPLE

    def map_id(self, game_id):
        return self.map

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
        self.render_state = {
            "cameraMode": "top",
            "cameraAttached": False,
            "selectionName": "",
        }
        self.drop_selection_at = None  # 이 게임 시각에 선택이 풀림 (기본 카메라 흉내)
        self.keys = []
        self.dead_between = None  # (시작, 끝) 게임 초 동안 따라가는 챔피언이 죽어 있음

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
            if data:
                self.render_state.update(data)
            return 200, dict(self.render_state)
        if path == "/replay/recording":
            if data and data.get("recording"):
                self.recording, self.rec_dir = True, data["path"]
            return 200, {"recording": self.recording}
        if path == "/liveclientdata/playerlist":
            dead = (
                self.dead_between is not None
                and self.dead_between[0] <= self.time < self.dead_between[1]
            )
            return 200, [{"championName": "리 신", "rawChampionName": "game_character_displayname_LeeSin", "team": "CHAOS",
                          "riotId": "비밀#KR1", "riotIdGameName": "비밀", "summonerName": "비밀", "isDead": dead}]  # fmt: skip
        if path == "/liveclientdata/eventdata":
            return 200, {"Events": [{"EventID": 0, "EventName": "GameStart", "EventTime": 0.02},
                                    {"EventID": 1, "EventName": "ChampionKill", "EventTime": 3.5,
                                     "KillerName": "비밀#KR1", "VictimName": "다른#KR2", "Assisters": []}]}  # fmt: skip
        return 404, None

    def key(self, k):
        """관전 단축키 흉내: S 수동 카메라, Q 두 번 = 레드 1번(리 신) 따라가기."""
        self.keys.append(k)
        if k == "S":
            self.manual, self.q_count = True, 0
        elif k == "Q" and getattr(self, "manual", False):
            self.q_count += 1
            if self.q_count >= 2:
                self.render_state["selectionName"] = "비밀"
        return True

    def tick(self, s):
        self.open = True  # '보기' 뒤 첫 대기에 게임이 뜬다
        if not self.paused:
            self.time = min(self.length, self.time + s)
            if (
                self.drop_selection_at is not None
                and self.time >= self.drop_selection_at
            ):
                self.render_state["selectionName"] = ""
                self.drop_selection_at = None
            if self.time >= self.length and self.recording:
                from pathlib import Path

                Path(self.rec_dir, "16-24_KR-42_01.webm").write_bytes(b"fake")
                self.recording = False


def _recorder(tmp_path, game, fog_ok=True, fog_seen="unknown", stats=None):
    clock = {"ms": 0}

    def sleep(s):
        clock["ms"] += int(s * 1000)
        game.tick(s)

    fogs = []
    rec = ReplayRecorder(
        FakeLcu(), ReplayApi(transport=game.transport), root=tmp_path,
        set_fog=lambda team: fogs.append(team) or fog_ok,
        refresh_fog=lambda team: fogs.append(f"again:{team}") or fog_ok,
        press=game.key,
        close_game=lambda: fogs.append("closed") or True,
        check_fog=lambda _v: FogCheck(fog_seen, 15, 1.0 if fog_seen != "unknown" else 0.0, 51.0, 138.0),
        measure_video=lambda _v: stats,
        clock_ms=lambda: clock["ms"], sleep=sleep, log=lambda _m: None,
    )  # fmt: skip
    return rec, fogs


def test_run_records_team_fog_replay_session(tmp_path):
    game = FakeGame()
    rec, fogs = _recorder(tmp_path, game)
    r = rec.run(42)
    assert rec.lcu.calls == ["download", "watch"]
    # 나(리 신)의 팀 시야 → 이동 뒤 한 번 더 → 녹화 뒤 창 닫기
    assert fogs == ["red", "again:red", "closed"]
    assert game.keys[:3] == ["S", "Q", "Q"]  # 수동 카메라 → 레드 1번 두 번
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
    # 키가 안 들어가도 미니맵으로 그 팀 시야가 확인되면 인정
    rec, _ = _recorder(tmp_path, FakeGame(), fog_ok=False, fog_seen="red")
    assert load_session(rec.run(42).session_dir).replay.fog_verified is True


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


def test_minimap_check_verifies_requested_team(tmp_path):
    stats = VideoStats(3818, 180_100, 21.2, 746, "ffprobe")
    rec, _ = _recorder(tmp_path, FakeGame(), fog_seen="red", stats=stats)
    s = load_session(rec.run(42).session_dir)
    assert s.capture_mode is CaptureMode.TEAM_FOG_REPLAY
    assert s.replay.fog_verified is True and s.replay.fog_verified_by == "minimap_check"
    assert s.replay.fog_check.result == "red"
    # 영상 길이·프레임은 머리글(30fps)이 아니라 실제 파일 값
    assert (s.video.frames, s.video.duration_ms, s.video.effective_fps) == (
        3818,
        180_100,
        21.2,
    )


def test_minimap_check_both_means_observer_and_no_training(tmp_path):
    rec, _ = _recorder(tmp_path, FakeGame(), fog_seen="both")
    r = rec.run(42)
    s = load_session(r.session_dir)
    assert s.capture_mode is CaptureMode.OBSERVER_REPLAY
    assert s.replay.fog_verified is False and not s.data_policy.training_allowed
    assert any("both" in w for w in r.warnings)


def test_user_answer_wins_over_minimap(tmp_path):
    rec, _ = _recorder(tmp_path, FakeGame(), fog_seen="both")
    s = load_session(rec.run(42, fog_confirmed=True).session_dir)
    assert s.replay.fog_verified is True and s.replay.fog_verified_by == "user"


def test_fog_classify_uses_base_corner_levels():
    # 2026-12-24 실측값: 둘 다 ≈140/140, 레드 시야 ≈51/138
    assert classify(140, 139) == "both"
    assert classify(51, 138) == "red"
    assert classify(138, 51) == "blue"
    assert classify(40, 45) == "unknown"  # 미니맵을 못 찾음
    assert classify(110, 140) == "unknown"  # 애매
    assert (
        decide([(51, 138)] * 9 + [(140, 140)]).result == "red"
    )  # 상대가 본진을 밝힌 순간 1장
    assert decide([(51, 138)] * 5 + [(140, 140)] * 5).result == "unknown"
    assert decide([]).result == "unknown"


def test_video_stats_from_variable_frame_times():
    ts = [0, 34, 80, 115, 150, 896, 930]  # 중간에 746ms 멈춤
    st = stats_from_times(ts, "test")
    assert st.frames == 7 and st.max_gap_ms == 746
    assert st.duration_ms == 930 + 35 and st.effective_fps == round(7 / 0.965, 2)


def test_minimap_check_only_on_summoners_rift(tmp_path):
    rec, _ = _recorder(tmp_path, FakeGame(), fog_seen="red")
    rec.lcu.map = 12  # 칼바람 나락: 구석 기준을 실측하지 않음
    s = load_session(rec.run(42).session_dir)
    assert s.replay.fog_verified is None and s.replay.fog_check is None
    assert s.game.map_id == 12


def test_camera_is_reattached_when_selection_drops(tmp_path):
    # 2026-12-24 실측: 기본 카메라는 재생하면 선택이 풀려 자동 연출로 다른 캐릭터를 비췄다
    game = FakeGame()
    game.drop_selection_at = 3.0
    rec, _ = _recorder(tmp_path, game)
    r = rec.run(42)
    assert game.keys.count("S") >= 2 and game.render_state["selectionName"] == "비밀"
    assert any("카메라 고정이 1번" in w for w in r.warnings)
    text = (r.session_dir / "session.json").read_text(encoding="utf-8")
    assert "비밀" not in text  # 확인용 이름은 저장하지 않는다


def test_camera_falls_back_to_api_when_keys_fail(tmp_path):
    game = FakeGame()
    rec, _ = _recorder(tmp_path, game)
    rec.press = lambda k: False  # 게임 창이 앞이 아님
    rec.run(42)
    assert any(
        p == "/replay/render" and d.get("selectionName") == "LeeSin"
        for p, d in game.posts
    )


def test_everything_is_set_before_playback_starts(tmp_path):
    game = FakeGame()
    rec, _ = _recorder(tmp_path, game)
    rec.run(42)
    rec_at = next(
        i
        for i, (p, d) in enumerate(game.posts)
        if p == "/replay/recording" and d.get("recording")
    )
    before = [d for p, d in game.posts[:rec_at] if p == "/replay/playback"]
    assert before and all(
        d.get("paused") is True for d in before
    )  # 녹화 전에는 재생하지 않음
    assert (
        game.keys[:3] == ["S", "Q", "Q"]
        and game.posts.index(next(x for x in game.posts if x[0] == "/replay/recording"))
        == rec_at
    )


def test_dead_champion_switches_to_directed_camera_and_back(tmp_path):
    game = FakeGame()
    game.dead_between = (2.0, 4.0)
    rec, _ = _recorder(tmp_path, game)
    r = rec.run(42)
    assert "D" in game.keys and game.keys.index("D") < len(game.keys) - 1
    assert game.keys[game.keys.index("D") + 1 :][:3] == [
        "S",
        "Q",
        "Q",
    ]  # 부활 → 다시 고정
    lines = [
        json.loads(x)
        for x in (r.session_dir / "game_events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    cams = [
        (x["payload"]["follow"], x["payload"]["reason"])
        for x in lines
        if x["kind"] == "camera"
    ]
    assert cams == [(False, "followed_dead"), (True, "respawned")]
    assert not any(
        "카메라 고정이" in w for w in r.warnings
    )  # 사망은 '풀림' 으로 세지 않음
    assert load_session(r.session_dir).status.value == "completed"


def test_run_clips_opens_once_and_makes_one_session_per_clip(tmp_path):
    from chronos.recording.replay_plan import Clip

    game = FakeGame(length=60.0)
    game.render_state["cameraPosition"] = {"x": 100.4, "y": 1900.0, "z": 200.6}
    rec, fogs = _recorder(tmp_path, game, fog_seen="red")
    rec.log = lambda _m: None

    def finish(*_a, **_k):  # 구간 끝에서도 게임이 녹화 파일을 닫는다
        if game.recording and game.time >= game.rec_end:
            from pathlib import Path

            Path(game.rec_dir, "16-24_KR-42_01.webm").write_bytes(b"fake")
            game.recording = False

    real = game.transport

    def transport(method, url, headers, body):
        data = json.loads(body) if body else {}
        if url.endswith("/replay/recording") and data.get("recording"):
            game.rec_end = data["endTime"]
        finish()
        return real(method, url, headers, body)

    rec.api = ReplayApi(transport=transport)
    clips = [Clip("fight_001", 6, 20.0, 26.0), Clip("fight_002", 6, 10.0, 14.0, False)]
    out = rec.run_clips(42, clips)
    assert rec.lcu.calls == ["download", "watch"]  # 한 번만 연다
    assert fogs == ["red", "again:red", "red", "again:red", "closed"]
    assert [r.status for _, r in out] == ["completed", "completed"]
    assert len({r.session_dir for _, r in out}) == 2
    s = load_session(out[1][1].session_dir)  # 되감아 찍은 두 번째 구간
    assert (s.replay.record_start_game_s, s.replay.record_end_game_s) == (10.0, 14.0)
    path = (out[1][1].session_dir / "camera_path.jsonl").read_text().splitlines()
    assert json.loads(path[0]) | {"t_ms": 0, "game_time_ms": 0} == {
        "t_ms": 0, "game_time_ms": 0, "x": 100, "z": 201, "following": True}  # fmt: skip


def test_run_clips_retries_failed_clip_once(tmp_path):
    from chronos.recording.replay_plan import Clip

    rec, fogs = _recorder(tmp_path, FakeGame())
    tries = []

    def broken(*a, **_k):
        tries.append(a)
        raise RuntimeError("튕김")

    rec._record = broken
    clip = Clip("fight_001", 6, 1.0, 5.0)
    assert rec.run_clips(42, [clip]) == [(clip, None)]
    assert len(tries) == 2 and fogs == ["closed"] * 3


def test_camera_that_never_moves_is_locked_again(tmp_path):
    """선택 이름은 맞는데 카메라가 우물에 멈춰 있던 일 (2026-12-29 실제로 겪음)."""
    game = FakeGame(length=30.0)
    game.render_state["cameraPosition"] = {"x": 14309, "y": 1912, "z": 13230}
    real_tick = game.tick

    def tick(s):
        real_tick(s)
        if game.keys.count("S") >= 2 and not game.paused:  # 다시 붙인 뒤로는 따라간다
            game.render_state["cameraPosition"]["x"] = 14309 - game.time * 100

    game.tick = tick
    rec, _ = _recorder(tmp_path, game)
    r = rec.run(42)
    lines = map(json.loads, (r.session_dir / "game_events.jsonl").read_text(encoding="utf-8").splitlines())  # fmt: skip
    still = [x for x in lines if x["kind"] == "camera"]
    assert [x["payload"]["reason"] for x in still] == ["still"]
    assert still[0]["game_time_ms"] <= 8_000
