"""체력바 탐지 테스트. 실제 게임 그림 없이 직접 그린 체력바로만 확인한다."""

import cv2
import numpy as np
import pytest

from chronos.vision.health_bars import (
    HealthBarParams,
    detect_health_bars,
)

W, H = 1914, 1070
BLUE = (230, 170, 60)  # HSV 색상 약 100
RED = (40, 30, 190)


def _frame():
    # 회색빛 땅 배경 (팀 색이 아닌 색)
    return np.full((H, W, 3), (95, 100, 105), np.uint8)


def _bar(img, x, y, color, hp=1.0, *, level_box=True):
    """[레벨 상자] + [채움 + 어두운 빈칸] 모양 체력바. x, y = 채움 시작점."""
    cv2.rectangle(img, (x - 30, y - 6), (x + 108, y + 16), (12, 12, 12), -1)  # 틀
    if level_box:
        cv2.putText(
            img,
            "11",
            (x - 28, y + 9),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (235, 235, 235),
            1,
        )
    cv2.rectangle(img, (x, y), (x + max(1, int(104 * hp)) - 1, y + 10), color, -1)


def test_detects_bars_with_team_and_hp_ratio():
    img = _frame()
    _bar(img, 800, 400, BLUE, hp=1.0)
    _bar(img, 1100, 300, RED, hp=0.5)
    bars = sorted(detect_health_bars(img), key=lambda b: b.x)
    assert [(b.team, b.x, b.y) for b in bars] == [
        ("blue", 800, 400),
        ("red", 1100, 300),
    ]
    assert bars[0].hp_ratio == pytest.approx(1.0, abs=0.05)
    assert bars[1].hp_ratio == pytest.approx(0.5, abs=0.05)


def test_bar_without_level_box_is_rejected():
    # 미니언 체력바처럼 레벨 상자가 없으면 챔피언으로 보지 않는다
    img = _frame()
    _bar(img, 800, 400, BLUE, level_box=False)
    assert detect_health_bars(img) == []


def test_colored_strip_without_dark_frame_is_rejected():
    # 오른쪽에 어두운 틀이 없는 색 띠(글자·장식)는 버린다
    img = _frame()
    cv2.rectangle(img, (770, 394), (797, 416), (12, 12, 12), -1)  # 레벨 상자는 있음
    cv2.putText(
        img, "11", (772, 409), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1
    )
    cv2.rectangle(img, (800, 400), (830, 410), BLUE, -1)  # 뒤는 밝은 배경
    assert detect_health_bars(img) == []


def test_ui_zones_are_ignored():
    img = _frame()
    _bar(img, 1700, 900, RED)  # 미니맵 자리
    _bar(img, 300, 600, RED)  # 채팅창 자리
    assert detect_health_bars(img) == []


def test_params_scale_with_screen_width():
    p = HealthBarParams().scale_for_screen_width(W // 2)
    assert p.bar_length_px == 52
    assert HealthBarParams().scale_for_screen_width(W) == HealthBarParams()


def test_rejects_non_color_image():
    with pytest.raises(ValueError):
        detect_health_bars(np.zeros((10, 10), np.uint8))
