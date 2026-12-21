"""팀 색 라벨 → 아군/적 라벨 변환 테스트."""

import pytest

from chronos.vision.labels import (
    ALLY_ICON,
    BLUE_CHAMPION,
    ENEMY_ICON,
    RED_CHAMPION,
    UNKNOWN_CHAMPION,
    UNKNOWN_ICON,
    normalize_team,
    to_relation_label,
)


def test_red_player_sees_red_as_ally():
    # 이번 녹화 경기처럼 내가 빨강 팀이면 빨강 테두리가 아군
    assert to_relation_label(RED_CHAMPION, "red") == ALLY_ICON
    assert to_relation_label(BLUE_CHAMPION, "red") == ENEMY_ICON


def test_blue_player_is_the_opposite():
    assert to_relation_label(BLUE_CHAMPION, "blue") == ALLY_ICON
    assert to_relation_label(RED_CHAMPION, "blue") == ENEMY_ICON


def test_riot_team_ids_are_accepted():
    # Riot 데이터의 team_id: 100 = 파랑, 200 = 빨강
    assert to_relation_label(RED_CHAMPION, 200) == ALLY_ICON
    assert to_relation_label(RED_CHAMPION, 100) == ENEMY_ICON
    assert normalize_team(" Red ") == "red"


def test_unknown_team_or_color_never_guesses():
    # 내 팀을 모르거나 테두리 색을 못 가리면 아군/적으로 짐작하지 않는다
    assert to_relation_label(RED_CHAMPION, None) == UNKNOWN_ICON
    assert to_relation_label(RED_CHAMPION, "purple") == UNKNOWN_ICON
    assert to_relation_label(UNKNOWN_CHAMPION, "red") == UNKNOWN_ICON


def test_typo_label_is_rejected():
    with pytest.raises(ValueError):
        to_relation_label("red_champ", "red")


def test_click_center_becomes_fixed_size_box():
    from chronos.vision.labels import icon_bbox_from_center

    # 그림 가운데 클릭 → 지름 27px 정사각형
    assert icon_bbox_from_center(
        100, 100, diameter_px=27, image_w=257, image_h=267
    ) == (
        86.5,
        86.5,
        113.5,
        113.5,
    )
    # 가장자리 아이콘은 그림 안쪽까지만
    assert icon_bbox_from_center(5, 260, diameter_px=27, image_w=257, image_h=267) == (
        0.0,
        246.5,
        18.5,
        267.0,
    )
    with pytest.raises(ValueError):
        icon_bbox_from_center(300, 10, diameter_px=27, image_w=257, image_h=267)
