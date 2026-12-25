"""하이라이트 시계: 숫자를 읽고, 이어지는 구간만 묶고, 못 읽으면 답하지 않는다."""

import cv2
import numpy as np

from chronos.vision.clip_clock import (
    HIGH,
    LEFT,
    SCALE,
    TOP,
    WIDE,
    Span,
    join_reads,
    read_clock,
    templates,
)  # fmt: skip


def screen(text, height=720):
    big = np.full((18 * SCALE, 52 * SCALE), 20, np.uint8)
    for x, d in zip(LEFT, text, strict=True):
        big[TOP : TOP + HIGH, x : x + WIDE] = np.maximum(templates()[int(d)], 20)
    s = height / 720
    small = cv2.resize(
        big, (round(52 * s), round(18 * s)), interpolation=cv2.INTER_AREA
    )
    frame = np.zeros((height, height * 16 // 9, 3), np.uint8)
    y, x = int(48 * s), int(frame.shape[1] / 2 - 26 * s)
    frame[y : y + small.shape[0], x : x + small.shape[1]] = small[..., None]
    return frame


def test_clock_is_read_at_common_sizes():
    for height in (720, 1080, 1440):
        for text, seconds in (("0305", 185), ("2748", 1668), ("1956", 1196)):
            assert read_clock(screen(text, height)) == seconds


def test_no_clock_gives_no_answer():
    assert read_clock(np.zeros((720, 1280, 3), np.uint8)) is None
    noise = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), np.uint8)
    assert read_clock(noise) is None
    assert read_clock(screen("1279")) is None  # 79초는 없다


def test_hidden_clock_between_matching_ends_is_one_span():
    reads = [(0.0, 670), (0.2, 670), (15.0, 685), (15.2, 686)]
    [span] = join_reads(reads, 15.7)
    assert (span.video_start, span.video_end, span.verified) == (0.0, 15.2, True)
    assert abs(span.offset + 670.8) < 0.5


def test_cut_video_becomes_separate_spans():
    reads = [(0.0, 100), (5.0, 105), (6.0, 160), (9.0, 163)]
    spans = join_reads(reads, 9.0)
    assert [(s.video_start, s.video_end) for s in spans] == [(0, 5), (6, 9)]


def test_rest_of_the_clip_is_only_an_estimate():
    first, rest = join_reads([(0.0, 185), (0.2, 185)], 24.0)
    assert first.verified and rest == Span(0.2, 24.0, first.offset, False)
    assert join_reads([(3.0, 999)], 24.0) == []  # 한 번만 읽힌 값은 믿지 않는다
