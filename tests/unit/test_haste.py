from types import SimpleNamespace

from chronos.analysis.economy import read_items
from chronos.analysis.haste import (
    SHARD,
    TRANSCENDENCE,
    ULTIMATE_HUNTER,
    Haste,
    inventory,
)

RAW = {
    "1": ("재료", "<stats>스킬 가속 <attention>10</attention></stats>"),
    "2": ("완성", "<stats>스킬 가속 <attention>15</attention></stats> 궁극기 가속이 20 증가합니다."),
    "3": ("장화", "소환사 주문 가속이 10 증가합니다."),
}  # fmt: skip
ITEMS = read_items(
    {
        k: {"name": n, "description": d, "gold": {"total": 1}}
        for k, (n, d) in RAW.items()
    }
)


def item(kind, at, **ids):
    return {"type": f"ITEM_{kind}", "timestamp": at, "participantId": 1, **ids}


def make(events, perks=(), shards=(), level=1):
    styles = [{"selections": [{"perk": p} for p in perks]}]
    stat = {str(i): s for i, s in enumerate(shards)}
    person = {"participantId": 1, "perks": {"styles": styles, "statPerks": stat}}
    view = SimpleNamespace(events=events, level=lambda pid, at: level)
    return Haste(view, {"info": {"participants": [person]}}, ITEMS)


def test_reads_only_skill_haste():
    assert (ITEMS[1].haste, ITEMS[2].haste, ITEMS[3].haste) == (10, 15, 0)
    assert [ITEMS[i].ultimate_haste for i in (1, 2, 3)] == [0, 20, 0]


def test_inventory_follows_builds_sales_and_undo():
    events = [
        item("PURCHASED", 1, itemId=1),
        item("DESTROYED", 5, itemId=1),
        item("PURCHASED", 5, itemId=2),
        item("PURCHASED", 7, itemId=3),
        item("UNDO", 8, beforeId=3, afterId=0),
        item("SOLD", 9, itemId=2),
        item("UNDO", 10, beforeId=0, afterId=2),
        {**item("PURCHASED", 1, itemId=3), "participantId": 2},
    ]
    assert [inventory(events, 1, t) for t in (1, 5, 7, 8, 9, 10)] == [
        [1], [2], [2, 3], [2], [], [2],
    ]  # fmt: skip


def test_haste_adds_items_and_runes():
    haste = make([item("PURCHASED", 5, itemId=2)])
    assert (haste(1, 0, 1), haste(1, 0, 5), haste(1, 3, 5)) == (0, 15, 35)
    assert make([], [ULTIMATE_HUNTER], [SHARD])(1, 0, 1) == 8
    assert make([], [ULTIMATE_HUNTER], [SHARD])(1, 3, 1) == 39
    assert [make([], [TRANSCENDENCE], level=n)(1, 0, 1) for n in (4, 5, 8)] == [
        0,
        5,
        10,
    ]
