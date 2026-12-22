"""메인 화면 챔피언 체력바 탐지 (규칙 기반 시제품, Role A).

쉽게 말하면:
  챔피언 머리 위 체력바는 [레벨 상자(어두운 사각형 + 흰 숫자)] + [팀 색 체력 채움 + 어두운 빈칸] 모양이다.
  1) 팀 색(파랑/빨강)으로 칠해진 가로로 얇은 막대를 찾고
  2) 그 오른쪽 약 104px 가 '팀 색 또는 어두운 빈칸' 인지 (체력바 틀) 확인하고
  3) 왼쪽에 레벨 상자(어둡고 흰 숫자가 있음)가 붙어 있는지 확인한다.
  미니언 체력바는 레벨 상자가 없어서, 채팅 글자는 오른쪽 틀이 없어서 대부분 걸러진다.

출력 좌표는 화면 픽셀(screen_px)이다. 월드 좌표가 아니다.
hp_ratio 는 채움 길이 / 체력바 전체 길이로, 화면에서 잰 추정값이다 (실제 체력 수치 아님).

측정 조건: 리플레이를 팀 시야로 녹화한 1914x1070 영상 (체력바 색 = 팀 색).
  게임 중 본인 시점 녹화는 체력바 색 규칙이 다를 수 있다 (내 챔피언 초록 등) → 미검증.
실험 기록: docs/vision/experiments/2026-12-22_health_bar_rule_v0.md
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

# 설정값을 잰 화면 너비(px). 다른 해상도는 길이 값을 이 비율로 바꾼다.
REFERENCE_SCREEN_WIDTH_PX = 1914


@dataclass(frozen=True)
class HealthBarParams:
    bar_length_px: int = 104  # 체력 채움 칸 전체 길이
    bar_min_h_px: int = 6
    bar_max_h_px: int = 15
    level_box_w_px: int = 29  # 레벨 상자 확인 영역 너비 (채움 시작점 왼쪽)
    level_box_half_h_px: int = 13
    frame_fill_min: float = 0.85  # 틀 영역 중 '팀 색 또는 어두움' 비율
    box_dark_min: float = 0.5  # 레벨 상자 영역 중 어두운 비율
    box_digit_min_px: int = 8  # 레벨 숫자(밝은 무채색) 픽셀 수 범위
    box_digit_max_px: int = 150
    dark_v_max: int = 70
    frame_dark_v_max: int = 90
    # 화면 UI 제외 영역 (화면 비율). 점수판·양옆 초상화·아래 HUD·미니맵·채팅창
    ui_top_px: int = 70
    ui_bottom_px: int = 120
    ui_side_px: int = 90

    def scale_for_screen_width(self, width_px: int) -> HealthBarParams:
        k = width_px / REFERENCE_SCREEN_WIDTH_PX
        if abs(k - 1) < 1e-3:
            return self
        r = lambda v: max(1, round(v * k))
        return replace(
            self,
            bar_length_px=r(self.bar_length_px),
            bar_min_h_px=r(self.bar_min_h_px),
            bar_max_h_px=r(self.bar_max_h_px),
            level_box_w_px=r(self.level_box_w_px),
            level_box_half_h_px=r(self.level_box_half_h_px),
            box_digit_min_px=max(1, round(self.box_digit_min_px * k * k)),
            box_digit_max_px=max(1, round(self.box_digit_max_px * k * k)),
            ui_top_px=r(self.ui_top_px),
            ui_bottom_px=r(self.ui_bottom_px),
            ui_side_px=r(self.ui_side_px),
        )


@dataclass(frozen=True)
class HealthBar:
    x: int  # 체력 채움 시작점 (화면 px)
    y: int  # 체력 채움 위쪽
    w: int  # 채움 길이
    h: int
    team: str  # "blue" / "red" (팀 색. 아군/적 변환은 녹화자 팀으로)
    hp_ratio: float  # 채움 길이 / 전체 길이 (0~1, 추정)


def _team_masks(hsv: np.ndarray) -> dict[str, np.ndarray]:
    h, s, v = cv2.split(hsv)
    return {
        "blue": (h >= 92) & (h <= 110) & (s >= 100) & (v >= 160),
        "red": ((h >= 165) | (h <= 8)) & (s >= 140) & (v >= 100),
    }


def _in_ui_zone(x: int, yc: int, w_img: int, h_img: int, p: HealthBarParams) -> bool:
    if yc < p.ui_top_px or yc > h_img - p.ui_bottom_px:
        return True
    if x < p.ui_side_px or x > w_img - p.ui_side_px:
        return True
    if x > 0.85 * w_img and yc > 0.72 * h_img:  # 미니맵 (오른쪽 아래)
        return True
    return x < 0.33 * w_img and 0.45 * h_img < yc < 0.68 * h_img  # 채팅창


def detect_health_bars(
    frame_bgr: np.ndarray, params: HealthBarParams | None = None
) -> list[HealthBar]:
    """화면 프레임 → 챔피언 체력바 목록 (채움이 긴 순)."""
    if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3:
        raise ValueError(f"expected BGR image, got shape {frame_bgr.shape}")
    h_img, w_img = frame_bgr.shape[:2]
    p = (params or HealthBarParams()).scale_for_screen_width(w_img)
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    s, v = hsv[..., 1], hsv[..., 2]
    dark = v < p.dark_v_max
    digit = (v > 170) & (s < 80)
    L = p.bar_length_px
    found: list[HealthBar] = []
    for team, mask in _team_masks(hsv).items():
        m = cv2.morphologyEx(
            mask.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8)
        )
        n, _, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        for i in range(1, n):
            x, y, w, hh, area = (int(t) for t in stats[i])
            if not (p.bar_min_h_px <= hh <= p.bar_max_h_px and 3 <= w <= L + 26):
                continue
            if area < 0.5 * w * hh:
                continue
            yc = y + hh // 2
            if _in_ui_zone(x, yc, w_img, h_img, p) or x + L >= w_img:
                continue
            # 체력바 틀: 채움 시작점부터 오른쪽 L px 는 팀 색 또는 어두운 빈칸
            rows = slice(y + 2, y + hh - 2) if hh > 5 else slice(y, y + hh)
            band = m[rows, x : x + L].astype(bool) | (
                v[rows, x : x + L] < p.frame_dark_v_max
            )
            if band.mean() < p.frame_fill_min:
                continue
            # 왼쪽 레벨 상자: 어둡고, 흰 숫자가 조금 있음
            x0, x1 = x - p.level_box_w_px - 3, x - 3
            y0, y1 = yc - p.level_box_half_h_px, yc + p.level_box_half_h_px
            if x0 < 0 or y0 < 0 or y1 >= h_img:
                continue
            n_digit = int(digit[y0:y1, x0:x1].sum())
            if dark[y0:y1, x0:x1].mean() <= p.box_dark_min:
                continue
            if not (p.box_digit_min_px <= n_digit <= p.box_digit_max_px):
                continue
            found.append(HealthBar(x, y, w, hh, team, min(1.0, w / L)))
    # 같은 바가 두 번 잡히면 하나만
    found.sort(key=lambda b: -b.w)
    kept: list[HealthBar] = []
    for b in found:
        if all(abs(b.x - k.x) > 10 or abs(b.y - k.y) > 8 for k in kept):
            kept.append(b)
    return kept
