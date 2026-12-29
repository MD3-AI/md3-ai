"""자동 녹화 판단과 세션 목록 테스트 (화면·게임 없이)."""

from pathlib import Path

import pytest

from chronos.recording.supervisor import (
    AutoRecorder,
    GameState,
    classify,
    list_sessions,
)
from chronos.recording.synthetic import write_synthetic_session

PLAYING = {
    "activePlayer": {"riotId": "Tester#KR1"},
    "allPlayers": [{"riotId": "Tester#KR1", "championName": "Alpha", "team": "ORDER"}],
    "gameData": {"gameTime": 10.0},
}
# 관전·리플레이: 본인 플레이어 정보가 없음
SPECTATING = {
    "activePlayer": {},
    "allPlayers": [{"riotId": "Tester#KR1", "championName": "Alpha", "team": "ORDER"}],
    "gameData": {"gameTime": 10.0},
}


class FakeCore:
    def __init__(self, n):
        self.session_dir = Path(f"rec_fake_{n}")
        self.started = self.stopped = False

    def start(self):
        self.started = True
        return self.session_dir

    def stop(self, *, aborted=False):
        self.stopped = True
        return "completed"


def _recorder(responses):
    cores = []

    def make():
        cores.append(FakeCore(len(cores)))
        return cores[-1]

    rec = AutoRecorder(fetch=lambda: responses.pop(0), make_core=make)
    return rec, cores


def test_classify():
    assert classify(None) is GameState.NO_GAME
    assert classify({}) is GameState.NO_GAME
    assert classify(PLAYING) is GameState.PLAYING
    assert classify(SPECTATING) is GameState.SPECTATING


def test_auto_start_after_two_and_stop_after_five():
    rec, cores = _recorder([None, PLAYING, PLAYING, PLAYING] + [None] * 5)
    rec.tick()
    rec.tick()
    assert not rec.recording  # 한 번은 부족
    rec.tick()
    assert rec.recording and cores[0].started
    rec.tick()
    for _ in range(4):
        rec.tick()
    assert rec.recording  # 4번 끊김은 아직 유지 (로딩·순간 끊김 대비)
    rec.tick()
    assert not rec.recording and cores[0].stopped


def test_spectating_is_never_recorded():
    rec, cores = _recorder([SPECTATING] * 10)
    for _ in range(10):
        rec.tick()
    assert not rec.recording and cores == []


def test_manual_recording_is_not_auto_stopped():
    rec, cores = _recorder([None] * 10)
    rec.start_manual()
    for _ in range(10):
        rec.tick()
    assert rec.recording
    assert rec.start_manual() is None  # 이미 녹화 중
    rec.stop()
    assert cores[0].stopped and not rec.recording


def test_auto_off_does_not_start():
    rec, cores = _recorder([PLAYING] * 5)
    rec.auto = False
    for _ in range(5):
        rec.tick()
    assert cores == []


def test_list_sessions(tmp_path):
    write_synthetic_session(tmp_path, "rec_20000101T000000_aaaa")
    bad = tmp_path / "recordings" / "rec_broken"
    bad.mkdir(parents=True)
    (bad / "session.json").write_text("{not json", encoding="utf-8")
    rows = {r.session_id: r for r in list_sessions(tmp_path)}
    ok = rows["rec_20000101T000000_aaaa"]
    assert ok.status == "completed" and ok.problems == 0 and ok.player_team == "red"
    assert rows["rec_broken"].problems == -1
    assert list_sessions(tmp_path / "nothing") == []


def test_stop_during_game_does_not_auto_restart_until_game_ends():
    rec, cores = _recorder([PLAYING] * 6 + [None] + [PLAYING] * 2)
    for _ in range(2):
        rec.tick()
    assert rec.recording
    rec.stop()  # 게임 중에 사람이 멈춤
    for _ in range(4):
        rec.tick()
    assert not rec.recording and len(cores) == 1  # 같은 게임에선 다시 안 켬
    rec.tick()  # 게임 끝 (응답 없음)
    rec.tick()
    rec.tick()
    assert rec.recording and len(cores) == 2  # 다음 게임은 다시 자동 녹화


class BrokenCore(FakeCore):
    def start(self):
        raise RuntimeError("창 없음")


def test_failed_manual_start_does_not_stay_recording():
    """시작에 실패하면 '녹화 중'으로 남지 않고, 다음 게임은 자동으로 녹화된다."""
    cores = [BrokenCore(0), FakeCore(1)]
    made = list(cores)
    rec = AutoRecorder(fetch=lambda: PLAYING, make_core=lambda: made.pop(0))
    with pytest.raises(RuntimeError, match="창 없음"):
        rec.start_manual()
    assert not rec.recording and cores[0].stopped
    rec.tick()
    rec.tick()
    assert rec.recording and cores[1].started


def test_failed_auto_start_waits_before_retry():
    """자동 시작이 실패해도 매초 새 세션 폴더를 만들지 않는다."""
    made = []

    def make():
        made.append(BrokenCore(len(made)))
        return made[-1]

    rec = AutoRecorder(fetch=lambda: PLAYING, make_core=make, retry_after=5)
    rec.tick()
    with pytest.raises(RuntimeError):
        rec.tick()
    for _ in range(4):
        rec.tick()
    assert len(made) == 1
    with pytest.raises(RuntimeError):
        rec.tick()
    assert len(made) == 2
