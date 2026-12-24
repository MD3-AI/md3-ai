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
    _bar(img, 1700, 725, BLUE)  # 미니맵 위 초상화 줄
    _bar(img, 200, 150, BLUE)  # 왼쪽 위 UI 아이콘 자리
    assert detect_health_bars(img) == []
    _bar(img, 1500, 725, BLUE)  # 같은 높이라도 초상화 줄 왼쪽은 검출
    assert [b.x for b in detect_health_bars(img)] == [1500]


def test_params_scale_with_screen_width():
    p = HealthBarParams().scale_for_screen_width(W // 2)
    assert p.bar_length_px == 52
    assert HealthBarParams().scale_for_screen_width(W) == HealthBarParams()


def test_rejects_non_color_image():
    with pytest.raises(ValueError):
        detect_health_bars(np.zeros((10, 10), np.uint8))


# ---- 본인 시점(pov) 색 규칙: 나 초록, 아군 파랑, 적 빨강 (팀과 상관없음)
GREEN = (60, 150, 90)  # BGR, HSV 약 (55, 153, 150) = 실측한 내 체력바 색


def test_pov_scheme_finds_self_ally_enemy():
    img = _frame()
    _bar(img, 600, 400, GREEN, hp=0.7)
    _bar(img, 900, 400, BLUE)
    _bar(img, 1200, 300, RED, hp=0.3)
    bars = sorted(detect_health_bars(img, scheme="pov"), key=lambda b: b.x)
    assert [(b.team, b.side) for b in bars] == [
        ("green", "self"),
        ("blue", "ally"),
        ("red", "enemy"),
    ]
    assert bars[0].hp_ratio == pytest.approx(0.7, abs=0.05)


def test_team_scheme_ignores_green_and_leaves_side_empty():
    img = _frame()
    _bar(img, 600, 400, GREEN)
    _bar(img, 900, 400, BLUE)
    bars = detect_health_bars(img)
    assert [(b.team, b.side) for b in bars] == [("blue", None)]


def test_pov_keeps_only_one_self_bar():
    img = _frame()
    _bar(img, 600, 400, GREEN, hp=1.0)
    _bar(img, 1000, 250, GREEN, hp=0.4)  # 두 번째 초록은 이펙트 등으로 본다
    selfs = [b for b in detect_health_bars(img, scheme="pov") if b.side == "self"]
    assert [(b.x, b.y) for b in selfs] == [(600, 400)]


def test_side_for_maps_colors():
    from chronos.vision.health_bars import side_for

    assert side_for("green", "pov") == "self"
    assert side_for("red", "pov") == "enemy"
    assert side_for("red", "team", "red") == "ally"
    assert side_for("blue", "team", "red") == "enemy"
    assert side_for("blue", "team") == "unknown"
    with pytest.raises(ValueError):
        detect_health_bars(_frame(), scheme="spectator")
