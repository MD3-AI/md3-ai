"""체력바 라벨 모양 바꾸기: 한 번 클릭(점) ↔ 체력바 틀 박스 (Role A).

화면 챔피언 체력바는 해상도가 같으면 크기가 거의 고정이다. 그래서 라벨링할 때
박스를 끌어서 그리지 않고 **체력바 가운데를 한 번 클릭**하면, 정해진 크기의 박스로 바꾼다.

- 클릭 위치: 체력 줄(틀)의 가로·세로 가운데.
- 박스: 왼쪽 레벨 상자부터 오른쪽 끝까지, 체력·자원 줄 포함 (닉네임 줄 제외).
- 크기 기준은 1914px 너비 화면에서 잰 px. 다른 해상도는 너비 비율로 늘이고 줄인다.
- 모든 좌표는 그림 픽셀 (x 오른쪽, y 아래). 박스는 그림 밖으로 나가면 잘라낸다.

측정값(2026-12-23, 본인 시점 녹화 1914px): 체력 줄 길이 약 104px, 높이 약 10px.
틀 여백은 채움 시작점 기준 왼쪽 34, 오른쪽 110, 위 5, 아래 7 (`make_hp_bar_label_tasks` 박스와 같음).
"""

from __future__ import annotations

REF_WIDTH_PX = 1914  # 크기 기준 화면 너비
BOX_LEFT_PX, BOX_RIGHT_PX, BOX_TOP_PX, BOX_BOTTOM_PX = (
    34,
    110,
    5,
    7,
)  # 채움 시작점 기준 여백
BAR_LEN_PX = 104  # 체력 줄 길이
BAR_H_PX = 10  # 체력 줄 높이 (점 → 박스 변환 때 쓰는 기준값)

# 클릭(체력 줄 가운데) 기준 박스 여백
_CX = BAR_LEN_PX / 2
_CY = BAR_H_PX / 2
P_LEFT = BOX_LEFT_PX + _CX  # 86
P_RIGHT = BOX_RIGHT_PX - _CX  # 58
P_TOP = BOX_TOP_PX + _CY  # 10
P_BOTTOM = BOX_BOTTOM_PX + _CY  # 12

Box = tuple[float, float, float, float]  # (x0, y0, x1, y1) 픽셀


def _scale(width: int) -> float:
    return width / REF_WIDTH_PX


def _clip(x0: float, y0: float, x1: float, y1: float, width: int, height: int) -> Box:
    return (max(0.0, x0), max(0.0, y0), min(float(width), x1), min(float(height), y1))


def box_from_fill(x: float, y: float, h: float, width: int, height: int) -> Box:
    """규칙 검출 결과(채움 시작점 x, 위 y, 높이 h) → 틀 박스."""
    k = _scale(width)
    return _clip(
        x - BOX_LEFT_PX * k,
        y - BOX_TOP_PX * k,
        x + BOX_RIGHT_PX * k,
        y + h + BOX_BOTTOM_PX * k,
        width,
        height,
    )


def point_from_fill(x: float, y: float, h: float, width: int) -> tuple[float, float]:
    """규칙 검출 결과 → 클릭 위치(체력 줄 가운데)."""
    return (x + _CX * _scale(width), y + h / 2)


def box_from_point(cx: float, cy: float, width: int, height: int) -> Box:
    """클릭 위치(체력 줄 가운데) → 틀 박스."""
    k = _scale(width)
    return _clip(
        cx - P_LEFT * k,
        cy - P_TOP * k,
        cx + P_RIGHT * k,
        cy + P_BOTTOM * k,
        width,
        height,
    )


def point_from_box(box: Box, width: int, height: int) -> tuple[float, float]:
    """틀 박스 → 클릭 위치. 왼쪽·위가 그림 끝에서 잘렸으면 오른쪽·아래 끝을 기준으로 잡는다."""
    k = _scale(width)
    x0, y0, x1, y1 = box
    cx = x1 - P_RIGHT * k if x0 <= 0 else x0 + P_LEFT * k
    cy = y1 - P_BOTTOM * k if y0 <= 0 else y0 + P_TOP * k
    return (cx, cy)
