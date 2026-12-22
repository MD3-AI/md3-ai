"""고리 점수 탐지기와 점 평가 테스트.

실제 게임 그림은 쓰지 않는다. 직접 그린 색 고리(테두리)로만 확인한다.
"""

import cv2
import numpy as np
import pytest

from chronos.vision.labels import BLUE_CHAMPION, RED_CHAMPION
from chronos.vision.minimap_ring import RingDetectorParams, detect_champion_icons
from chronos.vision.point_eval import (
    LabeledPoint,
    count_comparison,
    evaluate_points,
    match_points,
)

RED_BGR = (40, 40, 230)
BLUE_BGR = (230, 140, 40)  # HSV 색상 약 105


def _canvas(size=200):
    # 어두운 회녹색 배경 (미니맵 땅 색과 비슷한, 빨강·파랑이 아닌 색)
    return np.full((size, size, 3), (40, 60, 50), np.uint8)


def _icon(img, cx, cy, color, *, fill=(90, 90, 90)):
    """초상화(회색 원) + 팀 색 테두리 고리 (반지름 약 11px)."""
    cv2.circle(img, (cx, cy), 10, fill, -1)
    cv2.circle(img, (cx, cy), 11, color, 2)


def _found(cands, x, y, label, tol=3):
    return any(
        c.label == label and abs(c.cx - x) <= tol and abs(c.cy - y) <= tol
        for c in cands
    )


def test_single_icons_found_with_team_color():
    img = _canvas()
    _icon(img, 50, 50, RED_BGR)
    _icon(img, 140, 120, BLUE_BGR)
    cands = detect_champion_icons(img)
    assert _found(cands, 50, 50, RED_CHAMPION)
    assert _found(cands, 140, 120, BLUE_CHAMPION)
    assert len(cands) == 2


def test_overlapping_icons_are_separated():
    # 한타처럼 두 아이콘 중심이 12px 떨어져 겹침: 뒤 아이콘은 고리 일부만 보임
    img = _canvas()
    _icon(img, 100, 100, BLUE_BGR)
    _icon(img, 112, 100, RED_BGR)  # 나중에 그린 빨강이 파랑 위를 덮음
    cands = detect_champion_icons(img)
    assert _found(cands, 112, 100, RED_CHAMPION)
    assert _found(cands, 100, 100, BLUE_CHAMPION)


def test_small_solid_red_marker_is_not_an_icon():
    # 포탑·핑처럼 작은 꽉 찬 빨강 표시(약 15px)는 '고리' 모양이 아니라서 잡히면 안 된다
    img = _canvas()
    cv2.rectangle(img, (93, 93), (107, 107), RED_BGR, -1)
    cv2.circle(img, (150, 50), 6, RED_BGR, -1)
    assert detect_champion_icons(img) == []


def test_center_of_large_solid_blob_is_rejected():
    # 아이콘보다 큰 꽉 찬 덩어리: 한가운데는 '안쪽이 꽉 참' 규칙으로 걸러진다.
    # 덩어리 가장자리는 고리처럼 보여 잡힐 수 있다 (알려진 한계, 실제 미니맵에는 이런 크기의 빨강 덩어리가 드묾).
    img = _canvas()
    cv2.rectangle(img, (80, 80), (110, 110), RED_BGR, -1)
    assert not _found(detect_champion_icons(img), 95, 95, RED_CHAMPION, tol=4)


def test_empty_map_has_no_icons():
    assert detect_champion_icons(_canvas()) == []


def test_params_scale_with_minimap_size():
    p = RingDetectorParams().scale_for_minimap_width(514)  # 두 배 크기 미니맵
    assert p.ring_r0 == pytest.approx(20.0)
    assert p.peak_window_px % 2 == 1  # 창 크기는 홀수
    img = cv2.resize(_canvas(), None, fx=2, fy=2)
    cv2.circle(img, (100, 100), 20, (90, 90, 90), -1)
    cv2.circle(img, (100, 100), 22, RED_BGR, 4)
    assert _found(detect_champion_icons(img, p), 100, 100, RED_CHAMPION, tol=5)


def test_rejects_non_color_image():
    with pytest.raises(ValueError):
        detect_champion_icons(np.zeros((50, 50), np.uint8))


# ── 점 평가 ──


def test_match_points_is_one_to_one_nearest_first():
    gt = [LabeledPoint(0, 0, "a"), LabeledPoint(10, 0, "a")]
    pred = [LabeledPoint(1, 0, "a")]
    assert match_points(gt, pred, max_dist_px=5) == [(0, 0)]


def test_evaluate_points_counts_and_groups():
    gt = {
        "img": [
            LabeledPoint(0, 0, RED_CHAMPION),
            LabeledPoint(5, 0, BLUE_CHAMPION),  # 위 점과 붙어 있음 → overlap
            LabeledPoint(100, 100, RED_CHAMPION),  # 혼자
        ]
    }
    pred = {
        "img": [
            LabeledPoint(0, 1, RED_CHAMPION),
            LabeledPoint(101, 100, BLUE_CHAMPION),
            LabeledPoint(50, 50, RED_CHAMPION),
        ]
    }
    r = evaluate_points(gt, pred, max_dist_px=3, overlap_dist_px=27)
    assert (r.tp, r.fp, r.fn) == (2, 1, 1)
    assert r.precision == pytest.approx(2 / 3)
    assert r.recall == pytest.approx(2 / 3)
    assert r.label_accuracy == pytest.approx(0.5)  # 혼자 있는 빨강을 파랑으로 잘못 봄
    assert r.group_recall("single") == 1.0
    assert r.group_recall("overlap") == pytest.approx(0.5)


def test_count_comparison_separates_under_and_over_counts():
    # 위치는 보지 않고 라벨 개수만 비교: 적게 센 것(놓침)과 많이 센 것(오탐)을 나눈다
    b, r = BLUE_CHAMPION, RED_CHAMPION
    gt = {
        "a": [LabeledPoint(0, 0, b), LabeledPoint(5, 5, b)],
        "b": [LabeledPoint(0, 0, b)],
        "c": [LabeledPoint(0, 0, r)],
    }
    pred = {
        "a": [LabeledPoint(99, 99, b), LabeledPoint(1, 1, b)],  # 위치 달라도 수는 같음
        "b": [],
        "c": [LabeledPoint(0, 0, b)],  # 파랑 0개인데 1개로 셈
    }
    out = count_comparison(gt, pred, label=b)
    assert out == {"same": ["a"], "under": ["b"], "over": ["c"]}
    assert count_comparison(gt, pred, label=b, images=["b"]) == {
        "same": [],
        "under": ["b"],
        "over": [],
    }
