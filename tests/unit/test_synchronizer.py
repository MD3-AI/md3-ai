"""시각 연결 검증: 믿을 수 있는 구간만 통과하는지 (합성 자료만 사용)."""

import json

import cv2
import numpy as np
import pytest

from chronos.preprocessing.synchronizer import (
    MinuteCheck,
    check_minutes,
    digit_mask,
    lasting_changes,
    synchronize,
    verify,
)
from chronos.recording.synthetic import write_synthetic_session
from chronos.recording.timeline import SessionTimeline
from chronos.schemas import SyncStatus

MIN = 60_000


def _timeline(minutes=5, offset=-5_000):
    end = minutes * MIN + 30_000
    return SessionTimeline.from_pairs(
        [(g - offset, g) for g in range(1_000, end + 1, 1_000)]
    )


def _checks(*errors):
    return [
        MinuteCheck(k * MIN, e, "ok" if e is not None else "못 찾음")
        for k, e in enumerate(errors, 1)
    ]


def test_all_minutes_verified_is_aligned_and_converts_both_ways():
    r = verify(_timeline(), _checks(30, -40, 0, 20, 10), delay_measured=True)
    assert r.status is SyncStatus.ALIGNED and not r.held
    assert r.video_ms(90_000) == 95_000 and r.game_ms(95_000) == 90_000
    assert r.max_error_ms == 40
    assert r.video_ms(0) is None  # 첫 기준점 전 (로딩 화면)


def test_only_shifted_minutes_are_held():
    r = verify(_timeline(), _checks(3_000, 20, 10, 0, 30), delay_measured=True)
    assert r.status is SyncStatus.WARNING
    assert [(s.game_start_ms, s.game_end_ms) for s in r.held] == [(1_000, 2 * MIN)]
    assert "어긋남" in r.held[0].reason
    assert r.video_ms(90_000) is None and r.video_ms(150_000) == 155_000
    assert r.covers(130_000, 200_000) and not r.covers(100_000, 130_000)


def test_unreadable_minute_holds_both_sides():
    r = verify(_timeline(), _checks(0, 0, None, 0, 0), delay_measured=True)
    assert [(s.game_start_ms, s.game_end_ms) for s in r.usable] == [
        (1_000, 2 * MIN),
        (4 * MIN, 330_000),
    ]
    assert "확인하지 못함" in r.held[0].reason


@pytest.mark.parametrize(
    ("error", "ok"), [(1_000, True), (-1_000, True), (1_001, False)]
)
def test_error_limit_is_one_second(error, ok):
    assert MinuteCheck(MIN, error).passed is ok


def test_one_check_or_unmeasured_delay_holds_everything():
    one = verify(_timeline(), _checks(None, None, 5, None, None), delay_measured=True)
    no_delay = verify(_timeline(), _checks(0, 0, 0, 0, 0), delay_measured=False)
    for r in (one, no_delay):
        assert r.status is SyncStatus.UNALIGNED and not r.usable
        assert r.video_ms(100_000) is None
    assert "시작 지연" in no_delay.held[0].reason


def test_jump_in_game_clock_uses_each_segment_offset():
    pairs = [(g + 5_000, g) for g in range(1_000, 150_000, 1_000)]
    pairs += [(g + 25_000, g) for g in range(150_000, 270_000, 1_000)]
    r = verify(SessionTimeline.from_pairs(pairs), _checks(0, 0, 0, 0), delay_measured=True)  # fmt: skip
    assert r.video_ms(100_000) == 105_000 and r.video_ms(200_000) == 225_000


def test_no_game_time_is_unavailable():
    r = verify(SessionTimeline.from_pairs([]), [], delay_measured=True)
    assert r.status is SyncStatus.UNAVAILABLE and r.video_ms(1_000) is None


def _session(tmp_path, delay):
    d = write_synthetic_session(tmp_path, duration_s=200)
    path = d / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["sync"]["video_delay_ms"] = delay
    data["sync"]["video_delay_source"] = None if delay is None else "manual"
    path.write_text(json.dumps(data), encoding="utf-8")
    return d


def test_synchronize_builds_sync_map_without_touching_files(tmp_path):
    d = _session(tmp_path, 600.0)
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    r = synchronize(d, "art_1", checker=lambda _v, _t: _checks(0, 50, 0))
    assert r.sync_map.status is SyncStatus.ALIGNED and r.sync_map.artifact_id == "art_1"
    assert r.clock_drift_ms == 0.0
    # 영상 0초 = t 400 + 지연 600, 게임 0초 = t 5000 → 영상 = 게임 + 4000
    assert r.video_ms(100_000) == 104_000
    assert r.sync_map.anchors
    assert all(a.video_time_ms - a.game_time_ms == 4_000 for a in r.sync_map.anchors)
    assert before == {p.name: p.read_bytes() for p in d.iterdir()}


def test_synchronize_skips_video_when_delay_unmeasured(tmp_path):
    def fail(_video, _timeline):
        raise AssertionError("지연을 모르면 화면 확인을 하지 않는다")

    r = synchronize(_session(tmp_path, None), "art_1", checker=fail)
    assert r.sync_map.status is SyncStatus.UNALIGNED and r.sync_map.anchors == []


def test_one_frame_flash_is_not_a_digit_change():
    a, b, flash = (np.full((4, 4), v) for v in (False, True, True))
    flashing = [a, a, a, a, flash, a, a, a, a]
    assert max(d for _, d in lasting_changes(range(9), flashing)) == 0
    changed = lasting_changes(range(9), [a, a, a, a, b, b, b, b, b])
    assert [t for t, d in changed if d > 0] == [4]


def test_digit_mask_ignores_dimming():
    crop = np.full((26, 63, 3), 20, np.uint8)
    cv2.putText(crop, "12:34", (4, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (230,) * 3, 1)
    assert (digit_mask(crop) == digit_mask((crop * 0.5).astype(np.uint8))).all()


@pytest.mark.parametrize("late_ms", [0, 2_000])
def test_check_minutes_reads_clock_video_despite_flash(tmp_path, late_ms):
    """가짜 시계 영상: 게임 0:45 에서 시작. 화면 시계가 late_ms 만큼 늦으면 그만큼 나온다."""
    path, fps = tmp_path / "clock.mp4", 10
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (1280, 720))
    for i in range(30 * fps):
        sec = 45 + (i * 1000 // fps - late_ms) // 1000
        frame = np.full((720, 1280, 3), 20, np.uint8)
        cv2.putText(
            frame, f"{sec // 60:02d}:{sec % 60:02d}", (1231, 16),
            cv2.FONT_HERSHEY_SIMPLEX, 0.42, (230,) * 3, 1,
        )  # fmt: skip
        if i == 120:
            frame[:] = 255  # 한 프레임 번쩍임
        out.write(frame)
    out.release()
    timeline = SessionTimeline.from_pairs(
        [(v, v + 45_000) for v in range(0, 30_000, 1_000)]
    )
    (check,) = check_minutes(path, timeline)
    assert check.game_time_ms == MIN
    assert check.error_ms == pytest.approx(late_ms, abs=150)
    assert check.passed is (late_ms == 0)
