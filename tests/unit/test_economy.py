"""골드와 아이템: 기록으로 확실한 것만 말한다."""

from chronos.analysis.economy import read_items
from chronos.analysis.fights import review_match


def raw(name, price, text="", **stats):
    return {
        "name": name, "gold": {"total": price}, "description": text, "stats": stats
    }  # fmt: skip


ITEMS = read_items(
    {
        "1": raw("대검", 1300),
        "2": raw("망각의 구", 800, "3초 동안 40%의 <b>고통스러운 상처</b>를 남깁니다."),
        "3": raw("망토", 450, FlatSpellBlockMod=20),
    }
)


def run(kills, buys=(), gold=2000, healed=0, items=ITEMS):
    match = {
        "info": {
            "participants": [
                {
                    "participantId": i,
                    "teamId": 100 if i <= 5 else 200,
                    "championName": f"C{i}",
                    "totalHeal": healed if i == 6 else 0,
                }
                for i in range(1, 11)
            ]
        }
    }
    deaths = [
        {
            "type": "CHAMPION_KILL", "timestamp": t, "killerId": 6, "victimId": 1,
            "position": {"x": 7000, "y": 7000}, "shutdownBounty": bounty,
            "victimDamageReceived": [
                {"participantId": 6, "magicDamage": 900, "physicalDamage": 100, "spellSlot": 0}
            ],
        }
        for t, bounty in kills
    ]  # fmt: skip
    events = deaths + [
        {"type": "ITEM_PURCHASED", "timestamp": t, "participantId": p, "itemId": i}
        for t, p, i in buys
    ]
    frame = {
        "timestamp": 0,
        "participantFrames": {"1": {"currentGold": gold}},
        "events": sorted(events, key=lambda e: e["timestamp"]),
    }
    data = review_match(match, {"info": {"frames": [frame]}}, items=items)
    return str(data["phases"]["blue"]["economy"])


def test_gold_held_at_death_names_what_it_bought_later():
    text = run([(50_000, 0)], [(80_000, 1, 1)])
    assert "2,000골드를 쓰지 않은 채" in text and "대검을 샀어요" in text
    assert "[40000, 53000]" in text
    assert run([(50_000, 0)], [(10_000, 1, 3)]) == "[]"  # 산 뒤라 남은 골드를 모른다
    assert run([(50_000, 0)], gold=900) == "[]"


def test_shutdown_bounty():
    assert "현상금 450골드" in run([(50_000, 450)], gold=0)
    assert run([(50_000, 100)], gold=0) == "[]"


def test_missing_resistance_and_wound_items():
    many = [(t * 60_000, 0) for t in range(1, 5)]
    assert "90%가 마법 피해, 마법 저항력 아이템 구매 0개" in run(many, gold=0)
    assert "마법 저항력" not in run(many, [(1000, 1, 3)], gold=0)
    assert "망각의 구(800골드)" in run([(50_000, 0)], gold=0, healed=30_000)
    assert "상처" not in run([(50_000, 0)], [(1000, 2, 2)], gold=0, healed=30_000)
    assert run(many, gold=0, healed=30_000, items=None) == "[]"  # 아이템 자료가 없을 때
