"""영상 시작 지연 재기: 화면 오른쪽 위 게임 시계로 '영상 0초가 실제로 언제였나' 를 맞춘다.

왜 필요한가:
- 녹화기는 FFmpeg 를 켠 순간을 영상 0초(video_start_t_ms)로 적는다.
- 그런데 FFmpeg 가 실제로 첫 화면을 잡기까지 0.4~7.4초 늦었다 (2026-12-23 실측 4개 세션,
  로딩 화면처럼 PC 가 바쁠수록 늦음). 이 지연만큼 이벤트 ↔ 영상이 어긋난다.

어떻게 재나 (글자를 읽지 않는다):
- 게임 시계가 X:59 → (X+1):00 으로 넘어갈 때는 분 숫자·초 두 자리가 한꺼번에 바뀐다.
  그래서 시계 영역 변화량이 평소(초 한 자리만 바뀜)보다 훨씬 크다.
- Live Client 게임 시각으로 "분이 바뀌는 순간" 을 예측하고, 그 앞 20초~뒤 3초를 훑어
  변화가 가장 큰 프레임을 찾는다. 예측과 실제의 차이가 지연이다.
- 닉네임 등 다른 글자는 보지 않는다. 시계 영역만 잘라 차이만 계산한다.

시계 위치 (1920×1080 기준, 화면 높이에 비례):
- live: 직접 플레이 화면, 오른쪽 위.
- replay: 리플레이 화면, 위쪽 가운데 점수판 아래 (2026-12-24 실제 리플레이에서 1초마다 바뀌는
  칸을 자동으로 찾고 시계 부분만 잘라 확인). 두 위치를 영상 한 번 읽을 때 같이 보고,
  잰 값이 서로 맞는 개수가 많은 쪽을 쓴다.

제한:
- HUD 크기·화면 비율이 다르면 못 찾을 수 있고, 그때는 None 을 돌려준다 (지연 0 으로 둔 채 경고).
- 프레임 간격(30fps 면 33ms)보다 정밀하지 않다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import cv2
import numpy as np

from chronos.recording.timeline import SessionTimeline

MINUTE_MS = 60_000
SEARCH_BEFORE_MS = 20_000  # 지연이 이보다 크면 못 찾는다
SEARCH_AFTER_MS = 3_000
MIN_SECOND_TICKS = 8  # 훑은 구간에서 초가 바뀐 횟수 (시계를 제대로 보고 있는지)
MINUTE_RATIO = 1.6  # 분 바뀜 변화량 / 보통 초 바뀜 변화량 최소값
AGREE_MS = 150.0  # 여러 번 잰 값이 이 안에서 맞아야 믿는다
TICK_ERR_MS = (
    90.0  # 초 바뀜들이 잰 지연과 맞는지 (중앙값 오차). 틀린 값은 다수결로도 걸러짐
)
MAX_TRIES = 6  # 분 경계를 최대 몇 개까지 볼지


LAYOUTS = ("live", "replay")
REPLAY_DIGIT_MIN = 150  # 리플레이 시계 숫자로 볼 밝기 (회색 0~255)
# 2026-12-24: 리플레이 시계는 숫자 모양만 비교하면 분 바뀜(32.7)과 초 바뀜(35.1)이 구분되지
# 않았다. 글자가 가운데 정렬이라 위치로 자를 수도 없다(숫자 폭에 따라 좌우로 밀림)
# → 밝은 열 묶음으로 글자를 나눠 두 번째 글자(분의 일의 자리) 모양만 비교한다.
MINUTE_ZONE = "replay_minutes"  # _scan 결과에서 분 글자 변화량 키


@dataclass
class HudClockResult:
    delay_ms: float | None  # 영상 0초가 video_start_t_ms 보다 늦은 정도
    checks: list[dict] = field(default_factory=list)  # 분 경계마다 잰 결과
    note: str = ""
    layout: str | None = None  # 시계를 찾은 위치 (live / replay)


def clock_region(
    width: int, height: int, layout: str = "live"
) -> tuple[int, int, int, int]:
    """시계 숫자 영역 (x0, y0, x1, y1). 1920×1080 기준, 화면 높이에 비례."""
    s = height / 1080
    if layout == "live":  # 오른쪽 위
        return (
            width - round(75 * s),
            round(4 * s),
            width - round(12 * s),
            round(30 * s),
        )
    if layout == "replay":  # 위쪽 가운데 (실측 숫자 x 946~986, y 78~91)
        c = width // 2
        return (c - round(24 * s), round(74 * s), c + round(32 * s), round(95 * s))
    raise ValueError(f"알 수 없는 시계 위치: {layout}")


def _scan(
    cap: cv2.VideoCapture, start_ms: int, end_ms: int, layouts=LAYOUTS
) -> dict[str, list[tuple[float, float]]]:
    """[start, end] 영상 구간을 한 번 읽어 위치별 (프레임 시각 ms, 시계 영역 변화량) 목록."""
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0, start_ms))
    out: dict[str, list[tuple[float, float]]] = {k: [] for k in layouts}
    prev: dict[str, np.ndarray] = {}
    glyphs: list[tuple[float, np.ndarray]] = []  # (시각, 분 글자) — 리플레이 위치만
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        t = float(cap.get(cv2.CAP_PROP_POS_MSEC))  # 방금 읽은 프레임의 실제 시각
        if t > end_ms:
            break
        for k in layouts:
            x0, y0, x1, y1 = clock_region(frame.shape[1], frame.shape[0], k)
            crop = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
            if k == "replay":
                # 리플레이 시계 뒤로 게임 화면이 비쳐 움직인다 → 밝은 숫자 픽셀만 비교
                # (실측: 회색 그대로면 1분에 120~157번 '바뀜', 숫자만 보면 60번)
                crop = (crop > REPLAY_DIGIT_MIN).astype(np.uint8) * 255
            crop = crop.astype(np.float32)
            if k in prev and t >= start_ms:
                out[k].append((t, float(np.abs(crop - prev[k]).mean())))
            if k == "replay" and t >= start_ms:
                g = _minute_glyph(crop)
                if g is not None:
                    glyphs.append((t, g))
            prev[k] = crop
    if "replay" in layouts:
        out[MINUTE_ZONE] = _stable_glyph_changes(glyphs)
    return out


GLYPH_STABLE_MS = 1500  # 분 글자가 바뀐 앞뒤로 이만큼 같은 모양이어야 진짜 바뀜
GLYPH_SAME = 8.0  # 이 변화량 이하면 같은 글자


def _stable_glyph_changes(
    glyphs: list[tuple[float, np.ndarray]],
) -> list[tuple[float, float]]:
    """분 글자가 바뀌고 앞뒤로 GLYPH_STABLE_MS 동안 유지된 곳만 (시각, 변화량)."""
    out = []
    for i in range(1, len(glyphs)):
        t, g = glyphs[i]
        d = _glyph_diff(glyphs[i - 1][1], g)
        if d <= GLYPH_SAME:
            continue
        before = [h for tt, h in glyphs[:i] if t - tt <= GLYPH_STABLE_MS]
        after = [h for tt, h in glyphs[i:] if tt - t <= GLYPH_STABLE_MS]
        span_ok = (
            glyphs[0][0] <= t - GLYPH_STABLE_MS and glyphs[-1][0] >= t + GLYPH_STABLE_MS
        )
        if (
            span_ok
            and all(_glyph_diff(h, glyphs[i - 1][1]) <= GLYPH_SAME for h in before)
            and all(_glyph_diff(h, g) <= GLYPH_SAME for h in after)
        ):
            out.append((t, d))
    return out


def _minute_glyph(binary: np.ndarray) -> np.ndarray | None:
    """'MM:SS' 이진 이미지에서 두 번째 글자(분의 일의 자리). 글자 수가 안 맞으면 None."""
    on = binary.max(axis=0) > 0
    runs, start = [], None
    for x, v in enumerate([*on, False]):
        if v and start is None:
            start = x
        elif not v and start is not None:
            runs.append((start, x))
            start = None
    if len(runs) != 5:  # 0 · 6 · 콜론 · 0 · 0 (배경이 섞이면 버림)
        return None
    a, b = runs[1]
    return binary[:, a:b]


def _glyph_diff(g1: np.ndarray | None, g2: np.ndarray | None) -> float:
    if g1 is None or g2 is None:
        return 0.0
    w = max(g1.shape[1], g2.shape[1])
    pad = [np.pad(g, ((0, 0), (0, w - g.shape[1]))) for g in (g1, g2)]
    return float(np.abs(pad[0] - pad[1]).mean())


SNAP_MS = 400  # 분 글자 변화 → 바로 앞 초 바뀜까지 허용 거리


def _minute_from_zone(
    zone: list[tuple[float, float]], ticks: list[float] | None = None
) -> float | None:
    """분 숫자 글자가 뚜렷하게 한 번 바뀐 프레임 시각. 없거나 애매하면 None.

    ticks(초가 바뀐 프레임 시각)가 있으면 변화를 바로 앞 초 바뀜 시각에 맞추고, 초 바뀜과
    겹치지 않는 변화(배경 잡음)는 버린다. 글자를 못 읽은 프레임이 끼면 변화가 늦게 잡히기 때문
    (2026-12-24 실측: 시계는 119.1초에 바뀌었는데 글자 변화는 119.4초에 잡힘).
    """
    cand = []
    for t, d in zone:
        if d <= GLYPH_SAME:
            continue
        if ticks is not None:
            before = [k for k in ticks if 0 <= t - k <= SNAP_MS]
            if not before:
                continue
            t = max(before)
        cand.append((d, t))
    cand.sort(reverse=True)
    if not cand:
        return None
    if len(cand) > 1 and cand[1][0] * 2 > cand[0][0]:
        return None  # 비슷한 변화가 두 번 이상 → 어느 쪽인지 모름
    return cand[0][1]


def _minute_change(
    diffs: list[tuple[float, float]],
) -> tuple[float | None, list[float], str]:
    """변화량 목록 → (분이 바뀐 프레임 시각, 초가 바뀐 프레임 시각들, 이유)."""
    if not diffs:
        return None, [], "프레임 없음"
    vals = np.array([d for _, d in diffs])
    thr = max(3.0, 4.0 * float(np.median(vals)))
    ticks = [(t, d) for t, d in diffs if d > thr]
    if len(ticks) < MIN_SECOND_TICKS:
        return None, [], f"초 바뀜 {len(ticks)}번뿐 (시계 영역을 못 찾음)"
    best_t, best_d = max(ticks, key=lambda x: x[1])
    others = [d for t, d in ticks if t != best_t]
    if best_d < MINUTE_RATIO * median(others):
        return None, [], "분 바뀜이 보통 초 바뀜과 구분되지 않음"
    return best_t, [t for t, _ in ticks], "ok"


def _minute_change_ticks(
    diffs: list[tuple[float, float]],
) -> tuple[None, list[float], str]:
    """초가 바뀐 프레임 시각들만 (분 바뀜은 고르지 않음)."""
    if not diffs:
        return None, [], "프레임 없음"
    vals = np.array([d for _, d in diffs])
    thr = max(3.0, 4.0 * float(np.median(vals)))
    ticks = [t for t, d in diffs if d > thr]
    if len(ticks) < MIN_SECOND_TICKS:
        return None, [], f"초 바뀜 {len(ticks)}번뿐"
    return None, ticks, "ok"


def _tick_error_ms(
    ticks: list[float], timeline: SessionTimeline, delay: float
) -> float | None:
    """지연이 맞다면 초가 바뀐 프레임마다 게임 시각이 정확히 X.000초여야 한다. 그 오차 중앙값."""
    errs = []
    for t in ticks:
        g = timeline.game_ms(t)
        if g is not None:
            e = (g + delay) % 1000
            errs.append(min(e, 1000 - e))
    return float(median(errs)) if errs else None


def _agreeing(found: list[float]) -> list[float]:
    """서로 AGREE_MS 안에 드는 값이 가장 많은 묶음."""
    best: list[float] = []
    for a in found:
        group = [b for b in found if abs(b - a) <= AGREE_MS]
        if len(group) > len(best):
            best = group
    return best


def measure_video_delay(
    video_path: Path, timeline: SessionTimeline, *, boundaries: int = 2
) -> HudClockResult:
    """timeline 은 지연 0 으로 만든 것. 게임 중간쯤의 분 경계 몇 개로 잰다."""
    seg = timeline.main_segment
    if seg is None:
        return HudClockResult(None, note="게임 시각 기준점 없음")
    first = seg.game_start_ms // MINUTE_MS + 1
    last = seg.game_end_ms // MINUTE_MS
    if last < first:
        return HudClockResult(None, note="게임이 1분보다 짧음")
    # 가운데부터 고른다 (시작 직후·끝 직전은 화면이 바뀌는 일이 많음)
    mids = sorted(range(first, last + 1), key=lambda k: abs(k - (first + last) / 2))
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return HudClockResult(None, note="영상을 열 수 없음")
    checks: list[dict] = []

    def found_in(layout: str) -> list[float]:
        return [
            c["delay_ms"]
            for c in checks
            if c["layout"] == layout and c["delay_ms"] is not None
        ]

    try:
        tries = 0
        for k in mids:
            done = any(len(_agreeing(found_in(lay))) >= boundaries for lay in LAYOUTS)
            if done or tries >= MAX_TRIES:
                break
            g = k * MINUTE_MS
            v_pred = timeline.video_ms(g)
            if v_pred is None:
                continue
            tries += 1
            scans = _scan(cap, v_pred - SEARCH_BEFORE_MS, v_pred + SEARCH_AFTER_MS)
            zone = scans.pop(MINUTE_ZONE, [])
            for lay, diffs in scans.items():
                t, ticks, why = _minute_change(diffs)
                if lay == "replay" and ticks == [] and zone:
                    # 초 바뀜은 보이는데 분 바뀜을 크기로 못 가른 경우 → 분 숫자 영역으로
                    _, ticks2, _ = _minute_change_ticks(diffs)
                    tz = _minute_from_zone(zone, ticks2)
                    if tz is not None and ticks2:
                        t, ticks, why = tz, ticks2, "ok (분 숫자 영역)"
                delay = None
                g_pred = None if t is None else timeline.game_ms(t)
                if g_pred is not None:
                    delay = float(g - g_pred)
                    err = _tick_error_ms(ticks, timeline, delay)
                    if err is None or err > TICK_ERR_MS:
                        why = f"초 바뀜과 안 맞음 (오차 {err}ms, 다른 화면 변화로 봄)"
                        delay = None
                checks.append(
                    {"game_minute": k, "layout": lay, "delay_ms": delay, "why": why}
                )
    finally:
        cap.release()
    # 잰 값이 서로 맞는 개수가 가장 많은 위치를 쓴다
    layout = max(
        LAYOUTS, key=lambda lay: (len(_agreeing(found_in(lay))), len(found_in(lay)))
    )
    found = found_in(layout)
    if not found:
        return HudClockResult(None, checks, "분 경계를 하나도 못 찾음")
    group = _agreeing(found)
    if len(found) > 1 and len(group) < 2:
        return HudClockResult(None, checks, "잰 값끼리 맞지 않음", layout)
    note = "ok" if len(group) >= 2 else "분 경계 1개로만 잼"
    return HudClockResult(round(median(group), 1), checks, note, layout)
