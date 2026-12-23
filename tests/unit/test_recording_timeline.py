"""시간 맞추기(게임 시각 ↔ 영상 시각) 테스트. 가짜 숫자만 쓴다."""

import json

from chronos.recording.timeline import SessionTimeline, apply_to_session, main
from chronos.schemas.contracts import SyncStatus


def test_single_segment_is_aligned_and_converts_both_ways():
    # 영상 30초 지점에서 게임 0초가 시작 → offset -30000, 약간의 흔들림
    pairs = [(30_000 + 1000 * i + (i % 3) * 20, 1000 * i) for i in range(1, 60)]
    tl = SessionTimeline.from_pairs(pairs, video_start_t_ms=500)
    assert tl.sync_status is SyncStatus.ALIGNED
    assert len(tl.segments) == 1
    off = tl.main_segment.offset_ms
    assert -30_040 <= off <= -30_000
    assert tl.sync_fields()["fit_residual_ms_p95"] <= 40
    v = tl.video_ms(10_000)
    assert abs(v - 40_000) <= 40
    assert tl.game_ms(v) == 10_000
    assert tl.t_ms_from_game(10_000) == v + 500
    assert tl.game_ms_from_t(v + 500) == 10_000
    # 게임 시작 전 영상(로딩 화면)은 게임 시각이 없다
    assert tl.game_ms(5_000) is None


def test_loading_screen_zeros_and_stalls_are_ignored():
    pairs = [(1000 * i, 0) for i in range(5)]  # 로딩 중 gameTime 0
    pairs += [(5000 + 1000 * i, 10) for i in range(5)]  # 실제로 본 값: 10ms 로 멈춤
    pairs += [(10_000 + 1000 * i, 1000 * i) for i in range(1, 20)]
    pairs += [(29_500, 18_000)]  # 같은 게임 시각이 다시 옴 (멈춘 응답)
    tl = SessionTimeline.from_pairs(pairs)
    assert tl.sync_status is SyncStatus.ALIGNED
    assert tl.main_segment.offset_ms == -10_000


def test_pause_splits_segments_and_warns():
    a = [(1000 * i, 1000 * i) for i in range(1, 30)]  # offset 0
    b = [(60_000 + 1000 * i, 30_000 + 1000 * i) for i in range(40)]  # 30초 멈춤 뒤
    tl = SessionTimeline.from_pairs(a + b)
    assert len(tl.segments) == 2
    assert tl.sync_status is SyncStatus.WARNING
    assert tl.main_segment.offset_ms == -30_000  # 점이 더 많은 구간
    assert tl.video_ms(10_000) == 10_000  # 앞 구간
    assert tl.video_ms(50_000) == 80_000  # 뒤 구간
    assert any("구간" in w for w in tl.warnings())


def test_no_points_is_unavailable():
    tl = SessionTimeline.from_pairs([])
    assert tl.sync_status is SyncStatus.UNAVAILABLE
    assert tl.sync_fields() == {
        "status": "unavailable", "game_time_offset_ms": None, "fit_residual_ms_p95": None
    }  # fmt: skip
    assert tl.video_ms(1000) is None


def _write_session(d, *, game_lines, clock_lines):
    d.mkdir()
    (d / "game_events.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in game_lines), encoding="utf-8"
    )
    (d / "clock.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in clock_lines), encoding="utf-8"
    )
    rel = d.name
    session = {
        "schema_version": "rec-0.1",  # 옛 세션도 채울 수 있어야 한다
        "session_id": d.name,
        "status": "completed",
        "recorder_version": "test",
        "config_hash": "x",
        "started_at_utc": "2000-01-01T00:00:00Z",
        "ended_at_utc": "2000-01-01T00:01:00Z",
        "video": {
            "relative_path": f"{rel}/video.mp4",
            "capture_method": "fake",
            "encoder": "libx264",
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "capture_region_px": [0, 0, 1920, 1080],
            "video_start_t_ms": 200,
            "duration_ms": 60_000,
        },
        "inputs": {"enabled": False},
        "game_events": {"enabled": True, "relative_path": f"{rel}/game_events.jsonl"},
        "sync": {"relative_path": f"{rel}/clock.jsonl", "status": "unaligned"},
    }
    session["warnings"] = ["영상 시작 지연 미측정: 예시"]
    (d / "session.json").write_text(json.dumps(session), encoding="utf-8")


def test_backfill_old_session_uses_game_time_lines(tmp_path, capsys):
    d = tmp_path / "rec_old"
    game = [{"t_ms": 1200 + 1000 * i, "kind": "game_time", "game_time_ms": 1000 * i}
            for i in range(1, 10)]  # fmt: skip
    _write_session(d, game_lines=game, clock_lines=[])
    dry = apply_to_session(d, write=False)
    assert dry["status"] == "aligned" and dry["source"] == "game_events"
    assert json.loads((d / "session.json").read_text())["sync"]["status"] == "unaligned"

    assert main([str(d), "--write"]) == 0
    sync = json.loads((d / "session.json").read_text(encoding="utf-8"))["sync"]
    # 영상 시각 = t - 200 → game - video = -1000
    assert sync == {
        "relative_path": "rec_old/clock.jsonl", "status": "aligned",
        "game_time_offset_ms": -1000.0, "fit_residual_ms_p95": 0.0,
        "video_delay_ms": None, "video_delay_source": None,
    }  # fmt: skip
    assert "aligned" in capsys.readouterr().out

    # 시작 지연을 손으로 정하면 offset 이 그만큼 바뀌고 다시 읽을 때도 반영된다
    assert main([str(d), "--write", "--video-delay-ms", "700"]) == 0
    sync = json.loads((d / "session.json").read_text(encoding="utf-8"))["sync"]
    assert sync["video_delay_ms"] == 700.0 and sync["video_delay_source"] == "manual"
    assert sync["game_time_offset_ms"] == -300.0
    assert SessionTimeline.load(d).video_ms(5000) == 5300
    # 지연을 정했으니 '시작 시각 미측정' 경고는 남지 않는다
    assert not any("미측정" in w for w in json.loads(
        (d / "session.json").read_text(encoding="utf-8"))["warnings"])  # fmt: skip


def test_falls_back_to_clock_lines(tmp_path):
    d = tmp_path / "rec_clock"
    clock = [{"t_ms": 10_200 * i, "video_time_ms": 10_200 * i - 200,
              "game_time_ms": 10_200 * i - 5_000, "source": "live_client"}
             for i in range(1, 5)]  # fmt: skip
    _write_session(d, game_lines=[], clock_lines=clock)
    tl = SessionTimeline.load(d)
    assert tl.source == "clock"
    assert tl.main_segment.offset_ms == -4_800
