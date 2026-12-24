"""내 사망 장면 선정 (합성 자료만 사용)."""

import json

import pytest

from chronos.preprocessing import scene_selection
from chronos.preprocessing.scene_selection import select_death_scenes
from chronos.preprocessing.synchronizer import Span, SyncResult
from chronos.recording.synthetic import write_synthetic_session
from chronos.schemas import SyncStatus, VideoStatus

SYNC = SyncResult(SyncStatus.ALIGNED, usable=[Span(1_000, 600_000, -4_000.0)])


def _session(tmp_path, deaths, *, dead=(), health=True, **game):
    """deaths: (게임 시각, 챔피언, 팀). dead: 내 체력이 0인 [시작, 끝) 구간."""
    d = write_synthetic_session(tmp_path)
    path = d / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["game"].update(game)
    path.write_text(json.dumps(data), encoding="utf-8")
    rows = [
        {
            "t_ms": t + 5_000, "kind": "event", "event_id": i,
            "event_name": "ChampionKill", "event_time_ms": t,
            "payload": {"victim": {"champion": c, "team": team}},
        }
        for i, (t, c, team) in enumerate(deaths)
    ]  # fmt: skip
    if health:
        rows += [
            {
                "t_ms": t + 5_000, "kind": "self_state", "game_time_ms": t,
                "payload": {
                    "current_health": 0 if any(a <= t < b for a, b in dead) else 500.0
                },
            }
            for t in range(500, 600_000, 1_000)
        ]  # fmt: skip
    rows.sort(key=lambda r: r["t_ms"])
    (d / "game_events.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    return d


def test_finds_my_death_and_decision_time(tmp_path):
    d = _session(
        tmp_path,
        [(60_000, "Bravo", "red"), (100_000, "Alpha", "red"), (100_200, "Echo", "blue")],
        dead=[(100_000, 120_000)],
    )  # fmt: skip
    r = select_death_scenes(d, SYNC)
    assert r.champion == "Alpha" and r.hold_reason is None
    (s,) = r.scenes
    assert (s.scene.start_ms, s.scene.decision_ms, s.scene.end_ms) == (75_000, 90_000, 105_000)  # fmt: skip
    assert s.death_ms == 100_000 and s.decision_video_ms == 94_000
    assert s.scene.subject_participant_ids == [7]
    assert s.scene.evidence_ids == []  # 사망은 판단 근거가 아니다
    assert select_death_scenes(d, SYNC).scenes[0].scene.scene_id == s.scene.scene_id


def test_simultaneous_teammate_death_is_held_until_another_death_decides(tmp_path):
    both = [(100_000, "Alpha", "red"), (100_300, "Bravo", "red")]
    one = _session(tmp_path / "a", both, dead=[(100_000, 120_000)])
    r = select_death_scenes(one, SYNC)
    assert r.scenes == [] and r.champion is None and "특정" in r.hold_reason
    two = _session(
        tmp_path / "b",
        [*both, (200_000, "Alpha", "red")],
        dead=[(100_000, 120_000), (200_000, 220_000)],
    )
    assert [s.death_ms for s in select_death_scenes(two, SYNC).scenes] == [100_000, 200_000]  # fmt: skip


def test_no_own_death_is_held(tmp_path):
    r = select_death_scenes(_session(tmp_path, [(100_000, "Bravo", "red")]), SYNC)
    assert r.scenes == [] and r.hold_reason


def test_old_session_needs_champion(tmp_path):
    d = _session(tmp_path, [(100_000, "Alpha", "red")], health=False)
    assert select_death_scenes(d, SYNC).hold_reason
    assert len(select_death_scenes(d, SYNC, champion="Alpha").scenes) == 1
    assert "지정한" in select_death_scenes(d, SYNC, champion="Zulu").hold_reason


def test_unknown_team_is_held(tmp_path):
    d = _session(tmp_path, [(100_000, "Alpha", "red")], player_team=None)
    assert "팀" in select_death_scenes(d, SYNC, champion="Alpha").hold_reason


def test_unverified_time_keeps_scene_without_video_position(tmp_path):
    d = _session(tmp_path, [(100_000, "Alpha", "red")], dead=[(100_000, 120_000)])
    # 판단 시점은 검증됐지만 장면 끝이 검증 구간 밖
    sync = SyncResult(SyncStatus.WARNING, usable=[Span(1_000, 104_000, -4_000.0)])
    (s,) = select_death_scenes(d, sync).scenes
    assert s.decision_video_ms is None
    assert s.scene.sync_status is SyncStatus.UNALIGNED
    (d / "video.mp4").unlink()
    (s,) = select_death_scenes(d, SYNC).scenes
    assert s.scene.video_status is VideoStatus.MISSING and s.decision_video_ms is None


def test_decision_waits_for_respawn_and_early_death_starts_at_zero(tmp_path):
    d = _session(
        tmp_path,
        [(5_000, "Alpha", "red"), (30_000, "Alpha", "red")],
        dead=[(5_000, 24_000), (30_000, 50_000)],
    )
    first, second = select_death_scenes(d, SYNC).scenes
    assert first.scene.start_ms == first.scene.decision_ms == 0
    assert second.scene.decision_ms == 24_500


def test_limit_prefers_scenes_with_verified_video(tmp_path):
    times = [k * 60_000 for k in range(1, 8)]
    d = _session(
        tmp_path,
        [(t, "Alpha", "red") for t in times],
        dead=[(t, t + 20_000) for t in times],
    )
    sync = SyncResult(SyncStatus.WARNING, usable=[Span(150_000, 600_000, -4_000.0)])
    r = select_death_scenes(d, sync)
    assert [s.death_ms for s in r.scenes] == times[2:] and r.omitted == 2


@pytest.mark.parametrize("champion", [None, "Alpha"])
def test_command_reports_and_does_not_change_files(tmp_path, capsys, monkeypatch, champion):  # fmt: skip
    d = _session(tmp_path, [(100_000, "Alpha", "red")], dead=[(100_000, 120_000)])
    monkeypatch.setattr(scene_selection, "synchronize", lambda *_a, **_k: SYNC)
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    args = [str(d), *(["--champion", champion] if champion else [])]
    assert scene_selection.main(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["scenes"][0]["decision_video_ms"] == 94_000
    assert before == {p.name: p.read_bytes() for p in d.iterdir()}


def test_teammate_who_died_with_me_once_is_not_taken_for_me(tmp_path):
    """내 사망 하나가 체력 기록과 어긋나도 동료를 나로 고르지 않는다."""
    d = _session(
        tmp_path,
        [
            (100_000, "Alpha", "red"),
            (100_300, "Bravo", "red"),
            (200_000, "Alpha", "red"),
            (300_000, "Alpha", "red"),  # 이때 체력 0 기록이 빠졌다
        ],
        dead=[(100_000, 120_000), (200_000, 220_000)],
    )
    r = select_death_scenes(d, SYNC)
    assert r.champion is None and r.scenes == []
