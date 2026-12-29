"""아이템과 룬에서 스킬 가속을 계산한다. Riot 타임라인의 abilityHaste 는 늘 0 이라 쓸 수 없다.

용 효과와 쌓이는 아이템 효과, 챔피언 고유의 초기화는 넣지 않으므로 실제 쿨타임은 더 짧을 수 있다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SHARD, TRANSCENDENCE, ULTIMATE_HUNTER = 5007, 8210, 8106
SHARD_HASTE = 8
HUNTER_MAX = 31  # 쌓인 수가 기록에 없어 가장 짧은 쿨타임으로 본다


def inventory(events, pid: int, at: int) -> list[int]:
    """그 순간 갖고 있던 아이템. 되돌리기로 돌아온 재료는 기록에 없어 빠진다."""
    have: list[int] = []
    for e in events:
        if e.get("participantId") != pid or e["timestamp"] > at:
            continue
        gone = added = None
        if e["type"] == "ITEM_PURCHASED":
            added = e["itemId"]
        elif e["type"] in {"ITEM_SOLD", "ITEM_DESTROYED"}:
            gone = e["itemId"]
        elif e["type"] == "ITEM_UNDO":
            gone, added = e.get("beforeId"), e.get("afterId")
        if gone in have:
            have.remove(gone)
        if added:
            have.append(added)
    return have


def runes(participant: Mapping[str, Any]) -> set[int]:
    perks = participant.get("perks") or {}
    chosen = {
        s.get("perk")
        for style in perks.get("styles") or []
        for s in style.get("selections") or []
    }
    return chosen | set((perks.get("statPerks") or {}).values())


class Haste:
    def __init__(self, view, match: Mapping[str, Any], items: Mapping[int, Any] | None):
        self.view, self.items = view, items or {}
        self.runes = {
            p["participantId"]: runes(p) for p in match["info"]["participants"]
        }

    def __call__(self, pid: int, slot: int, at: int) -> float:
        owned = [
            self.items[i]
            for i in inventory(self.view.events, pid, at)
            if i in self.items
        ]
        total = sum(i.haste for i in owned)
        mine = self.runes.get(pid, set())
        if SHARD in mine:
            total += SHARD_HASTE
        if TRANSCENDENCE in mine:
            level = self.view.level(pid, at)
            total += 5 * ((level >= 5) + (level >= 8))
        if slot == 3:
            total += sum(i.ultimate_haste for i in owned)
            if ULTIMATE_HUNTER in mine:
                total += HUNTER_MAX
        return total
