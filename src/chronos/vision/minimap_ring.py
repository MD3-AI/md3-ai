"""실제 미니맵용 규칙 기반 챔피언 아이콘 탐지: '테두리 고리 점수' (Role A).

쉽게 말하면:
  미니맵의 모든 위치에 대해 "이 점을 중심으로 반지름 10~12.5px 고리 중 몇 %가 빨강(또는 파랑)인가" 를 계산한다.
  챔피언 아이콘은 팀 색 테두리 고리를 갖고 있어서, 아이콘 중심에서 이 점수가 높게 솟는다.
  원 둘레가 '거의 다' 보여야 하는 원 찾기(Hough)와 달리, 고리 '일부' 만 보여도 점수가 올라가서
  아이콘이 겹친 한타 장면에서 더 많이 찾는다.

출력은 팀 색 라벨(blue_champion / red_champion)이다. 아군/적 변환은 vision/labels.py.
점수(score)는 고리 비율에서 바깥 띠 비율을 뺀 값으로, 확률이 아니다.

학습이 없는 규칙이라 설정값은 실제 녹화에서 측정한 값이다:
  - 고리 반지름: 정답 점 주변 반지름별 색 비율에서 10~13px 에 테두리가 몰려 있음 (1914x1070 녹화, 미니맵 약 245px)
  - 색 범위와 문턱값: 평가 40장 중 22장(tune)으로만 고르고 나머지 18장(hold)으로 따로 확인
    (나누기 규칙과 재현 명령: scripts/eval_minimap_ring.py)
  다른 해상도·UI 크기에서는 반지름을 미니맵 크기에 비례해서 바꿔야 한다 (scale_for_minimap_width).
실험 기록: docs/vision/experiments/
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import cv2
import numpy as np

from chronos.vision.labels import BLUE_CHAMPION, RED_CHAMPION

# 설정값을 측정한 미니맵 너비(px). 다른 크기의 미니맵이면 반지름을 이 비율로 바꾼다.
REFERENCE_MINIMAP_WIDTH_PX = 257


@dataclass(frozen=True)
class RingDetectorParams:
    ring_r0: float = 10.0  # 고리 안쪽 반지름 (px)
    ring_r1: float = 12.5  # 고리 바깥 반지름 (px)
    outer_band_px: float = (
        3.0  # 고리 바깥 띠 두께. 큰 빨강 덩어리(포탑 등)를 깎는 데 쓴다
    )
    outer_weight: float = 0.5  # 점수 = 고리 비율 - outer_weight * 바깥 띠 비율
    peak_window_px: int = (
        7  # 이 크기 창 안에서 가장 높은 점만 후보로 (같은 색 아이콘 중복 방지)
    )
    threshold_red: float = 0.30
    threshold_blue: float = 0.30
    cross_color_sep_px: float = 4.0  # 빨강·파랑 후보가 이보다 가까우면 점수 높은 쪽만
    # 고리 안쪽(초상화 자리)이 이 비율보다 더 팀 색이면 아이콘이 아니라 꽉 찬 색 영역으로 본다.
    # 정답 점 기준 실제 아이콘 안쪽의 팀 색 비율: 빨강 평균 약 0.18, 파랑 약 0.03 (초상화 그림이라 색이 섞임).
    # 파랑은 강(파란 물길) 가장자리가 고리처럼 보이는 오탐이 많아 더 엄격하게 둔다.
    inner_max_red: float = 0.6
    inner_max_blue: float = 0.2
    # 미니맵 그림 테두리에서 이만큼 안쪽만 후보로 본다 (바깥 배경·잘린 테두리 오탐 방지)
    edge_margin_px: int = 4
    # 색 판정 (OpenCV HSV: 색상 0~179)
    red_hue_low_max: int = 10  # 빨강 = 색상 < 10 또는 > 165
    red_hue_high_min: int = 165
    blue_hue_min: int = 95
    blue_hue_max: int = 125
    sat_min: int = 90
    val_min: int = 90

    def scale_for_minimap_width(self, width_px: int) -> RingDetectorParams:
        """미니맵 크기가 다르면 길이 설정을 비례해서 바꾼다 (색·문턱값은 그대로)."""
        k = width_px / REFERENCE_MINIMAP_WIDTH_PX
        return replace(
            self,
            ring_r0=self.ring_r0 * k,
            ring_r1=self.ring_r1 * k,
            outer_band_px=self.outer_band_px * k,
            peak_window_px=max(3, round(self.peak_window_px * k) | 1),
            cross_color_sep_px=self.cross_color_sep_px * k,
            edge_margin_px=round(self.edge_margin_px * k),
        )


@dataclass(frozen=True)
class IconCandidate:
    cx: float  # 미니맵 그림 안 픽셀 좌표
    cy: float
    label: str  # blue_champion / red_champion
    score: float  # 고리 점수 (확률 아님)


def _annulus_kernel(r0: float, r1: float) -> np.ndarray:
    """반지름 r0 이상 r1 미만 고리 모양 평균 필터."""
    radius = math.ceil(r1)
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    d = np.hypot(xx, yy)
    k = ((d >= r0) & (d < r1)).astype(np.float32)
    if k.sum() == 0:
        raise ValueError("empty ring kernel; check ring radii")
    return k / k.sum()


def team_color_masks(
    minimap_bgr: np.ndarray, p: RingDetectorParams
) -> dict[str, np.ndarray]:
    """팀 색 픽셀 지도 (1 = 그 색, 0 = 아님)."""
    hsv = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    vivid = (s > p.sat_min) & (v > p.val_min)
    red = ((h < p.red_hue_low_max) | (h > p.red_hue_high_min)) & vivid
    blue = (h >= p.blue_hue_min) & (h <= p.blue_hue_max) & vivid
    return {
        RED_CHAMPION: red.astype(np.float32),
        BLUE_CHAMPION: blue.astype(np.float32),
    }


def ring_score_maps(
    minimap_bgr: np.ndarray, p: RingDetectorParams
) -> dict[str, np.ndarray]:
    """색마다 위치별 고리 점수 지도. 안쪽이 꽉 찬 자리는 점수를 -1 로 지운다."""
    ring_k = _annulus_kernel(p.ring_r0, p.ring_r1)
    outer_k = _annulus_kernel(p.ring_r1 + 1.0, p.ring_r1 + 1.0 + p.outer_band_px)
    inner_k = _annulus_kernel(0.0, max(1.0, p.ring_r0 - 1.0))
    out = {}
    for label, mask in team_color_masks(minimap_bgr, p).items():
        ring = cv2.filter2D(mask, -1, ring_k, borderType=cv2.BORDER_CONSTANT)
        outer = cv2.filter2D(mask, -1, outer_k, borderType=cv2.BORDER_CONSTANT)
        inner = cv2.filter2D(mask, -1, inner_k, borderType=cv2.BORDER_CONSTANT)
        score = ring - p.outer_weight * outer
        inner_max = p.inner_max_red if label == RED_CHAMPION else p.inner_max_blue
        score[inner > inner_max] = -1.0  # 꽉 찬 색 영역 = 아이콘 아님
        m = p.edge_margin_px
        if m > 0:
            score[:m, :] = score[-m:, :] = score[:, :m] = score[:, -m:] = -1.0
        out[label] = score
    return out


def detect_champion_icons(
    minimap_bgr: np.ndarray, params: RingDetectorParams | None = None
) -> list[IconCandidate]:
    """미니맵 그림 → 챔피언 아이콘 후보 목록 (팀 색, 점수 높은 순)."""
    if minimap_bgr.ndim != 3 or minimap_bgr.shape[2] != 3:
        raise ValueError(f"expected BGR image, got shape {minimap_bgr.shape}")
    p = params or RingDetectorParams()
    thresholds = {RED_CHAMPION: p.threshold_red, BLUE_CHAMPION: p.threshold_blue}
    window = np.ones((p.peak_window_px, p.peak_window_px), np.uint8)
    cands: list[IconCandidate] = []
    for label, score in ring_score_maps(minimap_bgr, p).items():
        # 주변 창에서 가장 높은 점 + 문턱값 이상 = 아이콘 중심 후보
        peaks = (score == cv2.dilate(score, window)) & (score >= thresholds[label])
        for y, x in zip(*np.nonzero(peaks), strict=True):
            cands.append(IconCandidate(float(x), float(y), label, float(score[y, x])))
    # 같은 자리에 빨강·파랑이 둘 다 잡히면(테두리 색이 섞여 보이는 경우) 점수 높은 쪽만
    cands.sort(key=lambda c: -c.score)
    kept: list[IconCandidate] = []
    for c in cands:
        if all(
            c.label == k.label
            or math.hypot(c.cx - k.cx, c.cy - k.cy) >= p.cross_color_sep_px
            for k in kept
        ):
            kept.append(c)
    return kept
