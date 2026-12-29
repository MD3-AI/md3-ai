"""죽은 장면 하나를 설명하는 사실 목록. 언어 모델은 이 목록 밖의 일을 말할 수 없다.

그 순간까지의 기록만 쓴다. 싸움에 나오지 않은 적의 위치와 골드는 당시 볼 수 없으므로 넣지 않고,
죽은 뒤에 벌어진 일도 넣지 않는다. 순간 체력, 스킬 적중, 웨이브 위치는 기록에 없다.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from chronos.analysis.coaching import KEYS, amount, clock, scene
from chronos.analysis.fights import place_of

# 이름만 여기서 고르고, 저항력이 실제로 붙어 있는지는 Riot 아이템 자료로 확인한다
RESIST = (
    "헤르메스의 발걸음",
    "밴시의 장막",
    "대자연의 힘",
    "정령의 형상",
    "케이닉 루컨",
)
NEAR_MS = 15_000  # 이 안의 처치는 같은 싸움으로 본다
LANES = {"TOP": ("탑", "TOP_LANE"), "MIDDLE": ("미드", "MID_LANE"), "BOTTOM": ("바텀", "BOT_LANE"), "UTILITY": ("바텀", "BOT_LANE")}  # fmt: skip
ROLE = {"TOP": "탑", "JUNGLE": "정글", "MIDDLE": "미드", "BOTTOM": "원딜", "UTILITY": "서포터"}  # fmt: skip


def death_scenes(view, items: Mapping[int, Any], pid: int) -> list[dict[str, Any]]:
    return [_scene(view, items, pid, k) for k in view.kills if k.get("victimId") == pid]


def _score(view, pid: int, at: int) -> str:
    """점수판에 보이는 킬/데스/어시스트."""
    past = [k for k in view.kills if k["timestamp"] < at]
    return "{}킬 {}데스 {}어시스트".format(
        sum(k.get("killerId") == pid for k in past),
        sum(k["victimId"] == pid for k in past),
        sum(pid in (k.get("assistingParticipantIds") or []) for k in past),
    )


def _cs(view, pid: int, at: int) -> int | None:
    rows = [f for f in view.frames if f["timestamp"] <= at]
    p = (rows[-1].get("participantFrames") or {}).get(str(pid)) if rows else None
    return p and (p.get("minionsKilled") or 0) + (p.get("jungleMinionsKilled") or 0)


def _damage(view, kill) -> tuple[list[str], str | None]:
    parts, types = Counter(), Counter()
    for h in kill.get("victimDamageReceived") or []:
        p = view.players.get(h.get("participantId"))
        types["마법"] += h.get("magicDamage") or 0
        types["물리"] += h.get("physicalDamage") or 0
        types["고정"] += h.get("trueDamage") or 0
        if p is None:
            parts["미니언·포탑·몬스터"] += amount(h)
            continue
        slot = h.get("spellSlot")
        if h.get("basic") or slot not in range(4):
            parts[f"{p.name} 기본 공격·기타"] += amount(h)
        else:
            name = next((s.name for s in p.kit if s.slot == slot), "")
            parts[f"{p.name} {KEYS[slot]} {name}".strip()] += amount(h)
    total = sum(parts.values())
    if not total:
        return [], None
    top = [f"{n} {v / total:.0%}" for n, v in parts.most_common(4) if v / total >= 0.1]
    kind, most = types.most_common(1)[0]
    return top, f"받은 피해의 {most / total:.0%}가 {kind} 피해"


def _scene(view, items, pid: int, kill: Mapping[str, Any]) -> dict[str, Any]:
    at, me = kill["timestamp"], view.players[pid]
    place = place_of(kill.get("position")) or "위치 미확인"
    foes = {kill.get("killerId"), *(kill.get("assistingParticipantIds") or [])}
    foes |= {h.get("participantId") for h in kill.get("victimDamageReceived") or []}
    foes = [view.players[i] for i in sorted(foes & set(view.players) - {pid})]
    foes = [p for p in foes if p.team != me.team]
    killer = view.players.get(kill.get("killerId"))
    facts = [
        f"{clock(at)} {place}에서 {me.name}({ROLE.get(me.role, '역할 미확인')}) 사망"
    ]
    who = killer.name if killer else "미니언·포탑·몬스터"
    others = [p.name for p in foes if p is not killer]
    facts.append(
        f"처치한 적: {who}"
        + (
            f", 같이 때린 적: {', '.join(others)}"
            if others
            else ", 다른 적은 때리지 않음"
        )
    )
    top, kind = _damage(view, kill)
    if top:
        facts.append("받은 피해: " + ", ".join(top))
        facts.append(kind)
    facts.append(
        f"레벨: {me.name} {view.level(pid, at)}"
        + "".join(f", {p.name} {view.level(p.pid, at)}" for p in foes)
    )
    near = [
        k for k in view.kills
        if k is not kill and at - NEAR_MS <= k["timestamp"] <= at
        and (place_of(k.get("position")) == place or pid in view.involved(k))
    ]  # fmt: skip
    for k in near:
        victim, by = view.players[k["victimId"]], view.players.get(k.get("killerId"))
        side = "아군" if victim.team == me.team else "적"
        facts.append(
            f"죽기 {round((at - k['timestamp']) / 1000)}초 전 {side} {victim.name} 사망"
            + (f" ({by.name} 처치)" if by else "")
        )
    got = sum(view.players[k["victimId"]].team != me.team for k in near)
    lost = 1 + sum(view.players[k["victimId"]].team == me.team for k in near)
    facts.append(
        f"이 싸움에서 죽는 순간까지 주고받은 것: 적 {got}명 처치, 아군 {lost}명 사망"
    )
    helpers = {
        i for k in (kill, *near) for i in view.involved(k)
        if view.players[i].team == me.team and i != pid
    }  # fmt: skip
    facts.append(
        "같이 싸운 아군: " + ", ".join(view.players[i].name for i in sorted(helpers))
        if helpers
        else "기록상 같이 싸운 아군 없음"
    )
    down = {t: view.dead(t, at) for t in (me.team, 300 - me.team)}
    down[me.team].pop(pid, None)
    facts.append(
        f"그때 살아 있던 인원: 아군 {5 - len(down[me.team])}명(본인 포함), 적 {5 - len(down[300 - me.team])}명"
    )
    facts.append(f"그때까지 {me.name} 성적: {_score(view, pid, at)}")
    rival = next(
        (p for p in view.players.values() if p.role == me.role and p.team != me.team and me.role),
        None,
    )  # fmt: skip
    if rival:
        mine, theirs = _cs(view, pid, at), _cs(view, rival.pid, at)
        facts.append(f"맞라인 {rival.name} 성적: {_score(view, rival.pid, at)}")
        if mine is not None and theirs is not None:
            facts.append(f"직전 분 CS: {me.name} {mine}, {rival.name} {theirs}")
    if me.role in LANES:
        label, lane = LANES[me.role]
        gone = Counter(
            e.get("teamId") for e in view.events
            if e["type"] == "BUILDING_KILL" and e.get("laneType") == lane
            and e.get("buildingType") == "TOWER_BUILDING" and e["timestamp"] <= at
        )  # fmt: skip
        facts.append(
            f"{label} 라인에서 부서진 포탑: 우리 {gone[me.team]}개, 상대 {gone[300 - me.team]}개"
            + (" → 라인전은 이미 끝난 상태" if sum(gone.values()) else " → 라인전 중")
        )
    gold = view.unspent(pid, at)
    if gold is not None:
        facts.append(f"쓰지 않은 골드: 최소 {gold}")
    if items:
        owned = [items[i] for i in _owned(view, pid, at) if i in items]
        big = [i.name for i in owned if i.price >= 2_000]
        facts.append("완성한 아이템: " + (", ".join(big) or "없음"))
        resist = [i.name for i in owned if i.magic]
        facts.append("마법 저항력 아이템: " + (", ".join(resist) or "없음"))
        choices = [
            n for n in RESIST if any(i.name == n and i.magic for i in items.values())
        ]
        if kind and "마법" in kind and not resist and choices:
            facts.append("마법 피해를 줄여 주는 아이템: " + ", ".join(choices))
    recent = [o for o in view.objectives if at - 60_000 <= o.at_ms <= at]
    for (team, name), n in Counter((o.team, o.name) for o in recent).items():
        side = "우리" if team == me.team else "상대"
        facts.append(
            f"죽기 전 1분 안에 {side} 팀이 {name} 획득" + (f" {n}번" if n > 1 else "")
        )
    return {
        "at_ms": at,
        "place": place,
        "killer": who,
        "facts": {f"F{i}": text for i, text in enumerate(facts, 1)},
        # 이 싸움에 나온 챔피언. 조언은 이들만 말할 수 있다
        "champions": sorted(
            {me.name, *(p.name for p in foes), *(view.players[i].name for i in helpers)}
            | {view.players[k["victimId"]].name for k in near}
        ),
        # 사실에 나오지 않은 아이템. 모델은 효과를 자주 틀려서 말하지 못하게 한다
        "other_items": sorted(
            {i.name for i in items.values() if len(i.name) > 2}
            - {n for i in items.values() for n in [i.name] if any(n in f for f in facts)}
        ),
        "clips": [scene(at)],
    }  # fmt: skip


def _owned(view, pid: int, at: int) -> list[int]:
    have: list[int] = []
    for e in view.events:
        if e.get("participantId") != pid or e["timestamp"] > at:
            continue
        if e["type"] == "ITEM_PURCHASED":
            have.append(e["itemId"])
        elif e["type"] in ("ITEM_SOLD", "ITEM_DESTROYED") and e["itemId"] in have:
            have.remove(e["itemId"])
        elif e["type"] == "ITEM_UNDO" and e.get("beforeId") in have:
            have.remove(e["beforeId"])
    return have
