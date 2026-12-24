"""경기 시각 ↔ 영상 시각 연결: 믿을 수 있는 구간만 통과시킨다 (WORK_PLAN_B 05).

쉬운 설명:
- 시간을 맞추는 계산은 녹화 파트의 `SessionTimeline` 이 한다. 여기서는 그 결과를 검증한다.
- 화면의 게임 시계는 1분마다 분 숫자가 바뀐다. 예측한 순간에 정말 바뀌는지
  분마다 확인하고, 1초 넘게 어긋나거나 확인이 안 되는 구간은 보류한다.
- 보류한 구간의 변환 결과는 None 이다. 이때는 영상 없이 로그만 쓴다.

왜 필요한가:
- 게임 시각끼리 잘 맞아도(`session.sync.status = aligned`) 영상 화면은 어긋날 수 있다.
  영상 시작 지연을 못 쟀거나, 캡처가 멈춰 옛 화면이 들어간 경우다.

제한:
- 확인은 1분 간격이다. 두 확인 지점 사이에서 잠깐 멈췄다 돌아온 것은 못 잡는다.
- 화면 시계가 기본 위치에 있어야 한다(본인 시점은 오른쪽 위, 리플레이는 위쪽 가운데). 1분 경계가 2번 이상 확인되지 않으면 모두 보류한다.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from functools import partial
from itertools import pairwise
from pathlib import Path
from statistics import median

import cv2
import numpy as np

from chronos.recording.hud_clock import (
    MIN_SECOND_TICKS,
    MINUTE_RATIO,
    MINUTE_ZONE,
    _minute_change_ticks,
    _minute_from_zone,
    _scan,
    clock_region,
)
from chronos.recording.session_format import load_session, read_anchors
from chronos.recording.timeline import MIN_POINTS, Segment, SessionTimeline
from chronos.schemas import CaptureMode, SyncAnchor, SyncMap, SyncStatus

MINUTE_MS = 60_000
# 보정 후 허용 오차 (DEVELOPMENT_GUIDE 동기화 기준)
MAX_ERROR_MS = 1_000
# 하나는 시작 지연을 정하는 데, 다른 하나는 그 값을 검증하는 데 필요하다
MIN_PASSED_CHECKS = 2
# 예측 시각 앞뒤로 훑는 범위. 초 바뀜 8번 이상이 들어가야 한다
SCAN_BEFORE_MS = 9_000
SCAN_AFTER_MS = 4_000
SCAN_WORKERS = 4
# 시계 영역에서 이 비율 넘게 글자 모양이 바뀌면 숫자가 바뀐 것으로 본다
MIN_DIGIT_CHANGE = 0.008
# 깜빡임을 거르려고 앞뒤로 몇 장까지 비교할지
HOLD_FRAMES = 2
# 초 바뀜은 정확히 1초 간격이다. 30fps 두 프레임까지의 흔들림만 허용한다
SECOND_JITTER_MS = 70


@dataclass(frozen=True)
class MinuteCheck:
    """분 경계 하나를 화면 시계와 대조한 결과."""

    game_time_ms: int
    error_ms: float | None  # 실제 화면 - 예측. None 이면 화면에서 못 찾음
    why: str = "ok"

    @property
    def passed(self) -> bool:
        return self.error_ms is not None and abs(self.error_ms) <= MAX_ERROR_MS


@dataclass(frozen=True)
class Span:
    """게임 시각 구간 [start, end]. reason 이 있으면 보류한 구간이다."""

    game_start_ms: int
    game_end_ms: int
    offset_ms: float  # game_time_ms - video_time_ms
    reason: str | None = None


@dataclass
class SyncResult:
    status: SyncStatus
    usable: list[Span] = field(default_factory=list)
    held: list[Span] = field(default_factory=list)
    checks: list[MinuteCheck] = field(default_factory=list)
    clock_drift_ms: float | None = None  # 처음과 끝 기준점의 offset 차이
    sync_map: SyncMap | None = None

    @property
    def max_error_ms(self) -> float | None:
        """통과한 확인 지점의 가장 큰 오차."""
        errors = [abs(c.error_ms) for c in self.checks if c.passed]
        return max(errors, default=None)

    def video_ms(self, game_ms: float) -> int | None:
        """게임 시각 → 영상 시각. 검증되지 않은 구간이면 None."""
        for s in self.usable:
            if s.game_start_ms <= game_ms <= s.game_end_ms:
                return round(game_ms - s.offset_ms)
        return None

    def game_ms(self, video_ms: float) -> int | None:
        """영상 시각 → 게임 시각. 검증되지 않은 구간이면 None."""
        for s in self.usable:
            game = round(video_ms + s.offset_ms)
            if s.game_start_ms <= game <= s.game_end_ms:
                return game
        return None

    def covers(self, game_start_ms: int, game_end_ms: int) -> bool:
        """장면 전체가 검증된 한 구간 안에 있는가."""
        return any(
            s.game_start_ms <= game_start_ms and game_end_ms <= s.game_end_ms
            for s in self.usable
        )


def minute_marks(segment: Segment) -> list[int]:
    first = segment.game_start_ms // MINUTE_MS + 1
    last = segment.game_end_ms // MINUTE_MS
    return [k * MINUTE_MS for k in range(first, last + 1)]


def check_minutes(
    video: Path, timeline: SessionTimeline, *, layout: str = "live"
) -> list[MinuteCheck]:
    """모든 분 경계에서 화면 시계가 예측한 순간에 바뀌는지 잰다."""
    marks = [
        (g, round(g - s.offset_ms)) for s in timeline.segments for g in minute_marks(s)
    ]
    with ThreadPoolExecutor(SCAN_WORKERS) as pool:
        return list(pool.map(lambda m: _check_one(video, *m, layout), marks))


def _check_one(
    video: Path, game_ms: int, predicted_ms: int, layout: str
) -> MinuteCheck:
    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            return MinuteCheck(game_ms, None, "영상을 열 수 없음")
        start, end = predicted_ms - SCAN_BEFORE_MS, predicted_ms + SCAN_AFTER_MS
        if layout == "replay":
            changed_at, why = _replay_minute_change(cap, start, end)
        else:
            changed_at, why = find_minute_change(_digit_changes(cap, start, end))
    finally:
        cap.release()
    if changed_at is None:
        return MinuteCheck(game_ms, None, why)
    return MinuteCheck(game_ms, round(changed_at - predicted_ms, 1))


def _replay_minute_change(
    cap: cv2.VideoCapture, start_ms: int, end_ms: int
) -> tuple[float | None, str]:
    """리플레이 시계는 변화 크기로 분 바뀜을 가르기 어려워 분 글자 모양을 먼저 본다."""
    scans = _scan(cap, start_ms, end_ms, ("replay",))
    _, ticks, why = _minute_change_ticks(scans["replay"])
    if not ticks:
        return None, why
    changed_at = _minute_from_zone(scans[MINUTE_ZONE], ticks)
    if changed_at is not None:
        return changed_at, "ok"
    return find_minute_change([(t, d / 255) for t, d in scans["replay"]])


def digit_mask(crop: np.ndarray) -> np.ndarray:
    """시계 글자만 1, 배경은 0. 화면이 번쩍이거나 어두워져도 글자 모양은 그대로다."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
    low, high = float(gray.min()), float(gray.max())
    return gray > (low + high) / 2


