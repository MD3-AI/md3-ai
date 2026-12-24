"""체력바 점 ↔ 박스 변환 시험."""

import pytest

from chronos.vision.hp_bar_shapes import (
    box_from_fill,
    box_from_point,
    point_from_box,
    point_from_fill,
)

W, H = 1914, 1076


def test_point_and_fill_give_same_box():
    # 채움 시작 (500, 300), 높이 10 → 박스와 클릭 경로가 같은 박스를 만든다
    b1 = box_from_fill(500, 300, 10, W, H)
    cx, cy = point_from_fill(500, 300, 10, W)
    assert (cx, cy) == (552, 305)
    assert box_from_point(cx, cy, W, H) == pytest.approx(b1)
    assert b1 == (466, 295, 610, 317)


def test_point_box_round_trip():
    box = box_from_point(800, 400, W, H)
    assert point_from_box(box, W, H) == pytest.approx((800, 400))


def test_scales_with_width():
    # 2배 해상도면 박스도 2배
    x0, y0, x1, y1 = box_from_point(1600, 800, 2 * W, 2 * H)
    assert (x1 - x0, y1 - y0) == pytest.approx((288, 44))


def test_clipped_at_edges():
    box = box_from_point(20, 5, W, H)
    assert box[0] == 0 and box[1] == 0
    # 잘린 박스에서도 원래 클릭 위치를 되찾는다
    assert point_from_box(box, W, H) == pytest.approx((20, 5))
    box = box_from_point(W - 10, H - 3, W, H)
    assert box[2] == W and box[3] == H
