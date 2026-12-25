"""하이라이트 영상 위쪽 가운데의 게임 시계를 읽어 영상 시각과 경기 시각을 잇는다.

하이라이트는 중간이 잘려 있을 수 있어 시작 시각만으로 맞추지 않는다. 앞뒤에서 읽은 시계가
같은 속도로 이어지는 구간만 확인된 것으로 본다. 시계 말고 다른 글자는 읽지 않는다.
16:9 리플레이 화면의 기본 HUD 크기만 지원한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from chronos.vision.clock_digits import DIGITS

SCALE = 3  # 720p 기준 확대 배율
LEFT, TOP, WIDE, HIGH = (47, 65, 94, 112), 13, 18, 28  # 확대한 칸 안의 숫자 자리
MIN_SCORE, MIN_MARGIN = 0.75, 0.04
MIN_READS = 2
DRIFT = 0.5  # 녹화 화면이 잠깐 밀리는 정도. 이보다 크면 잘리거나 빨리 감은 곳이다


@dataclass(frozen=True)
class Span:
    """영상 구간. 영상 초 = 경기 초 + offset."""

    video_start: float
    video_end: float
    offset: float
    verified: bool  # 구간 양 끝에서 시계를 확인했는지


def cells(frame: np.ndarray) -> list[np.ndarray]:
    """시계 네 자리의 자리. 글자가 조금 밀릴 수 있어 둘레를 여유 있게 자른다."""
    h, w = frame.shape[:2]
    s = h / 720
    crop = frame[int(48 * s) : int(66 * s), int(w / 2 - 26 * s) : int(w / 2 + 26 * s)]
    if not crop.size:
        return []
    gray = cv2.resize(
        cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
        (52 * SCALE, 18 * SCALE),
        interpolation=cv2.INTER_CUBIC,
    )
    return [gray[TOP - 2 : TOP + HIGH + 2, x - 3 : x + WIDE + 3] for x in LEFT]


@lru_cache(maxsize=1)
def templates() -> tuple[np.ndarray, ...]:
    return tuple(
        np.array([int(c, 16) * 17 for c in d], np.uint8).reshape(HIGH, WIDE)
        for d in DIGITS
    )


def read_clock(frame: np.ndarray) -> int | None:
    """MM:SS → 초. 네 자리가 모두 분명할 때만 답한다."""
    digits = []
    for cell in cells(frame):
        score = [
            float(cv2.matchTemplate(cell, t, cv2.TM_CCOEFF_NORMED).max())
            for t in templates()
        ]
        order = np.argsort(score)[::-1]
        if (
            score[order[0]] < MIN_SCORE
            or score[order[0]] - score[order[1]] < MIN_MARGIN
        ):
            return None
        digits.append(int(order[0]))
    if len(digits) != 4 or digits[2] > 5:
        return None
    a, b, c, d = digits
    return (a * 10 + b) * 60 + c * 10 + d


def join_reads(reads: list[tuple[float, int]], duration: float) -> list[Span]:
    """(영상 초, 시계 초) → 구간. 시계는 초를 버림하므로 각 읽기는 1초 폭의 범위를 준다."""
    runs: list[list] = []  # [첫 시각, 끝 시각, 하한, 상한, 개수]
    for t, clock in reads:
        low, high = t - clock - 1, t - clock
        if runs:
            r = runs[-1]
            lo, hi = max(r[2], low), min(r[3], high)
            if lo <= hi + DRIFT:
                runs[-1] = [r[0], t, min(lo, hi), max(lo, hi), r[4] + 1]
                continue
        runs.append([t, t, low, high, 1])
    runs = [r for r in runs if r[4] >= MIN_READS]
    spans = [Span(a, b, (lo + hi) / 2, True) for a, b, lo, hi, _ in runs]
    if len(spans) == 1:  # 시작에서만 보였으면 끝까지 이어진다고 추정한다
        s = spans[0]
        if s.video_end < duration - 2:
            spans.append(Span(s.video_end, duration, s.offset, False))
    return spans


def clip_spans(path: Path) -> list[Span]:
    stat = path.stat()
    return list(_spans(str(path), stat.st_size, stat.st_mtime_ns))


@lru_cache(maxsize=64)
def _spans(path: str, size: int, modified: int) -> tuple[Span, ...]:
    video = cv2.VideoCapture(path)
    reads, t, last = [], 0.0, -1.0
    try:
        while video.grab():
            t = video.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if t - last < 0.09:
                continue
            last = t
            ok, frame = video.retrieve()
            clock = read_clock(frame) if ok else None
            if clock is not None:
                reads.append((t, clock))
    finally:
        video.release()
    return tuple(join_reads(reads, t))