def _digit_changes(
    cap: cv2.VideoCapture, start_ms: int, end_ms: int
) -> list[tuple[float, float]]:
    """[start, end] 영상 구간을 읽어 (프레임 시각, 글자 모양이 바뀐 정도) 목록."""
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0, start_ms))
    times: list[float] = []
    masks: list[np.ndarray] = []
    while True:
        ok, frame = cap.read()
        t = float(cap.get(cv2.CAP_PROP_POS_MSEC))
        if not ok or t > end_ms:
            return lasting_changes(times, masks)
        if t < start_ms:
            continue
        x0, y0, x1, y1 = clock_region(frame.shape[1], frame.shape[0])
        times.append(t)
        masks.append(digit_mask(frame[y0:y1, x0:x1]))


def lasting_changes(
    times: Sequence[float], masks: Sequence[np.ndarray]
) -> list[tuple[float, float]]:
    """바뀐 뒤 그대로 유지된 변화만 센다.

    화면이 한두 프레임 깜빡이면 변화가 크지만 곧 되돌아온다. 숫자가 바뀐 것은 앞뒤
    HOLD_FRAMES 장과 비교해도 여전히 다르다.
    """

    def diff(i: int, j: int) -> float:
        return float((masks[i] != masks[j]).mean())

    return [
        (
            times[i],
            min(
                diff(i - 1, i),
                diff(i - 1, i + HOLD_FRAMES),
                diff(i - 1 - HOLD_FRAMES, i),
            ),
        )
        for i in range(HOLD_FRAMES + 1, len(masks) - HOLD_FRAMES)
    ]


