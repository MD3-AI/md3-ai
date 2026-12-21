"""미니맵 아이콘 라벨 이름 변환 (Role A).

라벨링은 '보이는 팀 색' 으로 한다 (docs/vision/MINIMAP_LABELING_GUIDE.md).
  blue_champion / red_champion / unknown_champion
분석 코드(features/nearby_counts.py 등)는 '아군/적' 이름을 쓴다.
  ally_icon / enemy_icon
이 파일이 둘 사이를 바꿔 준다. 기준은 "녹화한 사람(분석 대상)이 무슨 팀이었나" 하나뿐이다.

예) 내가 빨강 팀이면 red_champion → ally_icon, blue_champion → enemy_icon

내 팀을 모르거나 테두리 색을 못 가린 아이콘은 unknown_icon 으로 바꾼다.
unknown_icon 은 아군·적 어느 쪽 수에도 세지 않으므로, 판단에 필요한 수가 부족하면
분석이 '판단 보류' 로 간다 (모르는 값을 아군/적으로 짐작하지 않는다).
"""

from __future__ import annotations

# 라벨링에 쓰는 이름 (팀 색)
BLUE_CHAMPION = "blue_champion"
RED_CHAMPION = "red_champion"
UNKNOWN_CHAMPION = "unknown_champion"
SIDE_LABELS = (BLUE_CHAMPION, RED_CHAMPION, UNKNOWN_CHAMPION)

# 분석에 쓰는 이름 (아군/적)
ALLY_ICON = "ally_icon"
ENEMY_ICON = "enemy_icon"
UNKNOWN_ICON = "unknown_icon"

# Riot 경기 데이터의 팀 번호: 100 = 파랑 팀, 200 = 빨강 팀
_TEAM_ALIASES = {
    "blue": "blue",
    100: "blue",
    "100": "blue",
    "red": "red",
    200: "red",
    "200": "red",
}
_SIDE_OF_LABEL = {BLUE_CHAMPION: "blue", RED_CHAMPION: "red"}


def normalize_team(team: str | int | None) -> str | None:
    """'blue' / 'red' / 100 / 200 같은 표현을 'blue' 또는 'red' 로 맞춘다. 모르면 None."""
    if isinstance(team, str):
        team = team.strip().lower()
    return _TEAM_ALIASES.get(team)


def to_relation_label(side_label: str, player_team: str | int | None) -> str:
    """팀 색 라벨 → 아군/적 라벨.

    side_label: blue_champion / red_champion / unknown_champion
    player_team: 분석 대상의 팀 ('blue', 'red', 100, 200). 모르면 None.
    """
    if side_label not in SIDE_LABELS:
        # 오타나 다른 클래스가 섞이면 조용히 넘기지 않고 바로 알린다
        raise ValueError(f"unknown side label: {side_label!r}")
    side = _SIDE_OF_LABEL.get(side_label)
    team = normalize_team(player_team)
    if side is None or team is None:
        return UNKNOWN_ICON
    return ALLY_ICON if side == team else ENEMY_ICON


def icon_bbox_from_center(
    cx: float, cy: float, *, diameter_px: float, image_w: int, image_h: int
) -> tuple[float, float, float, float]:
    """클릭한 아이콘 중심 → 박스 (x1, y1, x2, y2), 픽셀 단위.

    라벨링은 '원 중심 클릭' 으로 하고, 박스는 아이콘 지름(녹화마다 거의 고정)으로 만든다.
    미니맵 가장자리에 걸리면 그림 안쪽까지만 남긴다 (라벨링 기준 3장: 잘린 아이콘은 보이는 부분만).
    diameter_px 는 녹화 해상도마다 다르다. 예: 1914x1070 녹화에서 약 27px (초안 박스 중앙값).
    """
    if diameter_px <= 0 or image_w <= 0 or image_h <= 0:
        raise ValueError("diameter_px, image_w, image_h must be positive")
    if not (0 <= cx <= image_w and 0 <= cy <= image_h):
        raise ValueError(f"center ({cx}, {cy}) is outside the image")
    r = diameter_px / 2
    return (
        max(0.0, cx - r),
        max(0.0, cy - r),
        min(float(image_w), cx + r),
        min(float(image_h), cy + r),
    )
