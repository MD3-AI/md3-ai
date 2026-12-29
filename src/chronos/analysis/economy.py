"""골드와 아이템: 들고 죽은 골드, 내준 현상금, 회복 감소와 저항 아이템.

아이템 효과는 Riot 공개 자료에서 읽는다. 기준값은 사람 채점 전 실험값이다.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from chronos.analysis.coaching import clock, josa, scene, tip

HELD = 1_500  # 큰 아이템 재료 하나를 살 만한 골드
BOUNTY = 450
FULL_BUILD_MS = 25 * 60_000  # 이 뒤로는 살 것이 없어 골드가 남았을 수 있다
HEALED = 25_000
WOUND = re.compile(r"상처\s*(를|을|효과)")
MIN_DEATHS, MIN_SHARE = 4, 0.65
KIND = {"magic": "마법", "physical": "물리"}


@dataclass(frozen=True)
class Item:
    name: str
    price: int
    wound: bool = False  # 상대의 체력 회복을 줄이는지
    magic: float = 0  # 마법 저항력
    physical: float = 0  # 방어력
    haste: float = 0  # 스킬 가속
    ultimate_haste: float = 0


def read_items(data: Mapping[str, Any]) -> dict[int, Item]:
    out = {}
    for key, v in data.items():
        stats = v.get("stats") or {}
        text = re.sub(r"<[^>]+>", " ", v.get("description") or "")
        haste = re.search(r"스킬 가속\s+(\d+)", text)
        ultimate = re.search(r"궁극기 가속이\s+(\d+)\s*증가", text)
        out[int(key)] = Item(
            v["name"],
            v["gold"]["total"],
            bool(WOUND.search(text)),
            stats.get("FlatSpellBlockMod", 0),
            stats.get("FlatArmorMod", 0),
            float(haste[1]) if haste else 0,
            float(ultimate[1]) if ultimate else 0,
        )
    return out


class Economy:
    def __init__(self, view, items: Mapping[int, Item] | None, healed=None):
        self.view, self.items, self.healed = view, items or {}, healed or {}
        self.bought: dict[int, list[tuple[int, int]]] = {}
        for e in view.events:
            pid = e.get("participantId")
            if e["type"] == "ITEM_PURCHASED":
                self.bought.setdefault(pid, []).append((e["timestamp"], e["itemId"]))
            elif e["type"] == "ITEM_UNDO" and e.get("beforeId"):
                mine = self.bought.get(pid, [])
                last = next((x for x in reversed(mine) if x[1] == e["beforeId"]), None)
                if last:
                    mine.remove(last)

    def review(self, team: int) -> list[dict[str, Any]]:
        cards = []
        for p in self.view.players.values():
            if p.team == team:
                advice = [*self.held(p), *self.bounty(p), *self.resist(p)]
                if advice:
                    cards.append(card(p.name, advice))
        wound = self.wound(team)
        return ([card("팀 전체", wound)] if wound else []) + cards

    def deaths(self, pid: int) -> list[Mapping[str, Any]]:
        return [k for k in self.view.kills if k["victimId"] == pid]

    def held(self, p) -> list[dict[str, Any]]:
        """직전 분 기록 뒤로 아무것도 사지 않고 죽은 장면 중 골드가 가장 많은 것."""
        rows = [
            (self.view.unspent(p.pid, k["timestamp"]) or 0, k["timestamp"])
            for k in self.deaths(p.pid)
        ]
        rows = [r for r in rows if r[0] >= HELD]
        if not rows:
            return []
        gold, at = max(rows)
        later = [
            self.items[i]
            for t, i in self.bought.get(p.pid, [])
            if at < t <= at + 75_000 and i in self.items
        ]
        got = max(later, key=lambda i: i.price, default=None)
        useful = got and got.price >= 800
        if not useful and at >= FULL_BUILD_MS:
            return []
        do = (
            f"죽은 뒤에 {josa(got.name, '을', '를')} 샀어요. 싸우기 전에 귀환했다면 이 아이템을 들고 싸울 수 있었어요."
            if useful
            else "이만큼 모이면 싸움보다 귀환이 먼저예요. 웨이브를 밀고 바로 귀환해 아이템부터 사세요."
        )
        more = f" (이런 죽음 {len(rows)}번)" if len(rows) > 1 else ""
        when = f"{clock(at)} 최소 {gold:,}골드를 쓰지 않은 채 죽음{more}"
        return [tip("item", p.name, when, do, scene(at))]

    def bounty(self, p) -> list[dict[str, Any]]:
        rows = [
            (k.get("shutdownBounty") or 0, k["timestamp"]) for k in self.deaths(p.pid)
        ]
        rows = [r for r in rows if r[0] >= BOUNTY]
        if not rows:
            return []
        gold, at = max(rows)
        return [
            tip(
                "item",
                p.name,
                f"{clock(at)} 죽으면서 추가 현상금 {gold:,}골드를 내줌",
                "내 현상금이 클 때는 죽으면 상대가 한 번에 따라와요. 상대 여럿의 위치를 모르면 혼자 더 들어가지 말고, "
                "번 골드로 아이템을 산 뒤 팀과 함께 움직이세요.",
                scene(at),
            )
        ]

    def resist(self, p) -> list[dict[str, Any]]:
        """한 종류의 피해에 거듭 죽는데 그 저항을 주는 아이템을 사지 않은 경우."""
        deaths = self.deaths(p.pid)
        if len(deaths) < MIN_DEATHS or not self.items or p.role == "BOTTOM":
            return []
        taken = Counter()
        for k in deaths:
            for h in k.get("victimDamageReceived") or []:
                if h.get("participantId"):
                    taken["magic"] += h.get("magicDamage") or 0
                    taken["physical"] += h.get("physicalDamage") or 0
        total = sum(taken.values())
        if not total:
            return []
        kind, n = taken.most_common(1)[0]
        owned = [i for _, i in self.bought.get(p.pid, []) if i in self.items]
        if n / total < MIN_SHARE or any(getattr(self.items[i], kind) for i in owned):
            return []
        boots = "헤르메스의 발걸음" if kind == "magic" else "판금 장화"
        stat = "마법 저항력" if kind == "magic" else "방어력"
        return [
            tip(
                "item",
                p.name,
                f"죽을 때 받은 피해의 {n / total:.0%}가 {KIND[kind]} 피해, {stat} 아이템 구매 0개 ({len(deaths)}번 죽음)",
                f"신발을 {josa(boots, '으로', '로')} 바꾸거나 {josa(stat, '이', '가')} 붙은 아이템을 하나 섞어 보세요. "
                "한 번에 죽지 않으면 스킬을 한 번 더 쓸 수 있어요.",
            )
        ]

    def wound(self, team: int) -> list[dict[str, Any]]:
        """회복이 많은 상대가 있는데 아무도 회복 감소 아이템을 사지 않은 경우."""
        ours = [p.pid for p in self.view.players.values() if p.team == team]
        cheap = [i for i in self.items.values() if i.wound and i.price <= 1_000]
        foes = [
            (n, pid)
            for pid, n in self.healed.items()
            if n >= HEALED and pid not in ours
        ]
        if not cheap or not foes or any(
            self.items[i].wound
            for pid in ours
            for _, i in self.bought.get(pid, [])
            if i in self.items
        ):  # fmt: skip
            return []
        names = ", ".join(
            f"{self.view.players[pid].name} {n:,}"
            for n, pid in sorted(foes, reverse=True)[:2]
        )
        buy = ", ".join(sorted({f"{i.name}({i.price}골드)" for i in cheap}))
        return [
            tip(
                "item",
                "팀 전체",
                f"상대 회복량: {names}. 우리 팀 회복 감소 아이템 구매 0개",
                f"회복이 많은 상대에게는 '상처' 효과가 있는 아이템을 한 명이라도 일찍 사세요. 싼 것: {buy}.",
            )
        ]


def card(title: str, advice: list[dict[str, Any]]) -> dict[str, Any]:
    return {"grade": "", "title": title, "why": [], "advice": advice}