def second_ticks(ticks: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """1초 간격으로 이어지는 변화만 남긴다.

    화면 효과나 사망 화면은 초 바뀜보다 크게 변하지만 1초 간격에 맞지 않는다. 간격은 예측
    시각이 아니라 화면의 변화끼리 맞추므로, 영상이 정말 어긋난 경우도 그대로 드러난다.
    """
    best: dict[int, tuple[float, float]] = {}
    for base, _ in ticks:
        group: dict[int, tuple[float, float]] = {}
        for t, d in ticks:
            k = round((t - base) / 1000)
            if abs(t - base - k * 1000) <= SECOND_JITTER_MS and (
                k not in group or d > group[k][1]
            ):
                group[k] = (t, d)
        if len(group) > len(best):
            best = group
    return sorted(best.values())


def find_minute_change(
    changes: Sequence[tuple[float, float]],
) -> tuple[float | None, str]:
    """분이 바뀐 순간. 분·초 숫자가 함께 바뀌어 평소 초 바뀜보다 변화가 크다."""
    ticks = second_ticks([(t, d) for t, d in changes if d >= MIN_DIGIT_CHANGE])
    if len(ticks) < MIN_SECOND_TICKS:
        return None, f"초 바뀜 {len(ticks)}번뿐"
    best_t, best = max(ticks, key=lambda x: x[1])
    if best < MINUTE_RATIO * median(d for _, d in ticks):
        return None, "분 바뀜이 보통 초 바뀜과 구분되지 않음"
    return best_t, "ok"


def verify(
    timeline: SessionTimeline,
    checks: Sequence[MinuteCheck],
    *,
    delay_measured: bool,
) -> SyncResult:
    """계산된 시간표와 화면 확인 결과로 쓸 구간과 보류할 구간을 나눈다."""
    checks = sorted(checks, key=lambda c: c.game_time_ms)
    if not timeline.segments:
        return SyncResult(SyncStatus.UNAVAILABLE, checks=checks)

    reason = None
    if not delay_measured:
        reason = "영상 시작 지연을 재지 못함"
    elif sum(c.passed for c in checks) < MIN_PASSED_CHECKS:
        reason = f"화면 시계 확인이 {MIN_PASSED_CHECKS}번 미만"

    usable: list[Span] = []
    held: list[Span] = []
    for seg in timeline.segments:
        why = reason or (
            f"기준점 {MIN_POINTS}개 미만" if seg.points < MIN_POINTS else None
        )
        if why:
            held.append(Span(seg.game_start_ms, seg.game_end_ms, seg.offset_ms, why))
            continue
        good, bad = _split(seg, checks)
        usable += good
        held += bad

    if not usable:
        status = SyncStatus.UNALIGNED
    else:
        status = SyncStatus.WARNING if held else SyncStatus.ALIGNED
    return SyncResult(status, usable, held, checks)


def _split(
    seg: Segment, checks: Sequence[MinuteCheck]
) -> tuple[list[Span], list[Span]]:
    """확인 지점 사이 칸마다 판정한다. 양 끝(또는 구간 끝쪽 한 곳)이 통과해야 쓴다."""
    found = {c.game_time_ms: c for c in checks}
    marks = minute_marks(seg)
    edges = [seg.game_start_ms, *marks, seg.game_end_ms]
    good: list[Span] = []
    bad: list[Span] = []
    for start, end in pairwise(edges):
        ends = [found.get(g) for g in (start, end) if g in marks]
        ok = bool(ends) and all(c is not None and c.passed for c in ends)
        why = None
        if not ok:
            shifted = any(c is not None and c.error_ms is not None and not c.passed
                          for c in ends)  # fmt: skip
            why = (
                f"화면 시계와 {MAX_ERROR_MS}ms 넘게 어긋남"
                if shifted
                else "화면 시계로 확인하지 못함"
            )
        group = good if ok else bad
        prev = group[-1] if group else None
        if prev and prev.game_end_ms == start and prev.reason == why:
            group[-1] = Span(prev.game_start_ms, end, seg.offset_ms, why)
        elif end > start:
            group.append(Span(start, end, seg.offset_ms, why))
    return good, bad


def _usable_anchors(
    anchors: Sequence[SyncAnchor], result: SyncResult
) -> list[SyncAnchor]:
    """검증된 구간 안에 있고 그 구간의 offset 과 맞는 기준점만 (로딩 화면 값 제외)."""
    out = []
    for a in anchors:
        video = result.video_ms(a.game_time_ms)
        if video is not None and abs(video - a.video_time_ms) <= MAX_ERROR_MS:
            out.append(a)
    return out


def synchronize(
    session_dir: Path,
    artifact_id: str,
    *,
    checker: Callable[[Path, SessionTimeline], Sequence[MinuteCheck]] | None = None,
) -> SyncResult:
    """녹화 세션 하나를 검증하고 공통 계약 SyncMap 까지 만든다. 파일은 바꾸지 않는다."""
    session = load_session(session_dir)
    timeline = SessionTimeline.load(session_dir)
    video = session_dir / Path(session.video.relative_path).name
    if checker is None:
        pov = session.capture_mode is CaptureMode.POV_RECORDING
        checker = partial(check_minutes, layout="live" if pov else "replay")
    measured = session.sync.video_delay_ms is not None
    checks = checker(video, timeline) if measured and video.is_file() else []
    result = verify(timeline, checks, delay_measured=measured)

    anchors = _usable_anchors(read_anchors(session, session_dir.parents[1]), result)
    if len(anchors) >= 2 and len(timeline.segments) == 1:
        first, last = anchors[0], anchors[-1]
        result.clock_drift_ms = float(
            (last.game_time_ms - last.video_time_ms)
            - (first.game_time_ms - first.video_time_ms)
        )
    result.sync_map = SyncMap(
        sync_id=f"sync_{session.session_id}",
        artifact_id=artifact_id,
        anchors=anchors,
        drift_ms=result.clock_drift_ms,
        status=result.status,
        config_hash=session.config_hash,
    )
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화 세션의 시각 연결 검증 (읽기 전용)")
    ap.add_argument("sessions", nargs="+", type=Path, help="세션 폴더 (rec_...)")
    args = ap.parse_args(argv)
    for d in args.sessions:
        r = synchronize(d, artifact_id=d.name)
        print(
            json.dumps(
                {
                    "session": d.name,
                    "status": r.status.value,
                    "checks_passed": sum(c.passed for c in r.checks),
                    "checks": len(r.checks),
                    "max_error_ms": r.max_error_ms,
                    "clock_drift_ms": r.clock_drift_ms,
                    "usable": [asdict(s) for s in r.usable],
                    "held": [asdict(s) for s in r.held],
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
