"""리플레이 녹화가 실제로 어느 팀 시야였는지 미니맵으로 확인 (Role A).

방법 (2026-12-24 실측, 1080p · 소환사의 협곡):
- 미니맵 두 본진 구석의 밝기(HSV 의 V, 중앙값)를 본다. 자기 본진은 항상 시야가 있어 밝다.
- '둘 다' 화면: 블루 ≈140 · 레드 ≈140. 레드 팀 시야: 블루 ≈51(안개) · 레드 ≈138.
  두 영상 17장씩 모두 같은 결과였다.
- 상대가 본진에 들어와 시야를 밝히는 순간도 있으므로 여러 장을 보고 다수결로 정한다.
- 미니맵 위치·크기 설정을 바꿨거나 다른 맵이면 구석이 밝지 않아 `unknown` 이 된다.

녹화된 영상의 미니맵만 잘라 본다 (사용자 화면을 따로 찍지 않는다).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from statistics import median

import numpy as np

SUMMONERS_RIFT = 11  # 이 맵에서만 실측 (칼바람 12 는 구석 모양이 달라 안 씀)
MINIMAP_PX = 280  # 1080p 기준 오른쪽 아래 미니맵 한 변
# 미니맵 안 구석 영역 (x0, y0, x1, y1), 1080p 기준
BLUE_CORNER = (15, 205, 75, 265)  # 왼쪽 아래 = 블루 본진
RED_CORNER = (205, 15, 265, 75)  # 오른쪽 위 = 레드 본진
LIT_MIN = 100  # 이보다 밝으면 시야가 있는 땅
FOG_RATIO = 0.6  # 한쪽이 다른 쪽의 이 비율 이하면 안개
BOTH_RATIO = 0.8  # 두 쪽이 이 비율 이상 비슷하면 '둘 다'
AGREE_MIN = 0.8  # 다수결 결과가 이 비율 이상이어야 확정


@dataclass(frozen=True)
class FogCheck:
    result: str  # blue / red / both / unknown
    frames: int  # 본 장 수
    agree: float  # 결과와 같은 판정 비율
    blue_level: float | None  # 블루 본진 구석 밝기 중앙값
    red_level: float | None

    def to_dict(self) -> dict:
        return {
            "result": self.result,
            "frames": self.frames,
            "agree": round(self.agree, 3),
            "blue_level": self.blue_level,
            "red_level": self.red_level,
            "method": "minimap_base_corners",
        }


def corner_levels(frame: np.ndarray) -> tuple[float, float]:
    """한 화면(BGR)에서 (블루 본진 구석, 레드 본진 구석) 밝기."""
    import cv2

    h, w = frame.shape[:2]
    s = h / 1080
    m = round(MINIMAP_PX * s)
    mm = frame[h - m : h, w - m : w]
    v = cv2.cvtColor(mm, cv2.COLOR_BGR2HSV)[..., 2]

    def level(box: tuple[int, int, int, int]) -> float:
        x0, y0, x1, y1 = (round(c * s) for c in box)
        return float(np.median(v[y0:y1, x0:x1]))

    return level(BLUE_CORNER), level(RED_CORNER)


def classify(blue: float, red: float) -> str:
    """한 장의 판정: 어느 팀 시야인지."""
    hi, lo = max(blue, red), min(blue, red)
    if hi < LIT_MIN:
        return "unknown"  # 미니맵을 못 찾음 (위치·크기 설정, 다른 맵, 로딩 화면)
    if lo >= LIT_MIN and lo >= BOTH_RATIO * hi:
        return "both"
    if lo <= FOG_RATIO * hi:
        return "red" if red > blue else "blue"
    return "unknown"


def decide(levels: list[tuple[float, float]]) -> FogCheck:
    """여러 장의 밝기 → 다수결 판정."""
    if not levels:
        return FogCheck("unknown", 0, 0.0, None, None)
    votes = [classify(b, r) for b, r in levels]
    known = [v for v in votes if v != "unknown"]
    top = max(set(known), key=known.count) if known else "unknown"
    agree = votes.count(top) / len(votes) if known else 0.0
    result = top if agree >= AGREE_MIN else "unknown"
    return FogCheck(
        result,
        len(votes),
        agree,
        round(median(b for b, _ in levels), 1),
        round(median(r for _, r in levels), 1),
    )


def check_video(video: Path, samples: int = 15) -> FogCheck:
    """영상 처음·끝 5% 를 빼고 고르게 samples 장을 본다."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return FogCheck("unknown", 0, 0.0, None, None)
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        dur = count * 1000 / fps if fps > 0 else 0
        if dur <= 0:
            return FogCheck("unknown", 0, 0.0, None, None)
        levels = []
        for i in range(samples):
            # 정확한 시각은 필요 없다 (어느 장면이든 시야 상태는 같다)
            t = dur * (0.05 + 0.9 * i / max(1, samples - 1))
            cap.set(cv2.CAP_PROP_POS_MSEC, t)
            ok, frame = cap.read()
            if ok and frame is not None:
                levels.append(corner_levels(frame))
        return decide(levels)
    finally:
        cap.release()
