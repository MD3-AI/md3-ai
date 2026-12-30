import pytest

from chronos.agents.advice_checks import repeated_purchase, rule_problem, supported


@pytest.mark.parametrize(
    "fact, claim, valid",
    [
        ("아군 2명, 적 3명", "아군은 3명이었어요.", False),
        ("아군 2명, 적 3명", "상대 3명과 아군 2명", True),
        ("피해량 800", "800골드", False),
        ("피해량 800", "피해를 800 줬어요.", True),
        ("쓰지 않은 골드: 최소 1200", "1,200골드", False),
        ("쓰지 않은 골드: 최소 1200", "최소 1,200골드", True),
        ("받은 피해: 제드 Q 65%", "제드 Q가 65%였어요.", True),
        ("받은 피해: 제드 Q 65%", "65골드", False),
        ("직전 분 CS: 아리 52, 제드 50", "아리 52CS", True),
        ("레벨: 아리 8", "8레벨", True),
        ("레벨: 아리 8", "8초", False),
    ],
)
def test_quantity_units(fact, claim, valid):
    assert supported(claim, [fact]) == valid


@pytest.mark.parametrize(
    "condition, valid",
    [
        ("1,200골드 이상", True),
        ("골드가 1200 초과", False),
        ("골드 1199 초과", True),
        ("골드 1300 미만", False),
        ("1200골드 이하", False),
    ],
)
def test_minimum_does_not_establish_an_upper_bound(condition, valid):
    rule = f"상황: {condition} / 판단: 귀환"
    assert rule_problem(rule, ["쓰지 않은 골드: 최소 1200"], "귀환하세요.") != valid
    assert rule_problem(rule, [], "귀환하세요.")


def test_different_item_goals_and_non_purchase_are_allowed():
    previous = ["방어력 장비를 갖추세요."]
    assert repeated_purchase("방어력 아이템을 구매하세요.", previous)
    assert not repeated_purchase("주문력 아이템을 구매하세요.", previous)
    assert not repeated_purchase("상대 방어력을 확인하세요.", previous)
