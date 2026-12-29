"""교전에서 바로 고칠 수 있는 것만 뽑는다: 스킬 사용, 미아핑과 합류, 상대 스킬이 빠진 시간.

인원수, 처치 수, 포탑 피해처럼 화면만 봐도 아는 말은 만들지 않는다.
스킬 효과와 쿨타임은 Riot 공개 자료의 설명에서 읽는다. 설명 속 낱말로 분류하므로
조건부 효과를 항상 있는 효과로 볼 수 있다. 스킬을 쓴 시각은 기록에 없어 "맞힌 기록"만 말한다.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from math import hypot
from typing import Any

from chronos.analysis.champion_skills import ROLES

KEYS = "QWER"
HARD_CC = re.compile(
    "속박|묶|기절|공중|띄|공포|도망|제압|밀어내|밀쳐|끌어당|매혹|도발|수면|잠들|변이"
)
ESCAPE = re.compile(
    "돌진|도약|뛰어|돌격|순간이동|깡충|보호막|보호해|방어막|피해가 감소|투명"
)
DASH = re.compile("돌진|도약|뛰어|돌격|순간적으로 이동|순간이동")
DAMAGE = re.compile("피해를 (입|줍|주)|물리 피해|마법 피해")
LANE_OF = {
    "TOP": "탑 라인",
    "MIDDLE": "미드",
    "BOTTOM": "바텀 라인",
    "UTILITY": "바텀 라인",
}
ROAM_UNTIL = 20 * 60_000
JOIN_SECONDS = 15
LATE_SECONDS = 25
THERE_SECONDS = 5  # 이보다 가까웠으면 기록에 없어도 현장에 있었을 수 있다
ONE_BY_ONE_MS = 4_000
HIT_BEFORE_MS = (
    10_000  # 스킬은 처치보다 몇 초 먼저 맞았을 수 있어 그만큼 일찍 돌아온다고 본다
)
RECAST_MS = 15_000  # 이 안에 다시 맞은 것은 같은 궁극기가 이어진 것일 수 있다
# 평타에 붙는 강화 스킬 (챔피언, 칸). 날아오는 순간이 없어 맞춰 피하라고 할 수 없다
ON_HIT = {
    ("masteryi", 2), ("kogmaw", 1), ("varus", 1), ("kayle", 2), ("vayne", 1), ("teemo", 2),
}  # fmt: skip
CAME_MS, CAME_NEAR = 15_000, 3_000
JOIN_SEEN_MS = 20_000  # 합류는 몇 초가 중요하므로 더 최근 위치만 쓴다
SEEN_MS = 30_000  # 이보다 오래된 위치로는 거리를 말하지 않는다


@dataclass(frozen=True)
class Skill:
    slot: int
    name: str
    cooldown: tuple[float, ...]
    text: str
    roles: tuple[bool, bool, bool] | None = None  # 제압, 이동, 방어

    def __str__(self) -> str:
        # 변신 챔피언은 두 이름이 이어져 있다. 자판 글자가 있으므로 앞 이름만 쓴다
        return f"{KEYS[self.slot]} {self.name.split(' / ')[0]}".strip()

    @property
    def hard_cc(self) -> bool:
        return self.roles[0] if self.roles else bool(HARD_CC.search(self.text))

    @property
    def escape(self) -> bool:
        if self.roles:
            return self.roles[1] or self.roles[2]
        return bool(ESCAPE.search(self.text))

    @property
    def dash(self) -> bool:
        return self.roles[1] if self.roles else bool(DASH.search(self.text))

    @property
    def precious(self) -> bool:
        """아끼거나 피할 만한 스킬. 몇 초마다 쓰는 스킬을 아끼라는 말은 하지 않는다."""
        if self.slot == 3 or not self.cooldown:
            return True
        return self.cooldown[0] >= (8 if self.hard_cc else 10)

    @property
    def damage(self) -> bool:
        return bool(DAMAGE.search(self.text))


def read_skills(spells, champion: str = "") -> tuple[Skill, ...]:
    """Data Dragon 챔피언 자료의 spells → 스킬 네 개."""
    known = ROLES.get(champion.lower())
    return tuple(
        Skill(
            i,
            s["name"],
            tuple(s.get("cooldown") or ()),
            re.sub("<[^>]+>", " ", s.get("description") or ""),
            tuple(i in part for part in known) if known else None,
        )
        for i, s in enumerate(spells[:4])
    )


def clock(ms: float) -> str:
    return f"{int(ms) // 60_000}:{int(ms) // 1000 % 60:02d}"


def josa(word: str, closed: str, opened: str) -> str:
    """받침이 있으면 closed, 없거나 한글이 아니면 opened 를 붙인다."""
    letters = [c for c in word if c.isalnum()] or [
        "a"
    ]  # "로켓!" 처럼 기호로 끝나는 이름
    code = ord(letters[-1]) - 0xAC00
    if closed == "으로" and code % 28 == 8:  # ㄹ 받침 뒤에는 '로' (사슬로)
        return word + opened
    return word + (closed if 0 <= code < 11_172 and code % 28 else opened)


def scene(at: float, end: float | None = None) -> list[int]:
    """영상에서 볼 구간(경기 시각 ms): 사건 10초 전부터 3초 뒤까지, 길어도 25초."""
    last = min(max(at, end or at), at + 12_000)
    return [max(0, int(at) - 10_000), int(last) + 3_000]


def tip(kind: str, who: str, when: str, do: str, *clips: list[int]) -> dict[str, Any]:
    return {"kind": kind, "who": who, "when": when, "do": do, "clips": list(clips)}


def amount(hit: Mapping[str, Any]) -> int:
    return sum(hit.get(k) or 0 for k in ("physicalDamage", "magicDamage", "trueDamage"))


def slots(hits, owner: int | None = None) -> Counter:
    """(선수, 스킬 칸) → 피해."""
    out = Counter()
    for h in hits or []:
        if h.get("basic") or h.get("spellSlot") not in range(4):
            continue
        if owner in (None, h.get("participantId")):
            out[h.get("participantId"), h["spellSlot"]] += amount(h)
    return out


class Coach:
    def __init__(
        self,
        view,
        place_of,
        landed=lambda key, slot: None,
        haste=lambda pid, slot, at: 0,
    ):
        self.view, self.place_of, self.landed = view, place_of, landed
        self.haste = haste
        self.ranks: dict[int, list[tuple[int, int]]] = {}
        for e in view.events:
            if e["type"] == "SKILL_LEVEL_UP" and e.get("levelUpType") != "EVOLVE":
                self.ranks.setdefault(e["participantId"], []).append(
                    (e["timestamp"], e["skillSlot"] - 1)
                )

    # 기록 읽기
    def name(self, pid: int) -> str:
        return self.view.players[pid].name

    def rank(self, pid: int, slot: int, at: int) -> int:
        return sum(t <= at and s == slot for t, s in self.ranks.get(pid, []))

    def skill(self, pid: int, slot: int) -> Skill:
        kit = self.view.players[pid].kit
        return kit[slot] if slot < len(kit) else Skill(slot, "", (), "")

    def learned(self, pid: int, at: int) -> list[Skill]:
        return [s for s in self.view.players[pid].kit if self.rank(pid, s.slot, at)]

    def seen(self, pid: int, at: int) -> tuple[int, dict[str, Any]] | None:
        """그 순간 이전의 마지막 1분 기록."""
        frame = max(
            (f for f in self.view.frames if f["timestamp"] <= at),
            key=lambda f: f["timestamp"],
            default=None,
        )
        stat = ((frame or {}).get("participantFrames") or {}).get(str(pid))
        return (frame["timestamp"], stat) if stat and stat.get("position") else None

    def came(self, pid: int, fight) -> bool:
        """교전 도중이나 직후 기록에서 그 자리에 있었는지. 피해 기록이 없어도 온 것이다."""
        spot = fight.kills[0]["position"]
        for f in self.view.frames:
            if fight.start <= f["timestamp"] <= fight.end + CAME_MS:
                p = ((f.get("participantFrames") or {}).get(str(pid)) or {}).get(
                    "position"
                )
                if p and hypot(p["x"] - spot["x"], p["y"] - spot["y"]) <= CAME_NEAR:
                    return True
        return False

    @staticmethod
    def travel(stat: Mapping[str, Any], to: Mapping[str, Any]) -> int:
        """직선거리를 이동 속도로 나눈 초. 실제 길은 더 멀다. 귀환 직후 가속은 뺀다."""
        speed = (stat.get("championStats") or {}).get("movementSpeed") or 350
        p = stat["position"]
        return round(
            hypot(p["x"] - to["x"], p["y"] - to["y"]) / min(420, max(325, speed))
        )

    def cooldown(self, pid: int, slot: int, at: int) -> int | None:
        rank, seen = self.rank(pid, slot, at), self.seen(pid, at)
        base = self.skill(pid, slot).cooldown
        if not rank or not base or not seen:
            return None
        # 기록의 abilityHaste 는 실제 경기에서 늘 0 이라 아이템과 룬으로 계산한 값을 함께 본다
        recorded = (seen[1].get("championStats") or {}).get("abilityHaste") or 0
        haste = max(recorded, self.haste(pid, slot, at))
        return round(base[min(rank, len(base)) - 1] * 100 / (100 + haste))

    def cooling(self, pid: int, slot: int, at: int) -> bool:
        """앞선 처치에 이 스킬이 맞은 기록이 있고 아직 쿨타임일 수 있으면 True."""
        cd = self.cooldown(pid, slot, at)
        return cd is not None and any(
            at - cd * 1000 < k["timestamp"] < at
            and slots(k.get("victimDamageReceived"), pid)[pid, slot]
            for k in self.view.kills
        )

    # 교전 조언
    def fight(self, r) -> list[dict[str, str]]:
        out = []
        if r.lost:
            out += self.one_by_one(r)
            out += self.roams(r.fight, r.team)
            out += self.threat(r)
            out += self.unused(r)
            if r.result() < 0:
                told = {x["who"] for x in out if x["kind"] == "map"}
                out += [x for x in self.join(r) if x["who"] not in told]
        if r.won:
            out += self.own_roams(r)
            out += self.combo(r)
        for t in out:
            t["clips"] = t["clips"] or [scene(r.fight.start, r.fight.end)]
        return out[:5]

    def one_by_one(self, r) -> list[dict[str, Any]]:
        """더 적은 상대에게 간격을 두고 차례로 죽은 교전."""
        killer, n = (
            Counter(
                k.get("killerId")
                for k in r.lost
                if k.get("killerId") in self.view.players
            ).most_common(1)[0]
            if any(k.get("killerId") for k in r.lost)
            else (None, 0)
        )
        rows = [k for k in r.lost if k.get("killerId") == killer]
        gaps = [b["timestamp"] - a["timestamp"] for a, b in itertools.pairwise(rows)]
        if n < 2 or r.joined[0] <= r.joined[1] or min(gaps) < ONE_BY_ONE_MS:
            return []
        order = " → ".join(
            f"{clock(k['timestamp'])} {self.name(k['victimId'])}" for k in rows
        )
        enemy = self.name(killer)
        return [
            tip(
                "map",
                ", ".join(dict.fromkeys(self.name(k["victimId"]) for k in rows)),
                f"{enemy}에게 차례로 죽음: {order}",
                f"첫 아군이 죽은 뒤 이어서 싸우지 말고 물러나 모이세요. 그다음 같은 때에 {enemy}에게 "
                "스킬을 몰아 써야 회복하거나 스킬을 다시 쓸 틈을 주지 않아요.",
                scene(rows[0]["timestamp"], rows[-1]["timestamp"]),
            )
        ]

    def threat(self, r) -> list[dict[str, str]]:
        """우리를 가장 많이 녹인 상대 스킬 하나와 대응할 우리 스킬."""
        dealt, total = Counter(), 0
        for k in r.lost:
            hits = k.get("victimDamageReceived") or []
            total += sum(map(amount, hits))
            for (pid, slot), n in slots(hits).items():
                if (
                    pid in r.fight.members[r.enemy]
                    and self.skill(pid, slot).precious
                    and (self.view.players[pid].key, slot) not in ON_HIT
                ):
                    dealt[pid, slot] += n
        if not dealt:
            return []
        (foe, slot), n = dealt.most_common(1)[0]
        if n < 0.25 * total:
            return []
        skill, enemy = self.skill(foe, slot), self.name(foe)
        hurt = [
            k for k in r.lost if slots(k.get("victimDamageReceived"), foe)[foe, slot]
        ]
        victims = list(dict.fromkeys(k["victimId"] for k in hurt))
        at = hurt[0]["timestamp"]
        steps, told = [], set()
        for pid in victims:
            away = [
                s
                for s in self.learned(pid, at)
                if s.escape and s.precious and not s.hard_cc
            ]
            if away:
                best = min(away, key=lambda s: (s.slot == 3, not s.dash))
                told.add((pid, best.slot))
                steps.append(
                    f"{josa(self.name(pid), '은', '는')} {josa(str(best), '을', '를')} 아껴 뒀다가 "
                    f"{josa(enemy, '이', '가')} {KEYS[slot]}를 쓸 때 피하거나 버티는 데 쓰세요."
                )
        # 멀리서 쏘기만 하는 상대는 들어오는 순간이 없다
        dives = any(x.dash for x in self.view.players[foe].kit)
        holders = [
            (s.slot == 3, pid, s)
            for pid in sorted(r.fight.members[r.team])
            for s in self.learned(pid, at)
            if dives
            and s.hard_cc
            and s.precious
            and (pid, s.slot) not in told
            and (
                s.slot != 3 or slot == 3
            )  # 일반 스킬 하나를 막으려고 궁극기를 쓰게 하지 않는다
        ]
        if holders:
            _, pid, s = min(holders, key=lambda h: h[:2])
            same = steps and {pid} == {p for p, _ in told}
            subject = "" if same else josa(self.name(pid), "은", "는") + " "
            steps.append(
                f"{subject}{josa(str(s), '은' if same else '을', '는' if same else '를')} 남겨 뒀다가 "
                f"{josa(enemy, '이', '가')} 싸움에 들어오면 {enemy}에게 쓰세요."
            )
        who = ", ".join(map(self.name, victims))
        out = []
        if steps:
            text = f"죽기 전에 받은 피해의 {n / total:.0%}가 {enemy}의 {skill}"
            out.append(tip("skill", who, text, " ".join(steps[:2]), scene(at)))
        return out + self.window(r, foe, slot, hurt[-1]["timestamp"])

    def window(self, r, foe: int, slot: int, at: int) -> list[dict[str, str]]:
        """긴 쿨타임 스킬이 빠진 뒤 싸울 수 있는 시간과 실제로 썼는지."""
        cd = self.cooldown(foe, slot, at)
        if slot != 3 or cd is None or cd < 40:
            return []
        end = at + cd * 1000 - HIT_BEFORE_MS
        # 이 시간 안에 같은 궁극기가 또 맞았으면 추정이 틀린 것이므로 말하지 않는다
        if any(
            at + RECAST_MS < k["timestamp"] < end
            and slots(k.get("victimDamageReceived"), foe)[foe, slot]
            for k in self.view.kills
        ):
            return []
        later = [
            k
            for k in self.view.kills
            if r.fight.end < k["timestamp"] < end and foe in self.view.involved(k)
        ]
        won = [k for k in later if self.view.players[k["victimId"]].team == r.enemy]
        used = (
            f"실제로 {clock(won[0]['timestamp'])}에 이 시간을 써서 {josa(self.name(won[0]['victimId']), '을', '를')} 끊었어요."
            if won
            else f"이 시간에 {josa(self.name(foe), '을', '를')} 상대로 얻은 처치는 없었어요."
        )
        return [
            tip(
                "gain",
                "팀 전체",
                f"{self.name(foe)} {josa(str(self.skill(foe, slot)), '이', '가')} 빠진 뒤 {clock(end)}까지 (쿨 약 {cd}초)",
                f"부활하는 대로 채팅이나 핑으로 궁극기가 없다고 알리고, 이 시간 안에 다음 싸움이나 오브젝트를 거세요. {used}",
                scene(at),
            )
        ]

    def unused(self, r) -> list[dict[str, Any]]:
        """죽기 전 피해 기록이 없는 핵심 스킬. 안 썼는지 빗나갔는지 모르므로 확인할 장면만 알린다."""
        out = []
        for k in r.lost:
            if "victimDamageDealt" not in k:
                continue
            pid, at = k["victimId"], k["timestamp"]
            hit = {slot for _, slot in slots(k["victimDamageDealt"])}
            for s in self.learned(pid, at):
                if (
                    s.slot not in hit
                    and (s.hard_cc or s.slot == 3)
                    and not self.cooling(pid, s.slot, at)
                    and self._expected(self.view.players[pid].key, s)
                ):
                    out.append((not s.hard_cc, at, s.slot, pid, s))
        if not out:
            return []
        # 같은 말이 되풀이되지 않게 한 교전에 하나만 보여 준다
        _, at, _, pid, s = min(out, key=lambda x: x[:4])
        return [
            tip(
                "check",
                self.name(pid),
                f"{clock(at)} 죽기 전까지 {josa(str(s), '으로', '로')} 준 피해가 0",
                "못 쓰고 죽었는지, 썼는데 빗나갔는지, 쿨타임이었는지는 기록에 없어요. 영상으로 확인하세요.",
                scene(at),
            )
        ]

    def _expected(self, key: str, s: Skill) -> bool:
        """상위 티어가 죽기 전에 대부분 맞히는 스킬만 확인할 가치가 있다고 본다."""
        rate = self.landed(key, s.slot)
        return bool(rate) and rate[1] >= 0.6

    def combo(self, r) -> list[dict[str, str]]:
        """두 명 이상의 스킬이 이어진 처치 하나: 제압 스킬 다음에 피해 스킬."""
        for k in r.won:
            # 피해 목록에는 몇 초 전 피해도 들어 있다. 먼저 죽은 아군의 스킬은 이어진 것이 아니다
            gone = self.view.dead(r.team, k["timestamp"])
            hits = Counter(
                {
                    (pid, slot): n
                    for (pid, slot), n in slots(k.get("victimDamageReceived")).items()
                    if pid in r.fight.members[r.team] and pid not in gone
                }
            )
            lock = [(p, s) for p, s in hits if self.skill(p, s).hard_cc]
            for pid, slot in sorted(lock, key=lambda x: x[1] != 3):
                follow = [(p, s) for (p, s), _ in hits.most_common() if p != pid]
                if not follow:
                    continue
                p2, s2 = follow[0]
                first = f"{self.name(pid)} {self.skill(pid, slot)}"
                second = f"{self.name(p2)} {self.skill(p2, s2)}"
                after = self.skill(p2, s2)
                # 뒤 스킬도 궁극기나 제압이면 어느 쪽이 먼저여야 하는지 정할 근거가 없다
                if s2 == 3 or after.hard_cc:
                    do = f"{josa(first, '과', '와')} {josa(second, '을', '를')} 한 명에게 같이 쓰는 조합이 통했어요. 다음 싸움 전에 누구에게 쓸지 핑으로 정해 두세요."
                else:
                    do = f"{josa(first, '이', '가')} 맞으면 바로 {josa(second, '을', '를')} 이어 쓰세요."
                found = tip(
                    "good",
                    f"{self.name(pid)}, {self.name(p2)}",
                    f"{clock(k['timestamp'])} {josa(self.name(k['victimId']), '을', '를')} 끊은 조합: {first} + {second}",
                    do + " 이번에 실제로 쓴 순서는 기록에 없어요.",
                    scene(k["timestamp"]),
                )
                # 한 번뿐인 흔한 연계는 보여 주지 않는다 (fights._merge_repeats)
                return [{**found, "minor": 3 not in (slot, s2)}]
        return []

    def join(self, r) -> list[dict[str, str]]:
        """싸움에 없던 아군 중 가장 가까운 사람이 몇 초 거리였는지."""
        start, spot = r.fight.start, r.fight.kills[0].get("position")
        near = []
        for p in self.view.players.values():
            if (
                not spot
                or p.team != r.team
                or p.pid in r.fight.members[r.team]
                or p.pid in r.dead_us
                or p.role == "UTILITY"
            ):
                continue
            seen = self.seen(p.pid, start)
            if seen and start - seen[0] <= JOIN_SEEN_MS:
                sec = self.travel(seen[1], spot)
                if sec <= THERE_SECONDS or self.came(p.pid, r.fight):
                    return []
                near.append((sec, p.pid, seen))
        if not near or (r.joined[0] < 2 and min(n[0] for n in near) > 8):
            return []
        sec, pid, (at, stat) = min(near, key=lambda x: x[:2])
        place = self.place_of(stat["position"])
        when = f"{clock(at)}에 {place}, 교전 자리까지 걸어서 약 {sec}초 (직선 기준)"
        if sec <= JOIN_SECONDS:
            do = "금방 도착할 수 있는 거리였어요. 먹던 웨이브나 캠프를 두고 합류하고, '가는 중' 핑을 찍어 팀이 기다리게 하세요."
        elif sec <= LATE_SECONDS:
            do = (
                f"도착까지 {sec}초쯤 걸려요. '가는 중' 핑을 찍고, 팀은 도착할 때까지 싸움을 걸지 말고 "
                "물러나 있으세요."
            )
        else:
            do = (
                "너무 멀어서 가도 늦어요. 후퇴 핑으로 싸움을 말리고, 이미 시작됐다면 "
                "있던 쪽 웨이브를 밀어 포탑을 때리세요."
            )
        return [tip("map", self.name(pid), when, do)]

    def _left_lane(self, fight, team: int):
        """자기 라인에 있다가 다른 곳 교전에 나타난 라이너."""
        spot = fight.kills[0].get("position")
        if not spot or fight.start > ROAM_UNTIL:
            return
        place = self.place_of(spot)
        for pid in sorted(fight.members[team]):
            lane = LANE_OF.get(self.view.players[pid].role)
            seen = self.seen(pid, fight.start)
            if not lane or lane == place or not seen:
                continue
            if self.place_of(seen[1]["position"]) == lane:
                yield pid, lane, place, spot, seen[0]

    def roams(self, fight, team: int) -> list[dict[str, str]]:
        """상대 라이너가 사라졌을 때 맞라이너가 했어야 할 일."""
        out = []
        for foe, lane, place, spot, at in self._left_lane(fight, 300 - team):
            role = self.view.players[foe].role
            me = next(
                (p.pid for p in self.view.players.values() if (p.team, p.role) == (team, role)),
                None,
            )  # fmt: skip
            # 치유나 보호막만 쓴 서포터는 현장에 있어도 기록에 남지 않아 불참이라고 말할 수 없다
            if (
                me is None
                or role == "UTILITY"
                or me in fight.members[team]
                or me in self.view.dead(team, fight.start)
            ):
                continue
            mine = self.seen(me, fight.start)
            if not mine:
                continue
            sec = self.travel(mine[1], spot)
            if sec <= THERE_SECONDS or self.came(me, fight):
                continue
            enemy = self.name(foe)
            when = (
                f"{josa(enemy, '이', '가')} {clock(at)} {lane}에 있다가 "
                f"{clock(fight.start)} {place} 교전에 나타남"
            )
            ping = f"{josa(enemy, '이', '가')} 안 보이는 순간 바로 미아핑을 찍으세요."
            if sec <= JOIN_SECONDS:
                do = f"{ping} {at // 60_000}분 위치에서 걸어서 약 {sec}초 거리였으니 바로 따라가 도울 수 있었어요."
            else:
                do = (
                    f"{ping} 약 {sec}초 거리라 따라가면 늦어요. 대신 웨이브를 상대 포탑에 밀어 넣고 "
                    f"포탑을 때리세요.{self._plates(me, fight.start)}"
                )
            out.append(tip("map", self.name(me), when, do))
        return out

    def _plates(self, me: int, start: int) -> str:
        n = sum(
            e["type"] == "TURRET_PLATE_DESTROYED"
            and e.get("killerId") == me
            and start - 30_000 <= e["timestamp"] <= start + 30_000
            for e in self.view.events
        )
        return f" 실제로 이때 포탑 방패 {n}개를 깼어요." if n else ""

    def own_roams(self, r) -> list[dict[str, str]]:
        """우리 라이너가 라인을 비우고 처치를 만든 장면과 그 대가."""
        if r.result() <= 0:
            return []
        for pid, lane, place, _, at in self._left_lane(r.fight, r.team):
            return [
                tip(
                    "good",
                    self.name(pid),
                    f"{clock(at)} {lane}에서 {clock(r.fight.start)} {josa(place, '으로', '로')} 움직여 처치를 만듦",
                    f"움직이기 전에 {lane} 웨이브를 상대 포탑에 밀어 두면 돌아올 때까지 CS를 덜 잃어요. "
                    "밀어 두지 못한 상태라면 출발하지 마세요.",
                )
            ]
        return []
