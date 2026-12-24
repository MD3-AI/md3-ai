"""화면 게임 시계로 영상 시작 지연 재기 테스트. 직접 그린 합성 영상만 쓴다 (실제 게임 화면 아님)."""

import cv2
import numpy as np
import pytest

from chronos.recording.hud_clock import clock_region, measure_video_delay
from chronos.recording.timeline import SessionTimeline

W, H, FPS = 960, 540, 10
TRUE_DELAY_MS = 2300  # 영상 0초가 녹화기 기준보다 2.3초 늦음
OFFSET_MS = -30_000  # 지연 0 으로 볼 때 게임 시각 = 영상 시각 - 30초


def _write_clock_video(path, start_ms, end_ms, *, draw_clock=True, layout="live"):
    """게임 시계(분:초)를 그린 영상 (live: 오른쪽 위, replay: 위쪽 가운데).
    실제 게임 시각 = 영상 + OFFSET + 지연."""
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    assert vw.isOpened()
    x0, _, x1, y1 = clock_region(W, H, layout)
    for i in range(int((end_ms - start_ms) * FPS / 1000)):
        v = start_ms + i * 1000 / FPS
        img = np.full((H, W, 3), 40, np.uint8)
        g = max(0, int(v + OFFSET_MS + TRUE_DELAY_MS))
        if draw_clock:
            text = f"{g // 60000:02d}:{(g // 1000) % 60:02d}"
            (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_PLAIN, 0.9, 1)
            # live 는 오른쪽 정렬(실제 HUD 처럼), replay 는 가운데 정렬
            x = x1 - tw - 1 if layout == "live" else (x0 + x1 - tw) // 2
            cv2.putText(img, text, (x, y1 - 2), cv2.FONT_HERSHEY_PLAIN, 0.9,
                        (230, 230, 230), 1, cv2.LINE_AA)  # fmt: skip
        vw.write(img)
    vw.release()


def _timeline():
    # 녹화 중 1초마다 받은 게임 시각 (지연 0 가정으로 계산한 영상 시각 기준)
    pairs = [(v, v + OFFSET_MS) for v in range(31_000, 160_000, 1000)]
    return SessionTimeline.from_pairs(pairs)


def test_measures_start_delay_from_minute_change(tmp_path):
    video = tmp_path / "v.mp4"
    _write_clock_video(video, 0, 165_000)
    r = measure_video_delay(video, _timeline())
    assert r.delay_ms is not None, r
    assert abs(r.delay_ms - TRUE_DELAY_MS) <= 1000 / FPS + 1
    assert r.note == "ok" and r.layout == "live"


def test_measures_start_delay_from_replay_clock(tmp_path):
    video = tmp_path / "v.mp4"
    _write_clock_video(video, 0, 165_000, layout="replay")
    r = measure_video_delay(video, _timeline())
    assert r.delay_ms is not None, r
    assert abs(r.delay_ms - TRUE_DELAY_MS) <= 1000 / FPS + 1
    assert r.layout == "replay"


def test_no_clock_on_screen_gives_none(tmp_path):
    video = tmp_path / "v.mp4"
    _write_clock_video(video, 0, 165_000, draw_clock=False)
    r = measure_video_delay(video, _timeline())
    assert r.delay_ms is None
    assert r.checks and all(c["delay_ms"] is None for c in r.checks)


def test_delay_shifts_timeline():
    pairs = [(v, v + OFFSET_MS) for v in range(31_000, 160_000, 1000)]
    tl0 = SessionTimeline.from_pairs(pairs, video_start_t_ms=100)
    # 같은 기록을 지연 2.3초로 다시 읽으면 영상 시각이 2.3초 앞당겨진다
    tl = SessionTimeline.from_pairs(
        [(v - TRUE_DELAY_MS, g) for v, g in pairs], video_start_t_ms=100 + TRUE_DELAY_MS
    )
    assert tl.video_ms(60_000) == tl0.video_ms(60_000) - TRUE_DELAY_MS
    assert tl.t_ms_from_game(60_000) == tl0.t_ms_from_game(60_000)


@pytest.mark.parametrize("w,h", [(1920, 1080), (2560, 1440)])
def test_clock_region_scales_with_height(w, h):
    x0, y0, x1, y1 = clock_region(w, h)
    assert 0 < x0 < x1 <= w and 0 <= y0 < y1 < h * 0.05
    x0, y0, x1, y1 = clock_region(w, h, "replay")
    assert x0 < w / 2 < x1 and h * 0.06 < y0 < y1 < h * 0.1
    with pytest.raises(ValueError):
        clock_region(w, h, "spectator")
