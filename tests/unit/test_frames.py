"""vision/frames.py 테스트.

실제 경기 영상은 쓰지 않는다. 테스트마다 아주 작은 합성 영상을 만들어 쓴다.
합성 영상의 k번째 프레임은 밝기가 k*12 인 단색 화면이라,
꺼낸 프레임의 밝기를 보면 몇 번째 프레임인지 알 수 있다.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from chronos.vision.frames import (
    FRAME_OK,
    FRAME_OUT_OF_RANGE,
    FrameReadError,
    frame_index_to_time_ms,
    probe_video,
    read_frames_at,
    time_to_frame_index,
    uniform_times_ms,
    window_times_ms,
)

FPS = 10.0
N_FRAMES = 20  # 10fps × 20장 = 2초짜리 영상
W, H = 64, 48
STEP = 12  # 프레임마다 밝기 증가량


@pytest.fixture
def tiny_video(tmp_path):
    """2초짜리 합성 영상 파일을 만든다 (MJPG/AVI: opencv-headless 에서 안정적으로 써짐)."""
    path = tmp_path / "tiny.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), FPS, (W, H))
    assert writer.isOpened()
    for k in range(N_FRAMES):
        writer.write(np.full((H, W, 3), k * STEP, dtype=np.uint8))
    writer.release()
    return path


def _which_frame(image: np.ndarray) -> int:
    """프레임 밝기로 몇 번째 프레임인지 역산 (JPEG 압축 오차는 반올림으로 흡수)."""
    return round(float(image.mean()) / STEP)


def test_probe_reads_basic_info(tiny_video):
    p = probe_video(tiny_video)
    assert (p.width, p.height) == (W, H)
    assert p.fps == pytest.approx(FPS)
    assert p.frame_count == N_FRAMES
    assert p.duration_ms == 2000


def test_time_to_frame_index_uses_frame_on_screen():
    # 10fps: 프레임 3은 300ms~399ms 동안 화면에 있다
    assert time_to_frame_index(300, FPS) == 3
    assert time_to_frame_index(399, FPS) == 3
    assert time_to_frame_index(400, FPS) == 4
    # 30fps 경계값: 1000ms 는 정확히 30번 프레임 시작 (부동소수 오차로 29가 되면 안 됨)
    assert time_to_frame_index(1000, 30.0) == 30
    assert frame_index_to_time_ms(30, 30.0) == 1000


def test_read_frames_returns_the_right_frame(tiny_video):
    frames = read_frames_at(tiny_video, [0, 350, 1000, 1999])
    assert [f.status for f in frames] == [FRAME_OK] * 4
    assert [f.frame_index for f in frames] == [0, 3, 10, 19]
    assert [_which_frame(f.image) for f in frames] == [0, 3, 10, 19]
    # 요청 시각(350)과 실제 프레임 시각(300)을 둘 다 남긴다
    assert frames[1].requested_video_time_ms == 350
    assert frames[1].video_time_ms == 300


def test_out_of_order_and_repeated_times_keep_request_order(tiny_video):
    frames = read_frames_at(tiny_video, [1500, 200, 1500])
    assert [_which_frame(f.image) for f in frames] == [15, 2, 15]


def test_out_of_range_is_marked_not_raised(tiny_video):
    # 영상 길이(2000ms) 이상이나 음수 시각은 예외 대신 상태로 표시하고 이미지는 비운다
    frames = read_frames_at(tiny_video, [-1, 2000, 5000, 100])
    assert [f.status for f in frames] == [
        FRAME_OUT_OF_RANGE,
        FRAME_OUT_OF_RANGE,
        FRAME_OUT_OF_RANGE,
        FRAME_OK,
    ]
    assert all(f.image is None and f.video_time_ms is None for f in frames[:3])


def test_missing_file_raises_clear_error(tmp_path):
    with pytest.raises(FrameReadError, match="video_not_found"):
        probe_video(tmp_path / "nope.mp4")


def test_unreadable_file_raises_clear_error(tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video")
    with pytest.raises(FrameReadError):
        read_frames_at(bad, [0])


def test_time_helpers():
    assert uniform_times_ms(0, 3000, 1000) == [0, 1000, 2000, 3000]
    # 교전 순간 앞 5초 ~ 뒤 4초, 1초 간격 = 10장 (기존 한타 프레임 추출과 같은 규칙)
    assert window_times_ms(10_000, before_ms=5000, after_ms=4000, step_ms=1000) == list(
        range(5000, 14_001, 1000)
    )
    # 영상 시작 직후 순간이면 0 미만은 잘라낸다
    assert window_times_ms(2000, before_ms=5000, after_ms=1000, step_ms=1000) == [
        0,
        1000,
        2000,
        3000,
    ]
    with pytest.raises(ValueError):
        uniform_times_ms(0, 1000, 0)
